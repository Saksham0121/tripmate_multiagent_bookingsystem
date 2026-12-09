"""PROVIDER_MODE=fixtures: the load profile (P4.6). Swaps only the paid/limited providers for recorded data.

- SerpApi: the raw HTTP call returns a recorded response (flights by route, nearest date; hotels by the one recording).
  Caching, request coalescing, the provider rate limit and the breaker around it stay real.
- LLM router: a fixed request chosen by keyword ("book" → flight + hotel package, else a flight search).
- Embeddings: a bag-of-words vector. Policy rules: the fixed extraction of the demo policy.
Postgres, Redis, A2A, the payment simulator and checkpoints are untouched. Demo mode only (startup refuses
fixtures in live mode). Fixtures come from tests/fixtures/serpapi, so this runs from a source checkout.
"""

import hashlib
import json
import logging
import math
import re
from datetime import date
from pathlib import Path

log = logging.getLogger(__name__)
FIXTURES = Path(__file__).resolve().parents[2] / "tests/fixtures/serpapi"


def bag_of_words_vector(text: str) -> list[float]:
    """Offline stand-in for the embedding API: texts sharing words get similar vectors (768 dims)."""
    v = [0.0] * 768
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 768] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v] if any(v) else [1.0] + [0.0] * 767


def _flight_fixture(origin: str, dest: str, day: str) -> dict:
    files = sorted(FIXTURES.glob(f"flights_{origin.lower()}_{dest.lower()}_*.json")) or sorted(
        FIXTURES.glob("flights_bom_del_*.json"))
    want = date.fromisoformat(day)
    best = min(files, key=lambda p: abs((date.fromisoformat(p.stem.rsplit("_", 1)[1]) - want).days))
    return json.loads(best.read_text())


async def fetch(params: dict) -> dict:
    if params.get("engine") == "google_flights_calendar":  # one recording; dates outside it are just absent
        return json.loads((FIXTURES / "calendar_bom_del_2026-12-12_2026-12-20.json").read_text())
    if params.get("engine") == "google_hotels":
        return json.loads((FIXTURES / "hotels_del_airport_2026-12-15.json").read_text())
    return _flight_fixture(params["departure_id"], params["arrival_id"], params["outbound_date"])


def router_output(text: str):
    from tripmate.orchestrator.router import RouterFlight, RouterHotel, RouterOutput
    book = "book" in text.lower()
    flight = RouterFlight(origin_iata="BOM", destination_iata="DEL", depart_date="2026-12-15", time_window="any",
                          max_stops=None, budget_inr=None, preferred_airlines_iata=[], cabin="economy")
    hotels = [RouterHotel(near="DEL airport", check_in="2026-12-15", nights=1, min_stars=None,
                          budget_per_night_inr=None, like_trip=None, free_breakfast=None)] if book else []
    return RouterOutput(request_type="book_package" if book else "search_flights", flights=[flight], hotels=hotels,
                        passengers=1, total_budget_inr=None, flexible_days=0, sort_by="price", booking_ref=None,
                        question=None, preferences=[], sub_requests=[], pick_option=None,
                        booking_kind="any", trip_scope="all")


def install() -> None:
    """Called at startup when PROVIDER_MODE=fixtures (API and every agent process)."""
    from tripmate.agents.policy_agent import policy
    from tripmate.orchestrator import router
    from tripmate.shared import embeddings, serpapi_client

    async def route_llm(model_cls, system, user):
        return router_output(user.rsplit("Message", 1)[-1])

    async def embed(texts):
        return [bag_of_words_vector(t) for t in texts]

    async def extract(doc, secs):
        return policy.ExtractedRules(
            allowed_airlines_iata=["6E", "AI"], allowed_airlines_section="2.1", max_cabin="economy",
            max_cabin_section="2.2", hotel_cap_metro_inr=6000, hotel_cap_other_inr=4000, hotel_cap_section="3.2",
            min_advance_days=3, min_advance_section="2.3")
    serpapi_client._fetch, router.structured_call, embeddings._call, policy._extract = fetch, route_llm, embed, extract
    log.warning("PROVIDER_MODE=fixtures: SerpApi, LLM router, embeddings and policy extraction use recorded data")
