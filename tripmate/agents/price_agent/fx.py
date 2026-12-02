"""Currency conversion via Frankfurter v2 (reference rates; fine for display/comparison, not settlement)."""

import time
from decimal import ROUND_HALF_UP, Decimal

import httpx

from tripmate.shared.schemas import Money

URL = "https://api.frankfurter.dev/v2/rate/{base}/{quote}"
TTL_S = 3600
# shortcut: per-process cache; move to Redis if several API workers need to share it
_cache: dict[tuple[str, str], tuple[float, float]] = {}


async def _fetch_rate(base: str, quote: str) -> float:
    async with httpx.AsyncClient(timeout=httpx.Timeout(10, connect=3)) as c:
        r = await c.get(URL.format(base=base, quote=quote))
        r.raise_for_status()
        return float(r.json()["rate"])


async def convert(m: Money, to: str) -> Money:
    if m.currency == to:
        return m
    key = (m.currency, to)
    hit = _cache.get(key)
    if not hit or time.monotonic() - hit[1] > TTL_S:
        hit = (await _fetch_rate(*key), time.monotonic())
        _cache[key] = hit
    amount = (Decimal(m.amount_minor) * Decimal(str(hit[0]))).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    return Money(amount_minor=int(amount), currency=to)
