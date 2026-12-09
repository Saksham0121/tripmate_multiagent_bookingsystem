"""Record real provider responses as test fixtures. Uses SerpApi quota (1 search per missing file).

Run: uv run python scripts/record_fixtures.py        (skips files that already exist)
"""

import json
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tripmate.shared.config import get_settings

OUT = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


def flights(origin: str, dest: str, day: str) -> tuple[str, str, dict]:
    return (f"serpapi/flights_{origin.lower()}_{dest.lower()}_{day}.json", "https://serpapi.com/search.json", {
        "engine": "google_flights", "departure_id": origin, "arrival_id": dest, "outbound_date": day,
        "type": 2, "currency": "INR", "gl": "in", "hl": "en", "stops": 1})


FIXTURES = [
    flights("DEL", "BOM", "2026-12-16"),  # round-trip return leg
    flights("BOM", "DEL", "2026-12-14"),  # fare question -1 day
    flights("BOM", "DEL", "2026-12-16"),  # fare question +1 day
    ("serpapi/calendar_bom_del_2026-12-12_2026-12-20.json", "https://serpapi.com/search.json", {  # cheapest day
        "engine": "google_flights_calendar", "departure_id": "BOM", "arrival_id": "DEL", "type": 2,
        "date_range_start": "2026-12-12", "date_range_end": "2026-12-20", "currency": "INR", "gl": "in", "hl": "en",
        "stops": 0, "travel_class": 1}),
    ("frankfurter/usd_inr.json", "https://api.frankfurter.dev/v2/rate/USD/INR", {}),
]


def main() -> None:
    key = get_settings().serpapi_api_key
    for name, url, params in FIXTURES:
        path = OUT / name
        if path.exists():
            print("exists ", name)
            continue
        if "serpapi" in url:
            params = {**params, "api_key": key}
        r = httpx.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        if isinstance(data, dict) and "error" in data:
            sys.exit(f"{name}: {data['error']}")
        if isinstance(data, dict):
            data.get("search_parameters", {}).pop("api_key", None)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data))
        print("saved  ", name)


if __name__ == "__main__":
    main()
