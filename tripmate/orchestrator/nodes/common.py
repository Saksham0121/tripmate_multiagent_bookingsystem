"""Helpers shared by orchestrator nodes."""

from datetime import timedelta

from langchain_core.messages import AIMessage
from pydantic import TypeAdapter

from tripmate.orchestrator.state import TripState
from tripmate.shared.schemas import FlightItem, FlightOffer, HotelItem, HotelOffer, TripItem, TripRequest

MAX_OPTIONS = 5
ITEM = TypeAdapter(TripItem)


def done(state: TripState, text: str, status: str) -> dict:
    """Final reply of a request: the next user message starts a new request."""
    return {"messages": [AIMessage(text)], "turn_start": len(state["messages"]) + 1, "status": status}


def request_of(state: TripState) -> TripRequest:
    return TripRequest.model_validate(state["request"])


def offer_of(d: dict) -> FlightOffer | HotelOffer:
    return FlightOffer.model_validate(d) if "flight_numbers" in d else HotelOffer.model_validate(d)


def search_items(req: TripRequest) -> list[FlightItem | HotelItem]:
    """Items to search. A fare question expands each leg into one item per date (leg1@2026-12-14, ...)."""
    if req.request_type != "fare_question":
        return list(req.items)
    out = []
    for item in req.items:
        if not isinstance(item, FlightItem):
            continue
        for d in range(-item.flexible_days, item.flexible_days + 1):
            day = item.depart_date + timedelta(days=d)
            out.append(item.model_copy(update={"item_id": f"{item.item_id}@{day}", "depart_date": day,
                                               "flexible_days": 0}))
    return out


def item_label(item: FlightItem | HotelItem) -> str:
    if isinstance(item, FlightItem):
        return f"{item.origin} → {item.destination} · {item.depart_date:%a %d %b}"
    nights = f"{item.nights} night" + ("s" if item.nights != 1 else "")
    return f"Hotel near {item.near} · {item.check_in:%a %d %b} · {nights}"


def offer_line(o: FlightOffer | HotelOffer) -> str:
    if isinstance(o, FlightOffer):
        stops = "non-stop" if o.stops == 0 else f"{o.stops} stop(s)"
        return (f"{o.airline} {', '.join(o.flight_numbers)} · {o.departs_at:%H:%M}→{o.arrives_at:%H:%M} · "
                f"{stops} · {o.price.display()}")
    parts = [o.name]
    if o.stars:
        parts.append(f"{o.stars}★")
    if o.rating:
        parts.append(f"rated {o.rating}")
    if o.distance_km is not None:
        parts.append(f"{o.distance_km:.1f} km away")
    parts.append(f"{o.price_per_night.display()}/night (total {o.total.display()})")
    return " · ".join(parts)
