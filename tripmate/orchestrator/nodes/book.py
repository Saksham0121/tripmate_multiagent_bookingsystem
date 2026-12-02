"""Booking saga: book items in order (flights first), ask before undoing anything, compensate idempotently.

book -> (all booked) END
     -> (an item failed) partial_failure: nothing booked yet -> refund all, no question
                                          else interrupt: keep_booked | cancel_all  (dismiss = keep_booked)
     -> compensate: cancels + refunds, each with its own idempotency key, safe to re-run after a crash.
"""

import logging

from langgraph.graph import END
from langgraph.types import Command, interrupt

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.price_agent.pricing import ZERO, offer_price
from tripmate.orchestrator.nodes import intake
from tripmate.orchestrator.nodes.common import done, item_label, offer_line, offer_of, request_of
from tripmate.orchestrator.nodes.manage import apply_change
from tripmate.orchestrator.state import TripState
from tripmate.shared import metrics
from tripmate.shared.embeddings import EmbeddingError
from tripmate.shared.schemas import HotelItem, HotelOffer, Money

log = logging.getLogger(__name__)


def booking_order(state: TripState) -> list[str]:
    ids = [i.item_id for i in request_of(state).items]
    return [i for i in ids if i.startswith("leg")] + [i for i in ids if not i.startswith("leg")]


def _amount(state: TripState, item_id: str) -> Money:
    return offer_price(offer_of(state["selected"][item_id]), request_of(state).passengers)


def _sum(amounts: list[Money]) -> Money:
    total = ZERO
    for m in amounts:
        total = total + m
    return total


async def _remember_stay(agents, state: TripState, user_id: str, item_id: str, ref: str) -> None:
    """Trip summary for "like my X trip" later (Preference Agent). Best effort: never fails a booking."""
    item = next(i for i in request_of(state).items if i.item_id == item_id)
    offer = offer_of(state["selected"][item_id])
    if not isinstance(item, HotelItem) or not isinstance(offer, HotelOffer):
        return
    try:
        await agents.call("save_hotel_stay", {"booking_ref": ref, "offer": offer.model_dump(mode="json"),
                                              "near": item.near}, user_id=user_id)
    except EmbeddingError:
        log.warning("stay %s not remembered (embeddings unavailable)", ref)


def user_of(config) -> str:
    return config["configurable"].get("user_id", "demo-user")


def make_book(agents, remember: bool = True):
    async def book(state: TripState, config) -> dict | Command:
        if request_of(state).request_type == "modify_booking":
            return await apply_change(agents, state, config)
        user_id = user_of(config)
        refs = dict(state.get("booking_refs") or {})
        for item_id in booking_order(state):
            if item_id in refs:
                continue  # already booked before a crash/resume
            try:
                out = await agents.call("book_item", {
                    "offer": state["selected"][item_id], "key": f"{state['booking_key']}:{item_id}",
                    "amount": _amount(state, item_id).model_dump(), "payment_keys": [state["booking_key"]]},
                    user_id=user_id)
                refs[item_id] = out["booking_ref"]
            except sandbox.ProviderError as e:
                return Command(goto="partial_failure",
                               update={"booking_refs": refs, "failed_item": {"item_id": item_id, "reason": str(e)}})
            if remember:
                await _remember_stay(agents, state, user_id, item_id, refs[item_id])
        lines = [f"- **{refs[i]}** · {offer_line(offer_of(state['selected'][i]))}" for i in booking_order(state)]
        text = "Booked (DEMO, no real ticket or payment):\n\n" + "\n".join(lines)
        update = {**done(state, text, "booked"), "booking_refs": refs}
        nxt = intake.after_done({**state, **update})  # multi-intent: next sub-request, if any
        return Command(goto=END if nxt == "end" else nxt, update=update)
    return book


async def partial_failure(state: TripState) -> Command:
    refs = state.get("booking_refs") or {}
    if not refs:  # nothing booked: nothing to undo, just return the money
        return Command(goto="compensate", update={"compensation": "cancel_all"})
    items = {i.item_id: i for i in request_of(state).items}
    unbooked = [i for i in booking_order(state) if i not in refs]
    failed = state["failed_item"]
    decision = interrupt({
        "type": "partial_failure", "mode": "demo",
        "booked": [{"item_id": i, "label": item_label(items[i]), "booking_ref": refs[i],
                    "offer": state["selected"][i]} for i in booking_order(state) if i in refs],
        "failed": {"item_id": failed["item_id"], "label": item_label(items[failed["item_id"]]),
                   "reason": failed["reason"]},
        "unbooked": unbooked,
        "refund_if_keep": _sum([_amount(state, i) for i in unbooked]).model_dump(),
        "refund_if_cancel_all": Money.model_validate(state["approved_total"]).model_dump(),
        "message": "Part of your trip couldn't be booked. Keep what's booked, or cancel everything?",
    })
    decision = decision if isinstance(decision, dict) else {}
    # Dismissing the question must never undo bookings (ask before undo).
    action = "cancel_all" if decision.get("action") == "cancel_all" else "keep_booked"
    return Command(goto="compensate", update={"compensation": action})


def make_compensate(agents):
    async def compensate(state: TripState, config) -> dict:
        user_id = user_of(config)
        key, refs = state["booking_key"], dict(state.get("booking_refs") or {})
        cancel_all = state.get("compensation") == "cancel_all"
        await metrics.inc("compensations_total", action=state.get("compensation") or "none")
        done_steps = []
        if cancel_all:
            for item_id, ref in refs.items():
                # The provider failure is ours, so the traveller gets the full price back (no fare-rule fee).
                await agents.call("cancel_booking", {"booking_ref": ref, "refund": _amount(state, item_id).model_dump(),
                                                     "key": f"{key}:cancel:{item_id}"}, user_id=user_id)
                done_steps.append(f"cancelled {ref}")
        to_refund = booking_order(state) if cancel_all else [i for i in booking_order(state) if i not in refs]
        for item_id in to_refund:
            await agents.call("refund", {"booking_key": key, "amount": _amount(state, item_id).model_dump(),
                                         "key": f"{key}:refund:{item_id}"}, user_id=user_id)
            done_steps.append(f"refunded {item_id}")
        refunded = _sum([_amount(state, i) for i in to_refund])
        items = {i.item_id: i for i in request_of(state).items}
        failed = item_label(items[state["failed_item"]["item_id"]])
        if cancel_all:
            text = (f"I couldn't book the {failed[:1].lower()}{failed[1:]}, so nothing is booked now. "
                    f"{refunded.display()} has been refunded (DEMO).")
            return {**done(state, text, "refunded"), "booking_refs": {}, "compensations_done": done_steps}
        kept = "\n".join(f"- **{refs[i]}** · {offer_line(offer_of(state['selected'][i]))}" for i in refs)
        text = (f"Kept your booking (DEMO):\n\n{kept}\n\nI couldn't book {failed}; "
                f"{refunded.display()} has been refunded for it.")
        return {**done(state, text, "partially_booked"), "compensations_done": done_steps}
    return compensate
