"""SerpApi HTTP + Redis cache shared by the flight and hotel adapters."""

import hashlib
import json
import logging
from functools import cache

import httpx
import redis.asyncio as aioredis

from tripmate.shared.config import get_settings

log = logging.getLogger(__name__)
URL = "https://serpapi.com/search.json"
CACHE_TTL_S = 300


class SearchError(RuntimeError):
    pass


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


async def search(params: dict, what: str) -> dict:
    """Cached SerpApi call; `params` without api_key. Raises SearchError on transport or provider errors."""
    key = "serpapi:" + hashlib.sha1(json.dumps(params, sort_keys=True).encode()).hexdigest()
    raw = await _cache_get(key)
    if raw is None:
        try:
            raw = await _fetch({**params, "api_key": get_settings().serpapi_api_key})
        except httpx.HTTPError as e:
            raise SearchError(f"{what} search failed: {type(e).__name__}") from e
        if "error" in raw:
            raise SearchError(f"{what} search failed: {raw['error']}")
        await _cache_set(key, raw)
    return raw
