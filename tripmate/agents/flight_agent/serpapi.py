"""SerpApi Google Flights adapter: raw provider JSON -> FlightOffer (RULES.md #21)."""

import hashlib
import json
import logging
from datetime import datetime
from functools import cache

import httpx
import redis.asyncio as aioredis

from tripmate.shared.config import get_settings
from tripmate.shared.schemas import FlightItem, FlightOffer, Money

log = logging.getLogger(__name__)
URL = "https://serpapi.com/search.json"
CACHE_TTL_S = 300
# SerpApi `stops`: 0 any, 1 non-stop, 2 up to 1 stop, 3 up to 2 stops
STOPS_PARAM = {None: 0, 0: 1, 1: 2, 2: 3}


class SearchError(RuntimeError):
    pass


def build_params(item: FlightItem, api_key: str) -> dict:
    return {
        "engine": "google_flights", "departure_id": item.origin, "arrival_id": item.destination,
        "outbound_date": item.depart_date.isoformat(), "type": 2, "currency": "INR", "gl": "in", "hl": "en",
        "stops": STOPS_PARAM.get(item.max_stops, 0), "api_key": api_key,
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
        ))
    return offers


async def _fetch(params: dict) -> dict:
    async with httpx.AsyncClient(timeout=httpx.Timeout(15, connect=3)) as c:
        r = await c.get(URL, params=params)
        r.raise_for_status()
        return r.json()


@cache
def _redis():
    return aioredis.from_url(get_settings().redis_url, socket_timeout=1)


async def _cache_get(key: str) -> dict | None:
    try:
        v = await _redis().get(key)
        return json.loads(v) if v else None
    except Exception as e:  # noqa: BLE001 - cache is an optimisation; never fail a search because Redis is down
        log.warning("cache get failed: %s", e)
        return None


async def _cache_set(key: str, value: dict) -> None:
    try:
        await _redis().set(key, json.dumps(value), ex=CACHE_TTL_S)
    except Exception as e:  # noqa: BLE001 - cache must never fail a search
        log.warning("cache set failed: %s", e)


async def search_flights(item: FlightItem) -> list[FlightOffer]:
    params = build_params(item, get_settings().serpapi_api_key)
    key = "serpapi:" + hashlib.sha1(json.dumps({k: v for k, v in params.items() if k != "api_key"},
                                                sort_keys=True).encode()).hexdigest()
    raw = await _cache_get(key)
    if raw is None:
        try:
            raw = await _fetch(params)
        except httpx.HTTPError as e:
            raise SearchError(f"flight search failed: {type(e).__name__}") from e
        if "error" in raw:
            raise SearchError(f"flight search failed: {raw['error']}")
        await _cache_set(key, raw)
    return parse_flights(raw, item)
