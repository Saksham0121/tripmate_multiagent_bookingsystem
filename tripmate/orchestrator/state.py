"""LangGraph state. Values are plain JSON (model_dump) so checkpoints and the UI stay schema-free."""

from typing import Annotated, Literal, TypedDict

from langchain_core.messages import AnyMessage
from langgraph.graph.message import add_messages


class TripState(TypedDict, total=False):
    messages: Annotated[list[AnyMessage], add_messages]
    turn_start: int                     # index of the first message of the current request
    request: dict                       # TripRequest
    flight_options: list[dict]          # FlightOffer, all items
    errors: list[str]
    ranked: list[dict]                  # FlightOffer, filtered + sorted
    budget_status: Literal["within", "over", "unknown"]
    budget_gap: dict | None             # Money
    relaxations_applied: list[str]
    approval_error: str | None
    selected: dict | None               # FlightOffer the user approved
    approved_total: dict | None         # Money the user saw
    booking_key: str | None             # idempotency key, fixed at approval time
    booking_ref: str | None
    status: str
