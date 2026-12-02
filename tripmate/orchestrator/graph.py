"""Orchestrator graph (Phase 1: flight search and booking).

router -> clarify | unsupported | search -> rank -> show_results | approval (interrupt) -> reprice -> book
"""

import hashlib
from datetime import date

from langchain_core.messages import AIMessage, HumanMessage
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg_pool import AsyncConnectionPool

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.orchestrator import router
from tripmate.orchestrator.ranking import budget_check, filter_flights, rank_flights
from tripmate.orchestrator.state import TripState
from tripmate.shared.schemas import FlightItem, FlightOffer, Money, TripRequest

SUPPORTED = {"search_flights", "book_flight"}
MAX_OPTIONS = 5
FIELD_NAMES = {"origin": "where you're flying from", "destination": "where you're flying to",
               "depart_date": "the travel date"}


def _done(state: TripState, text: str, status: str) -> dict:
    """Final reply of a request: the next user message starts a new request."""
    return {"messages": [AIMessage(text)], "turn_start": len(state["messages"]) + 1, "status": status}


def _offer_line(o: FlightOffer) -> str:
    stops = "non-stop" if o.stops == 0 else f"{o.stops} stop(s)"
    return (f"{o.airline} {', '.join(o.flight_numbers)} · {o.departs_at:%H:%M}→{o.arrives_at:%H:%M} · "
            f"{stops} · {o.price.display()}")


