"""Deterministic filtering, ranking and budget checks. No LLM here (RULES.md #11)."""

from datetime import datetime, time
from typing import Literal

from tripmate.shared import geo
from tripmate.shared.schemas import (
    FlightItem,
    FlightOffer,
    HotelItem,
    HotelOffer,
    Money,
    PreferenceHints,
    TimeWindow,
)

# Local departure time, [start, end] inclusive. Code decides hours, never the LLM.
TIME_WINDOWS: dict[str, tuple[time, time]] = {
    "early_morning": (time(0, 0), time(4, 59)),
    "morning": (time(5, 0), time(11, 59)),
    "afternoon": (time(12, 0), time(16, 59)),
    "evening": (time(17, 0), time(20, 59)),
    "night": (time(21, 0), time(23, 59)),
}

BudgetStatus = Literal["within", "over", "unknown"]


def in_window(dt: datetime, window: TimeWindow) -> bool:
    if window == "any":
        return True
    start, end = TIME_WINDOWS[window]
    return start <= dt.time().replace(second=0, microsecond=0) <= end


def filter_flights(offers: list[FlightOffer], item: FlightItem, *, use_airline_pref: bool = True) -> list[FlightOffer]:
    """Hard constraints (date, window, stops) always apply; airline preference is the only soft one."""
    return [
        o for o in offers
        if o.departs_at.date() == item.depart_date
        and in_window(o.departs_at, item.time_window)
        and (item.max_stops is None or o.stops <= item.max_stops)
        and (not use_airline_pref or not item.preferred_airlines or o.airline_iata in item.preferred_airlines)
    ]


def rank_flights(offers: list[FlightOffer], sort_by: str) -> list[FlightOffer]:
    keys = {
        "price": lambda o: (o.price.amount_minor, o.departs_at),
        "duration": lambda o: (o.duration_min, o.price.amount_minor),
        "departure": lambda o: (o.departs_at, o.price.amount_minor),
    }
    return sorted(offers, key=keys.get(sort_by, keys["price"]))


def budget_check(ranked: list[FlightOffer], budget: Money | None) -> tuple[BudgetStatus, Money | None]:
    if not ranked or budget is None:
        return "unknown", None
    cheapest = min(o.price.amount_minor for o in ranked)
    if cheapest <= budget.amount_minor:
        return "within", None
    return "over", Money(amount_minor=cheapest - budget.amount_minor, currency=budget.currency)


def filter_hotels(offers: list[HotelOffer], item: HotelItem, *, radius_km: float) -> list[HotelOffer]:
    """Stars the user asked for are hard; the radius around an airport is soft (widened by the relax step).
    When "near" is a known place, a listing without coordinates can't be called near, so it is dropped."""
    located = geo.resolve_near(item.near) is not None
    return [
        h for h in offers
        if (item.min_stars is None or (h.stars or 0) >= item.min_stars)
        and (not located or (h.distance_km is not None and h.distance_km <= radius_km))
    ]


def rank_hotels(offers: list[HotelOffer], sort_by: str) -> list[HotelOffer]:
    if sort_by == "rating":
        return sorted(offers, key=lambda h: (-(h.rating or 0), h.total.amount_minor))
    return sorted(offers, key=lambda h: (h.total.amount_minor, -(h.rating or 0)))


def prefer_flights(offers: list[FlightOffer], hints: PreferenceHints, item: FlightItem) -> list[FlightOffer]:
    """Soft preferences reorder (stable), never add or remove; the user's explicit constraints win (RULES.md #16)."""
    def penalty(o: FlightOffer) -> tuple:
        return (
            hints.avoid_red_eye and in_window(o.departs_at, "early_morning"),
            bool(hints.preferred_airlines) and not item.preferred_airlines and o.airline_iata not in hints.preferred_airlines,
            hints.time_window != "any" and item.time_window == "any" and not in_window(o.departs_at, hints.time_window),
        )
    return sorted(offers, key=penalty)


def prefer_hotels(offers: list[HotelOffer], hints: PreferenceHints, item: HotelItem) -> list[HotelOffer]:
    if not hints.hotel_min_stars or item.min_stars:
        return offers
    return sorted(offers, key=lambda h: (h.stars or 0) < hints.hotel_min_stars)
