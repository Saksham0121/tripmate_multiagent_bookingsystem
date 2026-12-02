"""P3.9: one request = one trace across all 8 agents (W3C traceparent over A2A and through the outbox)."""

import json
import uuid
from datetime import date

import pytest
import redis.asyncio as aioredis
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.types import Command
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from tests.test_graph import FLIGHT_FIXTURES
from tests.test_hotel_agent import FIXTURE as HOTEL_FIXTURE
from tripmate.agents.booking_agent import sandbox_pay as gw
from tripmate.agents.flight_agent import serpapi
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.orchestrator import events, router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared import geo, tracing
from tripmate.shared.config import get_settings
from tripmate.shared.schemas import FlightItem, HotelItem, TripRequest

pytestmark = [pytest.mark.db, pytest.mark.redis]
EXPORTER = InMemorySpanExporter()
if not isinstance(trace.get_tracer_provider(), TracerProvider):  # set once per test process
    _provider = TracerProvider()
    _provider.add_span_processor(SimpleSpanProcessor(EXPORTER))
    trace.set_tracer_provider(_provider)

LEG = FlightItem(item_id="leg1", origin="BOM", destination="DEL", depart_date=date(2026, 12, 15), max_stops=0)
STAY = HotelItem(item_id="stay1", near="DEL airport", check_in=date(2026, 12, 15), nights=1)


@pytest.fixture
async def r():
    client = aioredis.from_url(get_settings().redis_url, decode_responses=True, socket_timeout=2)
    try:
        await client.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("Redis not running (make up)")
    yield client
    await client.aclose()


async def test_one_trace_spans_all_eight_agents(pool, r, monkeypatch):
    async def fake_route(text, today):
        return TripRequest(request_type="book_package", items=[LEG, STAY])

    async def fake_flights(item):
        return serpapi.parse_flights(json.loads(FLIGHT_FIXTURES[("BOM_DEL", "2026-12-15")].read_text()), item)

    async def fake_hotels(item):
        return serpapi_hotels.parse_hotels(HOTEL_FIXTURE, item, geo.resolve_near(item.near))
    monkeypatch.setattr(router, "route", fake_route)
    monkeypatch.setattr(serpapi, "search_flights", fake_flights)
    monkeypatch.setattr(serpapi_hotels, "search_hotels", fake_hotels)
    monkeypatch.setattr(events, "STREAM", f"trip.events.test-{uuid.uuid4()}")
    EXPORTER.clear()

    g = build_graph(InMemorySaver(), pool)
    c = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": f"u-{uuid.uuid4()}"}, "recursion_limit": 30}
    # Three separate AG-UI runs, as in the browser: TracedLangGraphAgent opens a root for the first and continues the
    # trace the router stored in state for each resume (approve, pay).
    with tracing.orchestrator_span("run"):
        root = trace.get_current_span().get_span_context().trace_id
        card = (await g.ainvoke({"messages": [HumanMessage("book")]}, c))["__interrupt__"][0].value
    picks = {i["item_id"]: i["options"][0]["offer_id"] for i in card["items"]}
    carrier = (await g.aget_state(c)).values["trace"]
    with tracing.agent_span("agent.orchestrator.resume", carrier):
        pay = (await g.ainvoke(Command(resume={"action": "approve", "selections": picks}), c))["__interrupt__"][0]
    with tracing.agent_span("agent.orchestrator.resume", carrier):
        out = await g.ainvoke(Command(resume=await gw.checkout(pool, pay.value["order_id"], "upi", "success")), c)
    assert out["status"] == "booked"
    await events.ensure_group(r)
    while await events.relay_outbox(pool, r):
        pass
    while await events.consume_once(pool, r, "c1"):
        pass  # the notification arrives later, asynchronously, yet joins the same trace

    spans = [s for s in EXPORTER.get_finished_spans() if s.name.startswith("agent.")]
    agents = {s.name.split(".")[1] for s in spans if s.context.trace_id == root}
    assert agents == {"orchestrator", "preference-agent", "policy-agent", "flight-agent", "hotel-agent", "price-agent",
                      "booking-agent", "notification-agent"}
    by_id = {s.context.span_id: s for s in EXPORTER.get_finished_spans()}
    hotel = next(s for s in spans if s.name == "agent.hotel-agent.search_hotels")
    assert hotel.parent is not None and hotel.parent.span_id in by_id  # a child, not a new root
