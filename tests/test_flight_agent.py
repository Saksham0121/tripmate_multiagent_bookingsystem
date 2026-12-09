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


def test_calendar_params_and_parse():
    from tripmate.agents.flight_agent.serpapi import build_calendar_params, parse_calendar
    item = ITEM.model_copy(update={"max_stops": 0, "time_window": "morning", "cabin": "business"})
    p = build_calendar_params(item, date(2026, 12, 12), date(2026, 12, 18), ["AI", "6E"])
    assert p["engine"] == "google_flights_calendar" and p["type"] == 2 and p["stops"] == 1
    assert (p["date_range_start"], p["date_range_end"]) == ("2026-12-12", "2026-12-18")
    assert p["outbound_times"] == "5,11" and p["travel_class"] == 3 and p["include_airlines"] == "6E,AI"
    raw = {"prices": [{"outbound_date": "2026-12-19", "price": 100}, {"outbound_date": "2026-12-13", "price": 6518,
           "low_price": True}, {"outbound_date": "2026-12-12", "price": 6584}, {"outbound_date": "bad", "price": 1},
           {"outbound_date": "2026-12-14"}]}
    out = parse_calendar(raw, date(2026, 12, 12), date(2026, 12, 18))
    assert [(str(x["date"]), x["price"].amount_minor, x["low"]) for x in out] == [
        ("2026-12-12", 658400, False), ("2026-12-13", 651800, True)]


def test_calendar_airlines_follow_preference_within_policy():
    from tripmate.agents.policy_agent.policy import PolicyRules
    from tripmate.orchestrator.nodes.search import _calendar_airlines
    rules = PolicyRules(version="v", allowed_airlines=["6E", "AI"])
    assert _calendar_airlines(ITEM.model_copy(update={"preferred_airlines": []}), None) == []
    assert _calendar_airlines(ITEM.model_copy(update={"preferred_airlines": ["SG"]}), None) == ["SG"]
    assert _calendar_airlines(ITEM.model_copy(update={"preferred_airlines": []}), rules) == ["6E", "AI"]
    assert _calendar_airlines(ITEM.model_copy(update={"preferred_airlines": ["AI"]}), rules) == ["AI"]
    assert _calendar_airlines(ITEM.model_copy(update={"preferred_airlines": ["QP"]}), rules) == ["6E", "AI"]


def test_google_extras_parsed_and_price_level():
    raw = json.loads((Path(__file__).parent / "fixtures/serpapi/flights_bom_del_2026-12-16.json").read_text())
    o = serpapi.parse_flights(raw, ITEM)[0]
    assert (o.legroom, o.often_delayed, o.co2_kg, o.co2_vs_typical_pct) == ("28 in", True, 86, -17)
    assert (o.typical_low, o.typical_high) == (Money.from_rupees(6000), Money.from_rupees(7000))
    at = (lambda rupees: o.model_copy(update={"price": Money.from_rupees(rupees)}).price_level())
    assert (at(5999), at(6000), at(7000), at(7001)) == ("low", "typical", "typical", "high")
    # missing or malformed extras: the offer still parses, with nothing made up
    bare = {**raw, "price_insights": {"typical_price_range": [7000, 6000]}}
    for opt in bare["best_flights"]:
        opt["carbon_emissions"] = {"this_flight": "86 kg"}
        for seg in opt["flights"]:
            seg.pop("legroom", None)
            seg.pop("often_delayed_by_over_30_min", None)
    b = serpapi.parse_flights(bare, ITEM)[0]
    assert (b.legroom, b.often_delayed, b.co2_kg, b.typical_low, b.price_level()) == (None, False, None, None, None)
