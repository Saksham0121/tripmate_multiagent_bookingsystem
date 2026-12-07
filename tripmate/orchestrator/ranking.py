"""Deterministic filtering, ranking and budget checks. No LLM here (RULES.md #11)."""

from datetime import date, datetime, time
from typing import Literal

from tripmate.agents.policy_agent.policy import METRO, PolicyRules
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
        and (not item.free_breakfast or has_breakfast(h))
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
    """Soft, like prefer_flights: a remembered star rating or breakfast reorders (stable), never removes."""
    stars = hints.hotel_min_stars if not item.min_stars else None
    breakfast = "breakfast" in hints.hotel_extras and not item.free_breakfast
    return sorted(offers, key=lambda h: (bool(stars) and (h.stars or 0) < stars, breakfast and not has_breakfast(h)))


# --- Company policy: applied BEFORE the user's constraints, preferences and price, and never relaxed (RULES.md #16).

def apply_policy_flights(offers: list[FlightOffer], rules: PolicyRules, today: date) -> tuple[list[FlightOffer], list[str]]:
    kept, airlines, too_soon = [], {}, False
    for o in offers:
        if rules.allowed_airlines and o.airline_iata not in rules.allowed_airlines:
            airlines.setdefault(o.airline, o.airline_iata)
        elif rules.min_advance_days is not None and (o.departs_at.date() - today).days < rules.min_advance_days:
            too_soon = True
        else:
            kept.append(o)
    notes = [f"{name} ({code}) flights removed: not an approved airline ({rules.cite('allowed_airlines')})"
             for name, code in airlines.items()]
    if too_soon:
        notes.append(f"Flights departing within {rules.min_advance_days} days removed: book at least "
                     f"{rules.min_advance_days} days ahead ({rules.cite('min_advance_days')})")
    return kept, notes


def hotel_cap(rules: PolicyRules, item: HotelItem) -> Money | None:
    return rules.hotel_cap_metro if geo.city_of(item.near) in METRO else rules.hotel_cap_other


def apply_policy_hotels(offers: list[HotelOffer], rules: PolicyRules, item: HotelItem) -> tuple[list[HotelOffer], list[str]]:
    cap = hotel_cap(rules, item)
    if cap is None:
        return offers, []
    kept = [h for h in offers if h.price_per_night.amount_minor <= cap.amount_minor]
    dropped = len(offers) - len(kept)
    return kept, ([f"{dropped} hotel(s) above {cap.display()}/night removed ({rules.cite('hotel_cap')})"] if dropped else [])


def apply_policy_cabin(item: FlightItem, rules: PolicyRules) -> tuple[FlightItem, str | None]:
    order = ["economy", "premium_economy", "business", "first"]
    if rules.max_cabin and order.index(item.cabin) > order.index(rules.max_cabin):
        note = (f"Searched {rules.max_cabin.replace('_', ' ')} instead of {item.cabin.replace('_', ' ')} "
                f"({rules.cite('max_cabin')})")
        return item.model_copy(update={"cabin": rules.max_cabin}), note
    return item, None



TIE = 0.01  # prices within 1 % count as "almost the same"


def has_breakfast(h: HotelOffer) -> bool:
    """Free breakfast only: Google lists a paid one as "Breakfast ($)"."""
    return any("free breakfast" in a.lower() or "breakfast included" in a.lower() for a in h.amenities)


def near_equal(a: HotelOffer, b: HotelOffer) -> bool:
    lo, hi = sorted((a.total.amount_minor, b.total.amount_minor))
    return hi - lo <= lo * TIE


def tie_break(offers: list[HotelOffer], prefer: str | None) -> list[HotelOffer]:
    """The user's answer to the Hotel Agent's question reorders near-equal neighbours only."""
    out = list(offers)
    for i in range(len(out) - 1):
        a, b = out[i], out[i + 1]
        if not near_equal(a, b):
            continue
        if (prefer == "breakfast" and has_breakfast(b) and not has_breakfast(a)) or \
                (prefer == "rating" and (b.rating or 0) > (a.rating or 0)):
            out[i], out[i + 1] = b, a
    return out
