"""Router, clarifying questions and polite refusals."""

from datetime import date

from langchain_core.messages import AIMessage, HumanMessage

from tripmate.orchestrator import router
from tripmate.orchestrator.nodes.common import done
from tripmate.orchestrator.state import RESET, TripState

SEARCH_ONLY = {"search_flights", "search_hotels", "fare_question"}
BOOKING = {"book_flight", "book_round_trip", "book_multi_city", "book_hotel", "book_package"}
READ_TRIPS = {"booking_status", "list_trips"}
MANAGE = {"cancel_booking", "modify_booking"}
SUPPORTED = SEARCH_ONLY | BOOKING | READ_TRIPS | MANAGE | {"update_preferences", "policy_question"}
FIELD_NAMES = {"origin": "where you're flying from", "destination": "where you're flying to",
               "depart_date": "the travel date", "near": "where you'd like to stay",
               "check_in": "the check-in date", "nights": "how many nights"}


async def route(state: TripState, config) -> dict:
    human = [m.content for m in state["messages"][state.get("turn_start", 0):] if isinstance(m, HumanMessage)]
    text = "\n".join(f"Message {i}: {t}" for i, t in enumerate(human, 1))
    req = await router.route(text, date.today())
    owner = state.get("owner_id") or config["configurable"].get("user_id")  # first run claims the thread
    return {"owner_id": owner, "request": req.model_dump(mode="json"), "search_results": RESET, "ranked": {}, "errors": [],
            "budget_report": {}, "relaxations_applied": [], "radius_km": {}, "retry_count": 0,
            "approval_error": None, "selected": {}, "approved_total": None, "booking_key": None,
            "booking_refs": {}, "payment": None, "payment_error": None, "failed_item": None,
            "compensation": None, "compensations_done": [], "target_booking": None, "cancel_refund": None, "context": {}, "policy_notes": [],
            "status": "routed"}


def after_route(state: TripState) -> str:
    req = state["request"]
    if req["request_type"] not in SUPPORTED:
        return "unsupported"
    if req["request_type"] in READ_TRIPS:
        return "trips"
    if req["request_type"] in MANAGE:  # the booking supplies route/date, so no missing-field check here
        return "find_booking"
    if req["request_type"] == "update_preferences":
        return "remember"
    if req["request_type"] == "policy_question":
        return "policy_answer"
    return "clarify" if req["missing_fields"] else "context"


async def clarify(state: TripState) -> dict:
    # Not done(): the answer to this question belongs to the same request.
    names = [FIELD_NAMES.get(f.split(".", 1)[-1], f) for f in state["request"]["missing_fields"]]
    return {"messages": [AIMessage(f"Could you tell me {' and '.join(dict.fromkeys(names))}?")],
            "status": "needs_info"}


async def unsupported(state: TripState) -> dict:
    if state["request"]["request_type"] == "out_of_scope":
        return done(state, "I can help with booking flights and hotels. Where would you like to go?", "out_of_scope")
    return done(state, "That kind of request is coming in a later version of TripMate. Right now I can search and "
                       "book flights (one-way, round trip, multi-city) and hotels, compare dates, show, change or "
                       "cancel your bookings, remember your preferences and answer travel-policy questions.",
                "unsupported")
