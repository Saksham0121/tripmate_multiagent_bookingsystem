"""Deterministic filtering, ranking and budget checks. No LLM here (RULES.md #11)."""

from datetime import datetime, time
from typing import Literal

from tripmate.shared.schemas import FlightItem, FlightOffer, Money, TimeWindow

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
