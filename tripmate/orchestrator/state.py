"""LangGraph state. Values are plain JSON (model_dump) so checkpoints and the UI stay schema-free."""

from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages

RESET = {"__reset__": True}


def merge_results(old: list[dict] | None, new: list[dict] | dict) -> list[dict]:
    """Parallel search branches append; the router starts each request with RESET."""
    if new == RESET:
        return []
    return [*(old or []), *new]


class TripState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    turn_start: int                     # index of the first message of the current request
    pending_requests: list[str]         # multi-intent: sub-requests still to run, in order (P3.10)
    forced_text: str | None             # the sub-request the router should read next instead of the chat
    preselect: dict[str, str]           # item_id -> offer_id the user picked by number ("the second one")
    trace: dict                         # W3C trace context of the current request (survives interrupts and crashes)
    owner_id: str                       # user who started this thread (P2.1)
    request: dict                       # TripRequest
    search_results: Annotated[list[dict], merge_results]  # {item_id, kind, offers | error}
    errors: list[str]
    ranked: dict[str, list[dict]]       # item_id -> FlightOffer/HotelOffer dicts, best first
    budget_report: dict                 # pricing.BudgetReport
    relaxations_applied: list[str]
    radius_km: dict[str, int]           # hotel item_id -> current search radius (soft, widened by `relax`)
    retry_count: int                    # relax rounds this request (bounded)
    approval_error: str | None
    selected: dict[str, dict]           # item_id -> offer the user approved
    approved_total: dict | None         # Money the user saw
    booking_key: str | None             # idempotency key, fixed at approval time
    payment: dict | None                # {order_id, payment_id} once captured
    payment_error: str | None
    booking_refs: dict[str, str]        # item_id -> DEMO- reference
    last_booked: list[str]              # refs booked most recently in this conversation ("my hotel" = that one)
    failed_item: dict | None            # {item_id, reason, alternative?, timed_out?} when a provider rejected a booking
    compensation: Literal["keep_booked", "cancel_all"] | None
    swapped: dict[str, dict]            # item_id -> {offer_id, refund}: replacement booked after a failure (one per item)
    compensations_done: list[str]
    context: dict                       # {hints, like, policy: PolicyRules, notes} built before search (P3.2/P3.3)
    policy_notes: list[str]             # what company policy removed or changed, with citations (P3.4)
    target_booking: dict | None         # BookingView being cancelled / changed (P2.8)
    cancel_refund: dict | None          # Money quoted to the user for that cancellation
    fare_calendar: dict[str, list[dict]]  # fare question: route -> [{date, price, low}] behind the reply's prices
    cancel_linked_from: str | None      # flight just cancelled whose same-trip hotel is being offered for cancelling
    status: Literal[
        "routed", "needs_info", "out_of_scope", "unsupported", "search_failed", "no_results", "results_shown",
        "awaiting_approval", "cancelled", "booked", "partially_booked", "refunded",
        "trips_shown", "not_found", "preferences_saved", "policy_answered", "booking_cancelled", "changed", "change_failed",
    ]