def build_graph(checkpointer, pool: AsyncConnectionPool):
    async def route_node(state: TripState) -> dict:
        human = [m.content for m in state["messages"][state.get("turn_start", 0):] if isinstance(m, HumanMessage)]
        text = "\n".join(f"Message {i}: {t}" for i, t in enumerate(human, 1))
        req = await router.route(text, date.today())
        return {"request": req.model_dump(mode="json"), "approval_error": None, "selected": None,
                "booking_ref": None, "relaxations_applied": [], "status": "routed"}

    def after_route(state: TripState) -> str:
        req = state["request"]
        if req["request_type"] not in SUPPORTED:
            return "unsupported"
        return "clarify" if req["missing_fields"] else "search"

    async def clarify(state: TripState) -> dict:
        # Not _done: the answer to this question belongs to the same request.
        names = [FIELD_NAMES.get(f.split(".", 1)[-1], f) for f in state["request"]["missing_fields"]]
        return {"messages": [AIMessage(f"Could you tell me {' and '.join(dict.fromkeys(names))}?")],
                "status": "needs_info"}

    async def unsupported(state: TripState) -> dict:
        if state["request"]["request_type"] == "out_of_scope":
            return _done(state, "I can help with booking flights and hotels. Where would you like to go?",
                         "out_of_scope")
        return _done(state, "That kind of request is coming in a later version of TripMate. Right now I can "
                            "search and book one-way flights.", "unsupported")

    async def search(state: TripState) -> dict:
        req = TripRequest.model_validate(state["request"])
        offers, errors = [], []
        for item in req.items:
            try:
                offers += [o.model_dump(mode="json") for o in await serpapi.search_flights(item)]
            except serpapi.SearchError as e:
                errors.append(str(e))
        return {"flight_options": offers, "errors": errors}

    async def rank(state: TripState) -> dict:
        req = TripRequest.model_validate(state["request"])
        item: FlightItem = req.items[0]
        offers = [FlightOffer.model_validate(o) for o in state["flight_options"]]
        ranked = rank_flights(filter_flights(offers, item), req.sort_by)
        status, gap = budget_check(ranked, item.budget)
        relaxed = []
        # Airline preference is the only soft constraint; drop it only if that brings the trip within budget.
        if item.preferred_airlines and status != "within":
            alt = rank_flights(filter_flights(offers, item, use_airline_pref=False), req.sort_by)
            alt_status, alt_gap = budget_check(alt, item.budget)
            if alt_status == "within" or (not ranked and alt):
                ranked, status, gap, relaxed = alt, alt_status, alt_gap, ["drop_airline_preference"]
        return {"ranked": [o.model_dump(mode="json") for o in ranked], "budget_status": status,
                "budget_gap": gap.model_dump() if gap else None, "relaxations_applied": relaxed}

    def after_rank(state: TripState) -> str:
        if not state["ranked"]:
            return "no_results"
        return "show_results" if state["request"]["request_type"] == "search_flights" else "approval"

    async def no_results(state: TripState) -> dict:
        if state.get("errors") and not state.get("flight_options"):
            return _done(state, "Sorry, flight search is not responding right now. Please try again in a minute.",
                         "search_failed")
        return _done(state, "I couldn't find flights matching all your requirements. Try another time of day "
                            "or allow a stop?", "no_results")

    def _summary(state: TripState) -> str:
        top = [FlightOffer.model_validate(o) for o in state["ranked"][:MAX_OPTIONS]]
        lines = [f"{i}. {_offer_line(o)}" for i, o in enumerate(top, 1)]
        note = ""
        if state["budget_status"] == "over":
            note = f"\n\nAll options are over your budget; the cheapest is {Money(**state['budget_gap']).display()} over."
        if state.get("relaxations_applied"):
            note += "\nNone of your preferred airlines fit the budget, so I included other airlines."
        return "Here are the best options:\n\n" + "\n".join(lines) + note

    async def show_results(state: TripState) -> dict:
        return _done(state, _summary(state), "results_shown")

    async def approval(state: TripState, config) -> dict | Command:
        req = TripRequest.model_validate(state["request"])
        item: FlightItem = req.items[0]
        decision = interrupt({
            "type": "approve_flight",
            "mode": "demo",
            "options": state["ranked"][:MAX_OPTIONS],
            "budget": item.budget.model_dump() if item.budget else None,
            "budget_status": state["budget_status"],
            "budget_gap": state.get("budget_gap"),
            "relaxations_applied": state.get("relaxations_applied", []),
            "error": state.get("approval_error"),
            "message": _summary(state),
        })
        decision = decision if isinstance(decision, dict) else {}
        action = "cancel" if decision.get("__agui_cancelled__") else decision.get("action")  # AG-UI cancel()
        if action == "cancel":
            # Keep turn_start: the user's next message refines this same request.
            return Command(goto=END, update={"messages": [AIMessage("Okay, nothing booked. What should I change?")],
                                             "status": "cancelled"})
        options = {o["offer_id"]: o for o in state["ranked"][:MAX_OPTIONS]}
        chosen = options.get(decision.get("offer_id"))
        if action != "approve" or chosen is None:  # never trust an id the user/LLM sends (RULES.md #12)
            return Command(goto="approval", update={"approval_error": "Please pick one of the listed flights."})
        # Deterministic per approval, so any retry/resume of the book step reuses it (RULES.md #9).
        key = hashlib.sha256(f"{config['configurable']['thread_id']}:{state.get('turn_start', 0)}:"
                             f"{chosen['offer_id']}".encode()).hexdigest()
        return Command(goto="reprice", update={"selected": chosen, "approved_total": chosen["price"],
                                               "booking_key": key, "approval_error": None})

    async def reprice(state: TripState) -> dict | Command:
        offer = FlightOffer.model_validate(state["selected"])
        current = await sandbox.reprice(offer)
        if current.amount_minor > state["approved_total"]["amount_minor"]:  # RULES.md #8
            ranked = [dict(o, price=current.model_dump()) if o["offer_id"] == offer.offer_id else o
                      for o in state["ranked"]]
            return Command(goto="approval", update={
                "ranked": ranked, "selected": None,
                "approval_error": f"The price of {', '.join(offer.flight_numbers)} changed to {current.display()}. "
                                  "Please confirm again."})
        return Command(goto="book")

    async def book(state: TripState, config) -> dict:
        offer = FlightOffer.model_validate(state["selected"])
        user_id = config["configurable"].get("user_id", "demo-user")
        ref = await sandbox.confirm(pool, offer, user_id, state["booking_key"])
        text = (f"Booked (DEMO, no real ticket or payment). PNR **{ref}**\n\n"
                f"{_offer_line(offer)}\n\n{offer.departs_at:%a %d %b %Y}")
        return {**_done(state, text, "booked"), "booking_ref": ref}

    g = StateGraph(TripState)
    for name, fn in [("router", route_node), ("clarify", clarify), ("unsupported", unsupported),
                     ("search", search), ("rank", rank), ("no_results", no_results),
                     ("show_results", show_results), ("book", book)]:
        g.add_node(name, fn)
    g.add_node("approval", approval, destinations=("reprice", "approval", END))
    g.add_node("reprice", reprice, destinations=("book", "approval"))
    g.add_edge(START, "router")
    g.add_conditional_edges("router", after_route, ["clarify", "unsupported", "search"])
    g.add_edge("search", "rank")
    g.add_conditional_edges("rank", after_rank, ["no_results", "show_results", "approval"])
    for n in ("clarify", "unsupported", "no_results", "show_results", "book"):
        g.add_edge(n, END)
    return g.compile(checkpointer=checkpointer)
