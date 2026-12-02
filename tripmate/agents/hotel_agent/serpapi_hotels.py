"""SerpApi Google Hotels adapter: raw provider JSON -> HotelOffer (RULES.md #21)."""

import hashlib
import re
from datetime import timedelta

from tripmate.shared import geo
from tripmate.shared import serpapi_client as client
from tripmate.shared.schemas import HotelItem, HotelOffer, Money
from tripmate.shared.serpapi_client import SearchError

__all__ = ["SearchError", "build_params", "parse_hotels", "sanitise", "search_hotels"]
MAX_DESCRIPTION = 300
_URL = re.compile(r"(https?://|www\.)\S+", re.IGNORECASE)
_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def sanitise(text: str | None) -> str:
    """Provider text is untrusted data (RULES.md #15): strip links/control chars, cap length."""
    text = _CTRL.sub(" ", _URL.sub("", text or ""))
    return " ".join(text.split())[:MAX_DESCRIPTION]


def build_params(item: HotelItem, adults: int = 1) -> dict:
    return {
        "engine": "google_hotels", "q": f"hotels near {item.near}",
        "check_in_date": item.check_in.isoformat(),
        "check_out_date": (item.check_in + timedelta(days=item.nights)).isoformat(),
        "adults": adults, "currency": "INR", "gl": "in", "hl": "en",
    }


def parse_hotels(raw: dict, item: HotelItem, center: tuple[float, float] | None) -> list[HotelOffer]:
    offers = []
    for p in raw.get("properties", []):
        nightly = (p.get("rate_per_night") or {}).get("extracted_lowest")
        if not isinstance(nightly, int):
            continue  # unpriced listings can't be booked or compared
        total = (p.get("total_rate") or {}).get("extracted_lowest")
        total = total if isinstance(total, int) else nightly * item.nights
        gps = p.get("gps_coordinates") or {}
        lat, lon = gps.get("latitude"), gps.get("longitude")
        key = f"{p.get('property_token') or p.get('name')}|{item.check_in}|{item.nights}|{total}"
        offers.append(HotelOffer(
            offer_id="sht_" + hashlib.sha1(key.encode()).hexdigest()[:16],
            item_id=item.item_id,
            provider="serpapi",
            name=p.get("name", "Unnamed property"),
            kind="vacation_rental" if p.get("type") == "vacation rental" else "hotel",
            check_in=item.check_in, nights=item.nights,
            stars=p.get("extracted_hotel_class"),
            rating=p.get("overall_rating"),
            price_per_night=Money.from_rupees(nightly),
            total=Money.from_rupees(total),
            lat=lat, lon=lon,
            distance_km=round(geo.haversine_km(center, (lat, lon)), 2) if center and lat is not None else None,
            amenities=p.get("amenities") or [],
            description=sanitise(p.get("description")),
        ))
    return offers


async def search_hotels(item: HotelItem) -> list[HotelOffer]:
    raw = await client.search(build_params(item), "hotel")
    return parse_hotels(raw, item, geo.resolve_near(item.near))
