"""SerpApi Google Flights adapter: raw provider JSON -> FlightOffer (RULES.md #21)."""

import hashlib
from datetime import datetime

from tripmate.shared import serpapi_client as client
from tripmate.shared.schemas import FlightItem, FlightOffer, Money
from tripmate.shared.serpapi_client import SearchError

__all__ = ["SearchError", "build_params", "parse_flights", "search_flights"]
# SerpApi `stops`: 0 any, 1 non-stop, 2 up to 1 stop, 3 up to 2 stops
STOPS_PARAM = {None: 0, 0: 1, 1: 2, 2: 3}


def build_params(item: FlightItem) -> dict:
    return {
        "engine": "google_flights", "departure_id": item.origin, "arrival_id": item.destination,
        "outbound_date": item.depart_date.isoformat(), "type": 2, "currency": "INR", "gl": "in", "hl": "en",
        "stops": STOPS_PARAM.get(item.max_stops, 0),
    }


def _ts(s: str) -> datetime:
    return datetime.strptime(s, "%Y-%m-%d %H:%M")


def parse_flights(raw: dict, item: FlightItem) -> list[FlightOffer]:
    offers = []
    for opt in raw.get("best_flights", []) + raw.get("other_flights", []):
        segs = opt.get("flights") or []
        if not segs or not isinstance(opt.get("price"), int):
            continue  # options without a price can't be booked or compared
        numbers = [s["flight_number"] for s in segs]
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
        ))
    return offers


async def search_flights(item: FlightItem) -> list[FlightOffer]:
    return parse_flights(await client.search(build_params(item), "flight"), item)
