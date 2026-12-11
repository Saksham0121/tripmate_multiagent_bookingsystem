"""Helpers shared by orchestrator nodes."""

import json
import logging
from datetime import timedelta

from langchain_core.messages import AIMessage, RemoveMessage
from pydantic import TypeAdapter

from tripmate.orchestrator.state import TripState
from tripmate.shared.schemas import (
    FlightItem,
    FlightOffer,
    HotelItem,
    HotelOffer,
    Money,
    TripItem,
    TripRequest,
)

MAX_OPTIONS = 5
ITEM = TypeAdapter(TripItem)


log = logging.getLogger(__name__)


async def forget_stay(agents, ref: str, user_id: str) -> None:
    """After a cancellation: drop its "past stay" memory. Best effort: the cancellation and refund already stand."""
    try:
        await agents.call("forget_stay", {"booking_ref": ref}, user_id=user_id)
    except Exception:  # noqa: BLE001 - memory cleanup must never fail a cancellation
        log.warning("stay %s not forgotten after cancellation", ref)


MAX_MESSAGES = 200  # chat kept in state: every checkpoint stores the whole list, so it must not grow forever


def done(state: TripState, text: str, status: str) -> dict:
    """Final reply of a request: the next user message starts a new request. The oldest messages beyond
    MAX_MESSAGES are dropped here, between requests, so `turn_start` (an index into messages) stays right."""
    messages = state["messages"]
    drop = [m for m in messages[:max(0, len(messages) + 1 - MAX_MESSAGES)] if m.id]
    return {"messages": [*(RemoveMessage(id=m.id) for m in drop), AIMessage(text)],
            "turn_start": len(messages) - len(drop) + 1, "status": status}


def receipt(kind: str, items: list[dict], **extra) -> str:
    """Structured receipt appended to a reply; the web chat draws it as a card (the text before it is the fallback).
    Built only from state and the ledger, never from LLM output."""
    data = json.dumps({"kind": kind, "items": items, **extra}, default=str, ensure_ascii=False)
    # ">" only occurs inside JSON strings: escaped, provider text such as a hotel name can't close the comment.
    return "\n\n<!--tripmate-receipt " + data.replace("<", "\\u003c").replace(">", "\\u003e") + "-->"


def receipt_item(ref: str | None, status: str, offer: dict, amount: Money) -> dict:
    return {"ref": ref, "status": status, "amount": amount.model_dump(),
            "offer": {k: v for k, v in offer.items() if k != "description"}}  # long untrusted text: not shown


def request_of(state: TripState) -> TripRequest:
    return TripRequest.model_validate(state["request"])


def offer_of(d: dict) -> FlightOffer | HotelOffer:
    return FlightOffer.model_validate(d) if "flight_numbers" in d else HotelOffer.model_validate(d)


PER_DATE_MAX_FLEX = 2  # fallback when the price calendar fails: one full search per date, at most 5 dates


def search_items(req: TripRequest) -> list[FlightItem | HotelItem]:
    """Items to search. A fare question expands each leg into one item per date (leg1@2026-12-14, ...)."""
    if req.request_type != "fare_question":
        return list(req.items)
    out = []
    for item in req.items:
        if not isinstance(item, FlightItem):
            continue
        flex = min(item.flexible_days, PER_DATE_MAX_FLEX)
        for d in range(-flex, flex + 1):
            day = item.depart_date + timedelta(days=d)
            out.append(item.model_copy(update={"item_id": f"{item.item_id}@{day}", "depart_date": day,
                                               "flexible_days": 0}))
    return out


def item_label(item: FlightItem | HotelItem) -> str:
    if isinstance(item, FlightItem):
        return f"{item.origin} → {item.destination} · {item.depart_date:%a %d %b}"
    nights = f"{item.nights} night" + ("s" if item.nights != 1 else "")
    extra = " · free breakfast" if item.free_breakfast else ""
    return f"Hotel near {item.near} · {item.check_in:%a %d %b} · {nights}{extra}"


def flight_extras(o: FlightOffer) -> str:
    """Google Flights extras for a results line: price level, delays, legroom, CO₂ ("" when none are known)."""
    parts = [f"{level} price"] if (level := o.price_level()) else []
    if o.often_delayed:
        parts.append("often delayed 30+ min")
    if o.legroom:
        parts.append(f"{o.legroom} legroom")
    if o.co2_kg is not None:
        pct = o.co2_vs_typical_pct
        vs = f", {abs(pct)}% {'below' if pct < 0 else 'above'} typical" if pct else ""
        parts.append(f"{o.co2_kg} kg CO₂{vs}")
    return " · ".join(parts)


def usual_price_line(offers: list) -> str:
    """'Usual price for this flight and date: ₹6,000–₹7,000.' from the first flight that knows it, else ''."""
    o = next((o for o in offers if isinstance(o, FlightOffer) and o.typical_low and o.typical_high), None)
    return f"Usual price for this route and date: {o.typical_low.display()}–{o.typical_high.display()}." if o else ""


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
    if any("free breakfast" in a.lower() or "breakfast included" in a.lower() for a in o.amenities):
        parts.append("free breakfast")
    parts.append(f"{o.price_per_night.display()}/night (total {o.total.display()})")
    return " · ".join(parts)
