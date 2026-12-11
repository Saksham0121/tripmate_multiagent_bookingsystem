"""P3.8 Hotel Agent on Google ADK, reached over A2A like every other agent, incl. an input-required round trip."""

import uuid
from datetime import date

import httpx
import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command

from tests.test_hotel_agent import HOTELS
from tripmate.agents.hotel_agent import adk_agent, serpapi_hotels
from tripmate.orchestrator import agents as registry
from tripmate.orchestrator import router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared.a2a_client import InputRequired
from tripmate.shared.schemas import HotelItem, Money, PreferenceHints, TripRequest

STAY = HotelItem(item_id="stay1", near="DEL airport", check_in=date(2026, 12, 15), nights=1)
NEAR = sorted([h for h in HOTELS if h.distance_km is not None and h.distance_km <= 5], key=lambda h: h.total.amount_minor)
# Top two cost almost the same; only the second has free breakfast -> the agent should ask.
A = NEAR[0].model_copy(update={"offer_id": "sht_a", "name": "Alpha Inn", "total": Money.from_rupees(1000),
                                 "amenities": ["Free Wi-Fi"], "rating": 4.8})
B = NEAR[1].model_copy(update={"offer_id": "sht_b", "name": "Beta Stay", "total": Money.from_rupees(1005),
                                 "amenities": ["Free breakfast"], "rating": 4.1})
TIED = [A, B, *NEAR[2:]]


@pytest.fixture
def hotels(monkeypatch):
    found = {"offers": NEAR}

    async def search(item):
        return [o.model_copy(update={"item_id": item.item_id}) for o in found["offers"]]
    monkeypatch.setattr(serpapi_hotels, "search_hotels", search)
    return found


async def test_adk_card_and_framework():
    app = adk_agent.app(None, "http://hotel-agent.internal")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://hotel-agent.internal") as h:
        card = (await h.get("/.well-known/agent-card.json")).json()
        unauth = await h.post("/", json={}, headers={"x-tripmate-skill": "search_hotels"})
    assert card["name"] == "hotel-agent" and card["version"].endswith("adk")
    assert {s["id"] for s in card["skills"]} == {"search_hotels", "reprice_hotel", "hotel_address"}
    assert unauth.status_code == 401  # token checked before ADK sees the request
    assert isinstance(adk_agent.HotelAgent(name="x"), __import__("google.adk.agents", fromlist=["BaseAgent"]).BaseAgent)


async def test_search_over_a2a_matches_module(hotels):
    out = await registry.directory(None).call("search_hotels", {"item": STAY.model_dump(mode="json")})
    assert [o["offer_id"] for o in out["offers"]] == [o.offer_id for o in NEAR] and out["prefer"] is None
    assert all(isinstance(o["total"]["amount_minor"], int) for o in out["offers"])


async def test_input_required_round_trip_on_same_task(hotels):
    hotels["offers"] = TIED
    d = registry.directory(None)
    with pytest.raises(InputRequired) as q:
        await d.call("search_hotels", {"item": STAY.model_dump(mode="json")})
    args = q.value.question["args"]
    assert args["options"] == ["breakfast", "rating"] and "Alpha Inn" in args["question"]
    out = await d.call("search_hotels", {"item": STAY.model_dump(mode="json"), "tie_break": "breakfast"},
                       task_id=q.value.task_id, context_id=q.value.context_id)
    assert out["prefer"] == "breakfast" and len(out["offers"]) == len(TIED)


async def test_demo_switch_forces_the_question(hotels):
    adk_agent.ASK_NEXT.add("search_hotels")
    with pytest.raises(InputRequired):
        await registry.directory(None).call("search_hotels", {"item": STAY.model_dump(mode="json")})
    assert not adk_agent.ASK_NEXT  # one-shot
    assert (await registry.directory(None).call("search_hotels", {"item": STAY.model_dump(mode="json")}))["offers"]


@pytest.fixture
def run(hotels, monkeypatch):
    async def fake_route(text, today):
        return TripRequest(request_type="book_hotel", items=[STAY])
    monkeypatch.setattr(router, "route", fake_route)
    g = build_graph(InMemorySaver(), None)
    c = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": "u1"}, "recursion_limit": 25}
    return g, c


async def test_user_answers_the_hotel_agent_question(run, hotels):
    hotels["offers"] = TIED
    g, c = run
    q = (await g.ainvoke({"messages": [HumanMessage("book a hotel")]}, c))["__interrupt__"][0].value
    assert q["type"] == "agent_question" and q["agent"] == "hotel-agent" and q["options"] == ["breakfast", "rating"]
    card = (await g.ainvoke(Command(resume={"answer": "breakfast"}), c))["__interrupt__"][0].value
    assert card["type"] == "approve_trip" and card["items"][0]["options"][0]["offer_id"] == "sht_b"  # breakfast first


async def test_preference_answers_without_asking(run, hotels, monkeypatch):
    hotels["offers"] = TIED
    from tripmate.orchestrator.nodes import search
    real_plan = search.plan_search
    hints = PreferenceHints(hotel_extras=["breakfast"]).model_dump()
    monkeypatch.setattr(search, "plan_search", lambda state: real_plan({**state, "context": {"hints": hints}}))
    from tripmate.orchestrator.nodes import context as ctx_node
    monkeypatch.setattr(ctx_node.search, "plan_search", search.plan_search)
    g, c = run
    card = (await g.ainvoke({"messages": [HumanMessage("book a hotel")]}, c))["__interrupt__"][0].value
    assert card["type"] == "approve_trip" and card["items"][0]["options"][0]["offer_id"] == "sht_b"


async def test_dismissed_question_keeps_price_order(run, hotels):
    hotels["offers"] = TIED
    g, c = run
    await g.ainvoke({"messages": [HumanMessage("book a hotel")]}, c)
    card = (await g.ainvoke(Command(resume={"__agui_cancelled__": True}), c))["__interrupt__"][0].value
    assert card["items"][0]["options"][0]["offer_id"] == "sht_a"  # cheapest first, no preference applied


async def test_adk_agent_keeps_a_bounded_number_of_sessions(hotels, monkeypatch):
    from google.adk.sessions import InMemorySessionService

    from tripmate.shared import a2a_server
    monkeypatch.setattr(a2a_server, "KEEP_FINISHED", 3)
    made = []
    real = adk_agent.BoundedSessionService
    monkeypatch.setattr(adk_agent, "BoundedSessionService", lambda: made.append(real()) or made[-1])
    d = registry.directory(None)
    for _ in range(10):
        await d.call("search_hotels", {"item": STAY.model_dump(mode="json")})
    assert isinstance(made[0], InMemorySessionService)
    assert sum(len(u) for a in made[0].sessions.values() for u in a.values()) == 3  # was 10, one per call, forever
