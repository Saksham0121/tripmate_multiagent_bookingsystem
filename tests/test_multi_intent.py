"""P3.10 multi-intent messages and follow-ups ("the second one", "make it Air India instead")."""

import json
import uuid
from datetime import date

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.test_graph import FLIGHT_FIXTURES
from tests.test_hotel_agent import FIXTURE as HOTEL_FIXTURE
from tests.test_manage import HOTEL, paid_booking
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.orchestrator import router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared import geo
from tripmate.shared.schemas import FlightItem, HotelItem, TripRequest

pytestmark = pytest.mark.db
LEG = FlightItem(item_id="leg1", origin="BOM", destination="DEL", depart_date=date(2026, 12, 15), max_stops=0)
STAY = HotelItem(item_id="stay1", near="DEL airport", check_in=date(2026, 12, 15), nights=1)


@pytest.fixture
def chat(pool, monkeypatch):
    """Router faked by text: `routes` maps the routed sentence (last line of the router input) to a request."""
    routes, seen = {}, []

    async def fake_route(text, today):
        seen.append(text)
        last = text.strip().splitlines()[-1].split(": ", 1)[-1]
        return routes[last].model_copy(deep=True)

    async def fake_flights(item):
        path = FLIGHT_FIXTURES[(f"{item.origin}_{item.destination}", str(item.depart_date))]
        return serpapi.parse_flights(json.loads(path.read_text()), item)

    async def fake_hotels(item):
        return serpapi_hotels.parse_hotels(HOTEL_FIXTURE, item, geo.resolve_near(item.near))
    monkeypatch.setattr(router, "route", fake_route)
    monkeypatch.setattr(serpapi, "search_flights", fake_flights)
    monkeypatch.setattr(serpapi_hotels, "search_hotels", fake_hotels)
    user = f"u-{uuid.uuid4()}"
    g = build_graph(InMemorySaver(), pool)
    c = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": user}, "recursion_limit": 40}

    async def say(text):
        return await g.ainvoke({"messages": [HumanMessage(text)]}, c)

    async def resume(v):
        return await g.ainvoke(Command(resume=v), c)
    return {"routes": routes, "seen": seen, "say": say, "resume": resume, "pool": pool, "user": user}


def card(out):
    return out["__interrupt__"][0].value


async def test_two_intents_run_in_order_each_with_its_approval(chat):
    ref, _ = await paid_booking(chat["pool"], chat["user"], HOTEL)
    msg = f"Cancel {ref} and book a hotel near Delhi airport on 15 December instead"
    chat["routes"][msg] = TripRequest(request_type="cancel_booking",
                                      sub_requests=[f"Cancel booking {ref}", "Book a hotel near Delhi airport on 15 Dec"])
    chat["routes"][f"Cancel booking {ref}"] = TripRequest(request_type="cancel_booking", booking_ref=ref)
    chat["routes"]["Book a hotel near Delhi airport on 15 Dec"] = TripRequest(request_type="book_hotel", items=[STAY])
    first = await chat["say"](msg)
    assert card(first)["type"] == "approve_cancel" and card(first)["booking"]["booking_ref"] == ref
    second = await chat["resume"]({"action": "approve"})
    assert (await sandbox.get_booking(chat["pool"], chat["user"], ref)).status == "CANCELLED"
    assert card(second)["type"] == "approve_trip" and card(second)["items"][0]["item_id"] == "stay1"
    texts = [m.content for m in second["messages"]]
    assert any("one at a time" in t for t in texts) and any(f"Cancelled **{ref}**" in t for t in texts)


async def test_more_than_three_intents_are_capped_with_a_note(chat):
    subs = ["What's my PNR?", "Show my trips", "What's my PNR?", "Show my trips"]
    chat["routes"]["four things"] = TripRequest(request_type="booking_status", sub_requests=subs)
    chat["routes"]["What's my PNR?"] = TripRequest(request_type="booking_status")
    chat["routes"]["Show my trips"] = TripRequest(request_type="list_trips")
    out = await chat["say"]("four things")
    texts = [m.content for m in out["messages"]]
    assert sum(t.startswith("You have no bookings") for t in texts) == 3  # only 3 ran
    assert any("skipped" in t and "Show my trips" in t for t in texts)
    assert not out.get("pending_requests")


async def test_the_second_one_selects_the_second_shown_offer(chat):
    chat["routes"]["show flights"] = TripRequest(request_type="search_flights", items=[LEG])
    shown = (await chat["say"]("show flights"))["ranked"]["leg1"]
    chat["routes"]["book the second one"] = TripRequest(request_type="book_flight", items=[LEG], pick_option=2)
    c = card(await chat["say"]("book the second one"))
    assert c["items"][0]["options"][0]["offer_id"] == shown[1]["offer_id"]
    assert "<options_shown>" in chat["seen"][-1] and "2." in chat["seen"][-1]  # router saw the numbered options


async def test_out_of_range_pick_asks_again(chat):
    chat["routes"]["show flights"] = TripRequest(request_type="search_flights", items=[LEG])
    await chat["say"]("show flights")
    chat["routes"]["book the ninth one"] = TripRequest(request_type="book_flight", items=[LEG], pick_option=9)
    out = await chat["say"]("book the ninth one")
    assert out["status"] == "needs_info" and "__interrupt__" not in out


async def test_follow_up_sees_the_previous_request(chat):
    chat["routes"]["show flights"] = TripRequest(request_type="search_flights", items=[LEG])
    await chat["say"]("show flights")
    ai = LEG.model_copy(update={"preferred_airlines": ["AI"]})
    chat["routes"]["make it Air India instead"] = TripRequest(request_type="search_flights", items=[ai])
    out = await chat["say"]("make it Air India instead")
    assert "<previous_request>" in chat["seen"][-1] and '"BOM"' in chat["seen"][-1]
    assert all(o["airline_iata"] == "AI" for o in out["ranked"]["leg1"])
    assert out["request"]["items"][0]["depart_date"] == "2026-12-15"


@pytest.mark.parametrize("text, pick, booked", [
    ("only Air India, in the morning", None, False),  # a refinement: still just showing options
    ("book the Air India one", None, True),
    ("the second one", 2, True),                     # picking an option means booking it
])
async def test_refining_a_search_stays_a_search_unless_asked_to_book(chat, text, pick, booked):
    chat["routes"]["show flights"] = TripRequest(request_type="search_flights", items=[LEG])
    await chat["say"]("show flights")
    # The router (an LLM) may wrongly call any follow-up a booking; code decides.
    chat["routes"][text] = TripRequest(request_type="book_flight", items=[LEG], pick_option=pick)
    out = await chat["say"](text)
    assert ("__interrupt__" in out) is booked
    assert out["request"]["request_type"] == ("book_flight" if booked else "search_flights")
