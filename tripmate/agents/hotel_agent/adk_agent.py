"""Hotel Agent on Google ADK (another framework, ARCHITECTURE §5): a deterministic custom ADK agent exposed with
ADK's own A2A adapter (`to_a2a`). The orchestrator reaches it exactly like the other agents: same card skill ids,
same JSON payload, same scoped tokens; it never knows the framework.

It asks back through an ADK long-running tool call (`ask_tie_break`), which ADK's A2A executor reports as the A2A
`input-required` state; the answer arrives as a new message on the same task.
"""

import json
from collections import OrderedDict

from google.adk.a2a.converters.part_converter import A2A_DATA_PART_END_TAG as END
from google.adk.a2a.converters.part_converter import A2A_DATA_PART_START_TAG as START
from google.adk.a2a.converters.part_converter import A2A_DATA_PART_TEXT_MIME_TYPE as MIME
from google.adk.a2a.utils.agent_to_a2a import to_a2a
from google.adk.agents import BaseAgent
from google.adk.artifacts import InMemoryArtifactService
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types
from starlette.middleware.base import BaseHTTPMiddleware

from tripmate.agents.booking_agent import sandbox
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.orchestrator.ranking import filter_hotels, has_breakfast, near_equal, rank_hotels
from tripmate.shared import a2a_server, scenarios
from tripmate.shared.a2a_server import BoundedTaskStore, Skill, build_card, token_check
from tripmate.shared.schemas import HotelItem, HotelOffer

NAME, SCOPE = "hotel-agent", "hotels.search"
RADIUS_KM = 5
OPTIONS = ["breakfast", "rating"]
ASK_NEXT: set[str] = set()  # test hook: the next search asks about its top two even without a tie (demo: hotel_tie)


def _payload(ctx) -> dict:
    for p in ctx.user_content.parts if ctx.user_content else []:
        if p.inline_data and p.inline_data.data and p.inline_data.data.startswith(START):
            return json.loads(p.inline_data.data[len(START):-len(END)])
    return {}


def tie_question(offers: list[HotelOffer], item: HotelItem, force: bool = False) -> dict | None:
    """The two best options cost almost the same but differ in free breakfast -> ask which matters more."""
    best = rank_hotels(filter_hotels(offers, item, radius_km=RADIUS_KM), "price")[:2]
    if len(best) < 2:
        return None
    a, b = best
    if force or (near_equal(a, b) and has_breakfast(a) != has_breakfast(b)):
        return {"question": f"{a.name} ({a.total.display()}) and {b.name} ({b.total.display()}) are the two best "
                            "options. Do you prefer free breakfast or the higher rating?", "options": OPTIONS}
    return None


class HotelAgent(BaseAgent):
    async def _run_async_impl(self, ctx):
        try:
            async for event in self._run(ctx):
                yield event
        except Exception as e:  # noqa: BLE001 - ADK would report a generic failure; keep the error's type for callers
            yield self._reply(ctx, "error", {"__error__": {"kind": type(e).__name__, "message": str(e)}})

    async def _run(self, ctx):
        data = _payload(ctx)
        inp = json.loads(data.get("input_json") or "{}")
        if data.get("skill") == "hotel_address":
            address = await serpapi_hotels.hotel_address(HotelOffer.model_validate(inp["offer"]))
            yield self._reply(ctx, "hotel_address", {"address": address})
            return
        if data.get("skill") == "reprice_hotel":
            price = await sandbox.reprice(HotelOffer.model_validate(inp["offer"]))
            yield self._reply(ctx, "reprice_hotel", {"price": price.model_dump()})
            return
        item = HotelItem.model_validate(inp["item"])
        offers = await serpapi_hotels.search_hotels(item)
        prefer = inp.get("tie_break")
        force = "search_hotels" in ASK_NEXT or await scenarios.take(scenarios.acting_user.get(), "hotel_tie")
        ASK_NEXT.discard("search_hotels")
        question = None if prefer is not None else tie_question(offers, item, force)
        if question:  # long-running tool call -> A2A input-required; the answer comes back on the same task
            call = types.FunctionCall(name="ask_tie_break", args=question, id=f"tie-{ctx.invocation_id}")
            yield Event(author=self.name, invocation_id=ctx.invocation_id, long_running_tool_ids={call.id},
                        content=types.Content(role="model", parts=[types.Part(function_call=call)]))
            return
        yield self._reply(ctx, "search_hotels", {"offers": [o.model_dump(mode="json") for o in offers],
                                                 "prefer": prefer if prefer in OPTIONS else None})

    def _reply(self, ctx, skill: str, out: dict) -> Event:
        body = json.dumps({"schema": f"tripmate.{skill}.v1", "output_json": json.dumps(out)}).encode()
        part = types.Part(inline_data=types.Blob(mime_type=MIME, data=START + body + END))
        return Event(author=self.name, invocation_id=ctx.invocation_id, content=types.Content(role="model", parts=[part]))


SKILLS = [Skill("search_hotels", "Search hotels for one stay; may ask a tie-break question.", SCOPE, None,
                ["near DEL airport, 15 Dec, 1 night"]),
          Skill("reprice_hotel", "Current price of a hotel offer.", SCOPE, None),
          Skill("hotel_address", "Short street address of a hotel offer.", SCOPE, None)]


class _StartOnFirstRequest:
    """ADK attaches its A2A routes in the app lifespan. Under uvicorn the lifespan runs as usual; in-process
    (httpx.ASGITransport, tests/dev) it is started once, on the first request."""

    def __init__(self, app):
        self.app, self.started, self._cm = app, False, None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            self.started = True
        elif not self.started:
            self._cm = self.app.router.lifespan_context(self.app)
            await self._cm.__aenter__()
            self.started = True
        await self.app(scope, receive, send)


class BoundedSessionService(InMemorySessionService):
    """ADK's in-memory sessions are never deleted either: one per call. Keep the newest KEEP_FINISHED (a question
    waiting for its answer lives in a recent session), like BoundedTaskStore does for A2A tasks."""

    def __init__(self):
        super().__init__()
        self._order: OrderedDict[tuple[str, str, str], None] = OrderedDict()

    def _create_session_impl(self, *, app_name, user_id, state=None, session_id=None):
        session = super()._create_session_impl(app_name=app_name, user_id=user_id, state=state, session_id=session_id)
        self._order[app_name, user_id, session.id] = None
        while len(self._order) > a2a_server.KEEP_FINISHED:
            (a, u, sid), _ = self._order.popitem(last=False)
            self._delete_session_impl(app_name=a, user_id=u, session_id=sid)
        return session


def app(pool, url: str):
    card = build_card(NAME, "Searches hotels near an airport or place (Google ADK agent).", url, SKILLS,
                      version="2.0.0-adk", rpc_path="/")
    agent = HotelAgent(name="hotel_agent")
    runner = Runner(app_name=agent.name, agent=agent, session_service=BoundedSessionService(),
                    artifact_service=InMemoryArtifactService())
    adk_app = to_a2a(agent, agent_card=card, task_store=BoundedTaskStore(), runner=runner)
    adk_app.add_middleware(BaseHTTPMiddleware, dispatch=token_check(NAME, {s.id: s.scope for s in SKILLS}, "/"))
    wrapped = _StartOnFirstRequest(adk_app)
    wrapped.router = adk_app.router  # scripts/agents.py composes the pool lifespan with ADK's
    return wrapped
