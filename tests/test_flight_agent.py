import json
from datetime import date
from pathlib import Path

import httpx
import pytest

from tripmate.agents.flight_agent import serpapi
from tripmate.shared import serpapi_client as client
from tripmate.shared.schemas import FlightItem, Money

FIXTURE = json.loads((Path(__file__).parent / "fixtures/serpapi/flights_bom_del_2026-12-15.json").read_text())
ITEM = FlightItem(item_id="leg1", origin="BOM", destination="DEL", depart_date=date(2026, 12, 15),
                  time_window="morning", max_stops=0, budget=Money.from_rupees(6000),
                  preferred_airlines=["6E", "AI"])


def test_parse_all_options():
    offers = serpapi.parse_flights(FIXTURE, ITEM)
    assert len(offers) == 58
    assert len({o.offer_id for o in offers}) == 58  # unique


def test_parse_known_flight():
    o = next(o for o in serpapi.parse_flights(FIXTURE, ITEM) if o.flight_numbers == ["6E 333"])
    assert o.airline_iata == "6E" and o.airline == "IndiGo"
    assert o.departs_at.strftime("%Y-%m-%d %H:%M") == "2026-12-15 07:45"
    assert o.stops == 0 and o.price == Money(amount_minor=658400) and o.item_id == "leg1"


def test_offer_ids_are_stable():
    a = [o.offer_id for o in serpapi.parse_flights(FIXTURE, ITEM)]
    assert a == [o.offer_id for o in serpapi.parse_flights(FIXTURE, ITEM)]


def test_params_map_nonstop():
    p = serpapi.build_params(ITEM)
    assert p["stops"] == 1 and p["type"] == 2 and p["outbound_date"] == "2026-12-15" and p["currency"] == "INR"


async def test_search_uses_fetch_and_parses(monkeypatch):
    async def fake_fetch(params):
        return FIXTURE
    monkeypatch.setattr(client, "_fetch", fake_fetch)
    monkeypatch.setattr(client, "_cache_get", lambda k: _none())
    monkeypatch.setattr(client, "_cache_set", lambda k, v, ttl=0: _none())
    assert len(await serpapi.search_flights(ITEM)) == 58


async def test_provider_error_becomes_search_error(monkeypatch):
    async def boom(params):
        raise httpx.ReadTimeout("slow")
    monkeypatch.setattr(client, "_fetch", boom)
    monkeypatch.setattr(client, "_cache_get", lambda k: _none())
    with pytest.raises(serpapi.SearchError):
        await serpapi.search_flights(ITEM)


async def test_serpapi_error_field_becomes_search_error(monkeypatch):
    async def err(params):
        return {"error": "Invalid API key"}
    monkeypatch.setattr(client, "_fetch", err)
    monkeypatch.setattr(client, "_cache_get", lambda k: _none())
    with pytest.raises(serpapi.SearchError):
        await serpapi.search_flights(ITEM)


async def _none():
    return None
