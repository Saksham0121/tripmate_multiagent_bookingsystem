"""Router: free text -> TripRequest. The LLM extracts; code validates and decides what is missing."""

import re
from datetime import date
from typing import Literal

from pydantic import BaseModel

from tripmate.shared.llm import structured_call
from tripmate.shared.schemas import FlightItem, Money, RequestType, TimeWindow, TripRequest

FLIGHT_TYPES = {"search_flights", "book_flight", "book_round_trip", "book_multi_city", "fare_question"}
IATA = re.compile(r"^[A-Z]{3}$")


# LLM-facing models: every field required (nullable instead of defaults) for strict JSON schema.
class RouterFlight(BaseModel):
    origin_iata: str | None
    destination_iata: str | None
    depart_date: str | None
    time_window: TimeWindow
    max_stops: int | None
    budget_inr: int | None
    preferred_airlines_iata: list[str]
    cabin: Literal["economy", "premium_economy", "business", "first"]


class RouterOutput(BaseModel):
    request_type: RequestType
    flights: list[RouterFlight]
    passengers: int
    sort_by: Literal["price", "duration", "departure", "rating"]
    booking_ref: str | None
    question: str | None


SYSTEM = """You turn a traveller's message into structured fields for TripMate, a flight and hotel booking assistant.
Today is {today}. Resolve relative or partial dates ("15 December", "tomorrow") to ISO YYYY-MM-DD, choosing the next
future occurrence.

Rules:
- request_type: search_flights (only wants to see options), book_flight (one-way booking), book_round_trip,
  book_multi_city, fare_question (comparing dates/prices), search_hotels, book_hotel, book_package (flight + hotel),
  modify_booking, cancel_booking, booking_status, list_trips, policy_question, update_preferences, out_of_scope
  (anything that is not travel booking help).
- flights: one entry per leg, in travel order. Use IATA airport codes (Mumbai=BOM, Delhi=DEL, Bengaluru=BLR, ...).
- time_window: early_morning, morning, afternoon, evening, night, or any if not stated. Do not invent hours.
- max_stops: 0 for "non-stop"/"no layovers"/"direct"; null if not stated.
- budget_inr: the flight budget in whole rupees if stated, else null.
- preferred_airlines_iata: IATA airline codes (IndiGo=6E, Air India=AI, Akasa=QP, SpiceJet=SG, Vistara=UK).
- passengers: 1 unless stated.
- NEVER guess a missing origin, destination or date: use null.
- Put the user's question in `question` for policy_question / out_of_scope, else null."""


def _to_item(i: int, f: RouterFlight) -> FlightItem:
    try:
        d = date.fromisoformat(f.depart_date) if f.depart_date else None
    except ValueError:
        d = None
    return FlightItem(
        item_id=f"leg{i}", origin=f.origin_iata, destination=f.destination_iata, depart_date=d,
        time_window=f.time_window, max_stops=f.max_stops, cabin=f.cabin,
        budget=Money.from_rupees(f.budget_inr) if f.budget_inr else None,
        preferred_airlines=[a.upper() for a in f.preferred_airlines_iata],
    )


def missing_fields(req: TripRequest, today: date) -> list[str]:
    if req.request_type not in FLIGHT_TYPES:
        return []
    if not req.items:
        return ["leg1.origin", "leg1.destination", "leg1.depart_date"]
    missing = []
    for item in req.items:
        if not (item.origin and IATA.match(item.origin)):
            missing.append(f"{item.item_id}.origin")
        if not (item.destination and IATA.match(item.destination)):
            missing.append(f"{item.item_id}.destination")
        if not item.depart_date or item.depart_date < today:
            missing.append(f"{item.item_id}.depart_date")
    return missing


async def route(text: str, today: date) -> TripRequest:
    out = await structured_call(RouterOutput, SYSTEM.format(today=today.isoformat()), text)
    req = TripRequest(
        request_type=out.request_type,
        items=[_to_item(i, f) for i, f in enumerate(out.flights, 1)],
        passengers=max(1, out.passengers),
        sort_by=out.sort_by,
        booking_ref=out.booking_ref,
        question=out.question,
    )
    req.missing_fields = missing_fields(req, today)
    return req
