from datetime import date

import pytest

from tripmate.orchestrator import router
from tripmate.orchestrator.router import RouterFlight, RouterOutput
from tripmate.shared.schemas import FlightItem

TODAY = date(2026, 12, 2)
EXAMPLE = ("Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000. "
           "I prefer IndiGo or Air India and no layovers.")


def out(**flight):
    base = {"origin_iata": "BOM", "destination_iata": "DEL", "depart_date": "2026-12-15", "time_window": "morning",
                "max_stops": 0, "budget_inr": 6000, "preferred_airlines_iata": ["6E", "AI"], "cabin": "economy"}
    base.update(flight)
    return RouterOutput(request_type="book_flight", flights=[RouterFlight(**base)], passengers=1,
                        sort_by="price", booking_ref=None, question=None)


@pytest.fixture
def llm_returns(monkeypatch):
    def install(result):
        async def fake(model_cls, system, user):
            assert "2026-12-02" in system  # today's date is given to the model
            return result
        monkeypatch.setattr(router, "structured_call", fake)
    return install


async def test_example_request(llm_returns):
    llm_returns(out())
    req = await router.route(EXAMPLE, TODAY)
    item = req.items[0]
    assert req.request_type == "book_flight" and isinstance(item, FlightItem)
    assert (item.origin, item.destination, str(item.depart_date)) == ("BOM", "DEL", "2026-12-15")
    assert item.time_window == "morning" and item.max_stops == 0
    assert item.budget.amount_minor == 600000
    assert item.preferred_airlines == ["6E", "AI"]
    assert req.missing_fields == []


async def test_missing_date_is_reported_not_guessed(llm_returns):
    llm_returns(out(depart_date=None))
    req = await router.route("Book a flight Mumbai to Delhi", TODAY)
    assert req.missing_fields == ["leg1.depart_date"]


async def test_past_date_is_missing(llm_returns):
    llm_returns(out(depart_date="2026-11-01"))
    req = await router.route("x", TODAY)
    assert req.missing_fields == ["leg1.depart_date"]


async def test_bad_iata_is_missing(llm_returns):
    llm_returns(out(destination_iata="Delhi"))
    req = await router.route("x", TODAY)
    assert req.missing_fields == ["leg1.destination"]


async def test_out_of_scope_has_no_items(llm_returns):
    llm_returns(RouterOutput(request_type="out_of_scope", flights=[], passengers=1, sort_by="price",
                             booking_ref=None, question="write a poem"))
    req = await router.route("write a poem", TODAY)
    assert req.items == [] and req.missing_fields == []


@pytest.mark.live
async def test_live_router_example():
    req = await router.route(EXAMPLE, TODAY)
    item = req.items[0]
    assert req.request_type == "book_flight"
    assert (item.origin, item.destination, str(item.depart_date)) == ("BOM", "DEL", "2026-12-15")
    assert item.time_window == "morning" and item.max_stops == 0 and item.budget.amount_minor == 600000
    assert set(item.preferred_airlines) == {"6E", "AI"}
