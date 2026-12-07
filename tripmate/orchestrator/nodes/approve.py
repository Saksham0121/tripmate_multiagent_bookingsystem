"""One approval card for the whole trip (interrupt), then a re-price before money moves (RULES.md #8)."""

import hashlib

from langchain_core.messages import AIMessage
from langgraph.graph import END
from langgraph.types import Command, interrupt

from tripmate.agents.price_agent import pricing
from tripmate.orchestrator.nodes.common import MAX_OPTIONS, item_label, offer_of, request_of
from tripmate.orchestrator.nodes.manage import quote_for
from tripmate.orchestrator.state import TripState
from tripmate.shared import metrics
from tripmate.shared.schemas import Money


def _options(state: TripState, item_id: str) -> list[dict]:
    """Top options for an item; an option the user picked by number ("the second one") comes first."""
    offers = state["ranked"][item_id]
    pick = (state.get("preselect") or {}).get(item_id)
    chosen = [o for o in offers if o["offer_id"] == pick]
    return (chosen + [o for o in offers if o["offer_id"] != pick])[:MAX_OPTIONS]


def _card(state: TripState) -> dict:
    req = request_of(state)
    report = state.get("budget_report") or {}
    items = [{
        "item_id": i.item_id,
        "kind": i.kind,
        "label": item_label(i),
        "options": _options(state, i.item_id),
        "budget": report.get("items", {}).get(i.item_id),
        "item_budget": (i.budget if i.kind == "flight" else i.budget_per_night) and
        (i.budget if i.kind == "flight" else i.budget_per_night).model_dump(),
    } for i in req.items]
    target = state.get("target_booking") if req.request_type == "modify_booking" else None
    return {
        "type": "approve_trip",
        # Change of an existing flight: what each option costs or refunds compared with the booked one.
        "change": target and {"booking": target, "quotes": {
            o["offer_id"]: quote_for(target, o).model_dump(mode="json")
            for i in items for o in i["options"]}},
        "mode": "demo",
        "items": items,
        "passengers": req.passengers,
        "total_budget": req.total_budget.model_dump() if req.total_budget else None,
        "total_status": report.get("total_status", "unknown"),
        "total_gap": report.get("total_gap"),
        "relaxations_applied": state.get("relaxations_applied", []),
        "policy_notes": state.get("policy_notes", []),
        "error": state.get("approval_error"),
        "message": "Pick one option per item and approve to book.",
    }


async def approval(state: TripState, config) -> Command:
    decision = interrupt(_card(state))
    decision = decision if isinstance(decision, dict) else {}
    if decision.get("__agui_cancelled__") or decision.get("action") == "cancel":  # AG-UI cancel()
        # Keep turn_start: the user's next message refines this same request.
        return Command(goto=END, update={"messages": [AIMessage("Okay, nothing booked. What should I change?")],
                                         "status": "cancelled"})
    picks = decision.get("selections")
    picks = picks if isinstance(picks, dict) else {}  # client data: anything but a dict is no selection
    selected = {}
    for item_id in state["ranked"]:
        chosen = next((o for o in _options(state, item_id) if o["offer_id"] == picks.get(item_id)), None)
        if chosen is None:  # never trust an id the client sends (RULES.md #12)
            return Command(goto="approval", update={"approval_error": "Please pick one listed option for each item."})
        selected[item_id] = chosen
    req = request_of(state)
    total = pricing.trip_total({k: offer_of(v) for k, v in selected.items()}, req.passengers)
    if req.request_type == "modify_booking":  # a change charges only what is due (fee + fare difference)
        total = quote_for(state["target_booking"], selected["leg1"]).to_pay
    # Deterministic per approval, so any retry/resume of booking reuses it (RULES.md #9).
    ids = "|".join(f"{k}={v['offer_id']}" for k, v in sorted(selected.items()))
    key = hashlib.sha256(f"{config['configurable']['thread_id']}:{state.get('turn_start', 0)}:{ids}".encode())
    return Command(goto="reprice", update={"selected": selected, "approved_total": total.model_dump(),
                                           "booking_key": key.hexdigest(), "approval_error": None,
                                           "status": "awaiting_approval"})


def make_reprice(agents):
    async def reprice(state: TripState, config) -> Command:
        """Re-check every selected price with the Flight/Hotel Agent right before payment (RULES.md #8)."""
        passengers = request_of(state).passengers
        ranked, changed = {k: list(v) for k, v in state["ranked"].items()}, []
        for item_id, d in state["selected"].items():
            offer = offer_of(d)
            skill = "reprice_flight" if "flight_numbers" in d else "reprice_hotel"
            seen = pricing.offer_price(offer, 1)
            now = Money.model_validate((await agents.call(skill, {"offer": d},
                                                          user_id=config["configurable"].get("user_id")))["price"])
            if now.amount_minor > seen.amount_minor:
                field = "price" if "flight_numbers" in d else "total"
                ranked[item_id] = [dict(o, **{field: now.model_dump()}) if o["offer_id"] == d["offer_id"] else o
                                   for o in ranked[item_id]]
                changed.append(f"{item_id} is now "
                               f"{pricing.offer_price(offer_of(dict(d, **{field: now.model_dump()})), passengers).display()}")
        if changed:
            await metrics.inc("reprice_increase_total", n=len(changed))
            return Command(goto="approval", update={
                "ranked": ranked, "selected": {},
                "approval_error": "Prices changed: " + "; ".join(changed) + ". Please confirm again."})
        return Command(goto="payment")
    return reprice
