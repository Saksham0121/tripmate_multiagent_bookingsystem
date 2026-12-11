"""Build an A2A agent service from plain async skills (a2a-sdk 1.4, JSON-RPC binding).

Each skill has an id, a scope and a handler `async (input: dict, ctx: SkillContext) -> dict`. The caller sends one
JSON data part {"skill", "input_json"} plus the headers `Authorization: Bearer <JWT>` and `x-tripmate-skill`; the token
is checked (audience = this agent, scope = the skill's) before any work. A handler raising `NeedsInput` leaves the
task `input-required`; any other error fails the task with {"error": <class name>, "message"} (no stack traces).
"""

import json
import logging
from collections import OrderedDict
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from a2a.helpers.proto_helpers import (
    get_data_parts,
    new_data_message,
    new_data_part,
    new_task_from_user_message,
)
from a2a.server.agent_execution import AgentExecutor, RequestContext
from a2a.server.request_handlers import DefaultRequestHandler
from a2a.server.routes import add_a2a_routes_to_fastapi, create_agent_card_routes, create_jsonrpc_routes
from a2a.server.tasks import InMemoryTaskStore, TaskUpdater
from a2a.types import (
    AgentCapabilities,
    AgentCard,
    AgentInterface,
    AgentSkill,
    HTTPAuthSecurityScheme,
    Role,
    SecurityRequirement,
    SecurityScheme,
    StringList,
    TaskState,
)
from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse

from tripmate.shared import logs, scenarios
from tripmate.shared.agent_auth import AuthError, verify
from tripmate.shared.tracing import agent_span

RPC_PATH = "/a2a"
SKILL_HEADER = "x-tripmate-skill"
log = logging.getLogger(__name__)


class NeedsInput(Exception):
    def __init__(self, question: dict):
        super().__init__(question.get("question", "input required"))
        self.question = question


@dataclass
class SkillContext:
    user_id: str | None  # from the verified token's `sub`, never from the payload
    task_id: str
    context_id: str
    claims: dict = field(default_factory=dict)


@dataclass
class Skill:
    id: str
    description: str
    scope: str
    handler: Callable[[dict, SkillContext], Awaitable[dict]]
    examples: list[str] = field(default_factory=list)


def scope_of(skill: AgentSkill) -> str | None:
    for req in skill.security_requirements:
        for scopes in req.schemes.values():
            return scopes.list[0] if scopes.list else None
    return None


def build_card(name: str, description: str, url: str, skills: list[Skill], version: str = "1.0.0",
               rpc_path: str = RPC_PATH) -> AgentCard:
    return AgentCard(
        name=name, description=description, version=version,
        supported_interfaces=[AgentInterface(url=f"{url}{rpc_path}", protocol_binding="JSONRPC", protocol_version="1.0")],
        capabilities=AgentCapabilities(streaming=False),
        default_input_modes=["application/json"], default_output_modes=["application/json"],
        security_schemes={"bearer": SecurityScheme(http_auth_security_scheme=HTTPAuthSecurityScheme(
            scheme="bearer", bearer_format="JWT", description="Short-lived token from the TripMate orchestrator"))},
        skills=[AgentSkill(id=s.id, name=s.id.replace("_", " ").capitalize(), description=s.description,
                           tags=[name], examples=s.examples, input_modes=["application/json"],
                           output_modes=["application/json"],
                           security_requirements=[SecurityRequirement(schemes={"bearer": StringList(list=[s.scope])})])
                for s in skills],
    )


