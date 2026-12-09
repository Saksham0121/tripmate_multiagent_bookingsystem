"""SerpApi Google Flights adapter: raw provider JSON -> FlightOffer (RULES.md #21)."""

import hashlib
from datetime import date, datetime

from tripmate.shared import serpapi_client as client
from tripmate.shared.schemas import FlightItem, FlightOffer, Money
from tripmate.shared.serpapi_client import SearchError

__all__ = ["SearchError", "build_calendar_params", "build_params", "parse_calendar", "parse_flights", "price_calendar",
           "search_flights"]
# SerpApi `stops`: 0 any, 1 non-stop, 2 up to 1 stop, 3 up to 2 stops
STOPS_PARAM = {None: 0, 0: 1, 1: 2, 2: 3}
TRAVEL_CLASS = {"economy": 1, "premium_economy": 2, "business": 3, "first": 4}
# departure hours "from,to" (to inclusive), matching ranking.TIME_WINDOWS
HOURS = {"early_morning": "0,4", "morning": "5,11", "afternoon": "12,16", "evening": "17,20", "night": "21,23"}


def build_params(item: FlightItem) -> dict:
    return {
        "engine": "google_flights", "departure_id": item.origin, "arrival_id": item.destination,
        "outbound_date": item.depart_date.isoformat(), "type": 2, "currency": "INR", "gl": "in", "hl": "en",
        "stops": STOPS_PARAM.get(item.max_stops, 0),
    }


def _ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def _typical(raw: dict) -> tuple[Money | None, Money | None]:
    r = (raw.get("price_insights") or {}).get("typical_price_range")
    ok = isinstance(r, list) and len(r) == 2 and all(isinstance(x, int) for x in r) and r[0] <= r[1]
    return (Money.from_rupees(r[0]), Money.from_rupees(r[1])) if ok else (None, None)


def parse_flights(raw: dict, item: FlightItem) -> list[FlightOffer]:
    offers = []
    typical_low, typical_high = _typical(raw)
    for opt in raw.get("best_flights", []) + raw.get("other_flights", []):
        segs = opt.get("flights") or []
        if not segs or not isinstance(opt.get("price"), int):
            continue  # options without a price can't be booked or compared
        numbers = [s["flight_number"] for s in segs]
        co2 = opt.get("carbon_emissions") or {}
        key = f"{segs[0]['departure_airport']['time']}|{','.join(numbers)}|{opt['price']}"
        offers.append(FlightOffer(
            offer_id="srp_" + hashlib.sha1(key.encode()).hexdigest()[:16],
            item_id=item.item_id,
            provider="serpapi",
            airline=segs[0]["airline"],
            airline_iata=numbers[0].split()[0],
            flight_numbers=numbers,
            departs_at=_ts(segs[0]["departure_airport"]["time"]),
            arrives_at=_ts(segs[-1]["arrival_airport"]["time"]),
            stops=len(segs) - 1,
            duration_min=opt.get("total_duration", 0),
            price=Money.from_rupees(opt["price"]),
            origin=segs[0]["departure_airport"].get("id"),
            destination=segs[-1]["arrival_airport"].get("id"),
            legroom=segs[0].get("legroom") if isinstance(segs[0].get("legroom"), str) else None,
            often_delayed=any(s.get("often_delayed_by_over_30_min") is True for s in segs),
            co2_kg=round(co2["this_flight"] / 1000) if isinstance(co2.get("this_flight"), int) else None,
            co2_vs_typical_pct=co2.get("difference_percent") if isinstance(co2.get("difference_percent"), int) else None,
            typical_low=typical_low, typical_high=typical_high,
        ))
    return offers


async def search_flights(item: FlightItem) -> list[FlightOffer]:
    return parse_flights(await client.search(build_params(item), "flight"), item)


def build_calendar_params(item: FlightItem, start: date, end: date, airlines: list[str]) -> dict:
    """Google Flights price calendar: the lowest one-way fare for every departure date in [start, end], one search."""
    params = {
        "engine": "google_flights_calendar", "departure_id": item.origin, "arrival_id": item.destination,
        "type": 2, "date_range_start": start.isoformat(), "date_range_end": end.isoformat(),
        "currency": "INR", "gl": "in", "hl": "en", "stops": STOPS_PARAM.get(item.max_stops, 0),
        "travel_class": TRAVEL_CLASS.get(item.cabin, 1),
    }
    if item.time_window in HOURS:
        params["outbound_times"] = HOURS[item.time_window]
    if airlines:
        params["include_airlines"] = ",".join(sorted(airlines))
    return params


def parse_calendar(raw: dict, start: date, end: date) -> list[dict]:
    """[{date, price (Money), low}] sorted by date; dates outside the range or without a price are dropped."""
    out = []
    for p in raw.get("prices", []):
        try:
            day = date.fromisoformat(p["outbound_date"])
        except (KeyError, TypeError, ValueError):
            continue
        if start <= day <= end and isinstance(p.get("price"), int):
            out.append({"date": day, "price": Money.from_rupees(p["price"]), "low": bool(p.get("low_price"))})
    return sorted(out, key=lambda p: p["date"])


async def price_calendar(item: FlightItem, start: date, end: date, airlines: list[str]) -> list[dict]:
    raw = await client.search(build_calendar_params(item, start, end, airlines), "flight price calendar")
    return parse_calendar(raw, start, end)