class SkillExecutor(AgentExecutor):
    def __init__(self, name: str, skills: dict[str, Skill]):
        self.name, self.skills = name, skills

    async def execute(self, context: RequestContext, event_queue) -> None:
        task = context.current_task
        if task is None:
            task = new_task_from_user_message(context.message)
            await event_queue.enqueue_event(task)
        up = TaskUpdater(event_queue, task.id, task.context_id)

        async def fail(kind: str, message: str):
            await up.failed(new_data_message({"error": kind, "message": message}, role=Role.ROLE_AGENT,
                                             task_id=task.id, context_id=task.context_id))
        data = (get_data_parts(context.message.parts) or [{}])[0]
        headers = (context.call_context.state or {}).get("headers", {}) if context.call_context else {}
        skill = self.skills.get(data.get("skill", ""))
        if skill is None or headers.get(SKILL_HEADER) != skill.id:
            return await fail("UnknownSkill", f"{self.name} has no skill {data.get('skill')!r}")
        try:  # second check (defence in depth): the HTTP middleware already verified the same header
            claims = verify(headers.get("authorization"), self.name, skill.scope)
        except AuthError as e:
            return await fail("AuthError", e.detail)
        ctx = SkillContext(user_id=claims.get("sub"), task_id=task.id, context_id=task.context_id, claims=claims)
        try:
            out = await skill.handler(json.loads(data.get("input_json") or "{}"), ctx)
        except NeedsInput as q:
            await up.requires_input(new_data_message(q.question, role=Role.ROLE_AGENT, task_id=task.id,
                                                     context_id=task.context_id))
            return
        except Exception as e:  # noqa: BLE001 - reported to the caller as data, never a stack trace
            log.info("%s.%s failed: %s", self.name, skill.id, type(e).__name__)
            return await fail(type(e).__name__, str(e))
        # JSON text, not a protobuf Struct: Struct numbers are doubles and money must stay integer paise (RULES.md #7).
        body = json.dumps(jsonable_encoder(out))
        await up.add_artifact([new_data_part({"schema": f"tripmate.{skill.id}.v1", "output_json": body})], name=skill.id)
        await up.complete()

    async def cancel(self, context: RequestContext, event_queue) -> None:
        raise NotImplementedError("skills are short; nothing to cancel")


def token_check(name: str, scopes: dict[str, str], rpc_path: str = RPC_PATH):
    """HTTP middleware: no valid scoped token for the named skill -> 401/403 before any A2A handling.
    The Agent Card stays public. Works for any Starlette app (ours and Google ADK's)."""
    async def authenticate(request: Request, call_next):
        if request.method == "POST" and request.url.path == rpc_path:
            scope = scopes.get(request.headers.get(SKILL_HEADER, ""))
            if scope is None:
                return JSONResponse({"error": "unknown skill"}, status_code=400)
            try:
                claims = verify(request.headers.get("authorization"), name, scope)
            except AuthError as e:
                return JSONResponse({"error": e.detail}, status_code=e.status)
            token = logs.bind(agent=name, user_id=claims.get("sub"), skill=request.headers[SKILL_HEADER])
            acting = scenarios.acting_user.set(claims.get("sub"))
            try:
                with agent_span(f"agent.{name}.{request.headers[SKILL_HEADER]}", dict(request.headers)):
                    return await call_next(request)
            finally:
                scenarios.acting_user.reset(acting)
                logs.unbind(token)
        return await call_next(request)
    return authenticate


FINISHED = frozenset({TaskState.TASK_STATE_COMPLETED, TaskState.TASK_STATE_FAILED, TaskState.TASK_STATE_CANCELED,
                      TaskState.TASK_STATE_REJECTED})
KEEP_FINISHED = 1000


class BoundedTaskStore(InMemoryTaskStore):
    """The SDK's in-memory store keeps every task forever: one per call, holding its input and output, so an agent's
    RAM grows until it is killed. Finished tasks are kept only until KEEP_FINISHED newer ones have finished (a
    caller may still read a task right after it ends); input-required tasks stay until they finish.
    # shortcut: per-process memory; a Postgres/Redis task store if callers ever poll tasks across replicas"""

    def __init__(self, keep: int | None = None):
        super().__init__()
        self.keep, self._finished = keep or KEEP_FINISHED, OrderedDict()

    async def save(self, task, context) -> None:
        await super().save(task, context)
        if task.status.state in FINISHED:
            self._finished[task.id] = context
            self._finished.move_to_end(task.id)
            while len(self._finished) > self.keep:
                old, ctx = self._finished.popitem(last=False)
                await self.delete(old, ctx)


def make_agent_app(name: str, description: str, url: str, skills: list[Skill]) -> FastAPI:
    by_id = {s.id: s for s in skills}
    card = build_card(name, description, url, skills)
    app = FastAPI(title=name)
    app.middleware("http")(token_check(name, {s.id: s.scope for s in skills}))

    @app.get("/health")
    async def health() -> dict:
        return {"status": "ok", "agent": name}

    handler = DefaultRequestHandler(agent_executor=SkillExecutor(name, by_id), task_store=BoundedTaskStore(),
                                    agent_card=card)
    add_a2a_routes_to_fastapi(app, agent_card_routes=create_agent_card_routes(card),
                              jsonrpc_routes=create_jsonrpc_routes(handler, rpc_url=RPC_PATH))
    app.state.card = card
    return app
