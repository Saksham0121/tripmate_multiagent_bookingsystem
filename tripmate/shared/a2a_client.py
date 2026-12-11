"""Orchestrator side of A2A: discover agents from their cards and call skills by id (COMPONENTS §6).

Routing is by skill id found in the fetched Agent Cards, never by a hard-coded agent name. Each call carries a fresh
token for that agent (aud) and skill (scope) and the user it acts for (sub). Only read/quote skills are retried once
after a transport error; side-effect skills never are (RULES.md #9: their ledger keys make a later retry safe).
"""

import asyncio
import json
import weakref
from collections.abc import Callable

import httpx
from a2a.client import ClientCallContext, ClientConfig, ClientFactory
from a2a.client.card_resolver import A2ACardResolver
from a2a.helpers.proto_helpers import get_data_parts, new_data_message
from a2a.types import AgentCard, Role, SendMessageRequest, TaskState

from tripmate.shared import metrics
from tripmate.shared.a2a_server import SKILL_HEADER, scope_of
from tripmate.shared.agent_auth import ISSUER, issue_token
from tripmate.shared.tracing import inject_trace_headers

TIMEOUT_S = 60


class AgentCallError(RuntimeError):
    def __init__(self, skill: str, kind: str, message: str):
        super().__init__(f"{skill}: {kind}: {message}")
        self.skill, self.kind = skill, kind


class InputRequired(Exception):
    def __init__(self, question: dict, task_id: str, context_id: str):
        super().__init__(question.get("question", "input required"))
        self.question, self.task_id, self.context_id = question, task_id, context_id


class AgentDirectory:
    def __init__(self, base_urls: list[str], transport_for: Callable[[str], httpx.AsyncBaseTransport] | None = None,
                 errors: dict[str, type[Exception]] | None = None, retry_skills: frozenset[str] = frozenset(),
                 issuer: str = ISSUER):
        # Unbounded connections, as before (no pool wait); idle keep-alive connections are reused.
        self.base_urls, self.transport_for = base_urls, transport_for or (lambda url: httpx.AsyncHTTPTransport(
            limits=httpx.Limits(max_connections=None, max_keepalive_connections=100)))
        self.issuer = issuer
        self.errors, self.retry_skills = errors or {}, retry_skills
        self.skills: dict[str, tuple[AgentCard, str]] = {}  # skill id -> (card, scope)
        # One HTTP + A2A client per agent and event loop, reused by every call: building them costs ~3.4 ms of CPU
        # (SSL context, client setup) plus a new TCP connection per call. The pool is bound to its loop, like llm.py.
        self._clients: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict] = weakref.WeakKeyDictionary()

    async def load(self) -> "AgentDirectory":
        found = {}
        for url in self.base_urls:
            async with httpx.AsyncClient(transport=self.transport_for(url), timeout=10) as http:
                card = await A2ACardResolver(http, url).get_agent_card()
            for s in card.skills:
                found[s.id] = (card, scope_of(s) or "")
        self.skills = found
        self._clients = weakref.WeakKeyDictionary()  # cards may have changed: build clients from the new ones
        return self

    def agent_for(self, skill: str) -> str:
        return self.skills[skill][0].name

    async def call(self, skill: str, payload: dict | None = None, *, user_id: str | None = None,
                   task_id: str | None = None, context_id: str | None = None) -> dict:
        if not self.skills:
            await self.load()  # lazily, so building the graph stays synchronous
        if skill not in self.skills:
            raise AgentCallError(skill, "UnknownSkill", "no discovered agent offers this skill")
        attempts = 2 if skill in self.retry_skills else 1
        for attempt in range(attempts):
            try:
                async with metrics.timed("a2a_call_ms", skill=skill):
                    return await self._call_once(skill, payload or {}, user_id, task_id, context_id)
            except Exception as e:
                # The A2A client wraps network errors; surface the transport error itself.
                cause = e if isinstance(e, httpx.TransportError) else e.__cause__
                if not isinstance(cause, httpx.TransportError):
                    raise
                if attempt + 1 == attempts:
                    raise cause from e
        raise AssertionError("unreachable")

    def _client_for(self, card: AgentCard):
        url = card.supported_interfaces[0].url
        per_loop = self._clients.setdefault(asyncio.get_running_loop(), {})
        if url not in per_loop:
            http = httpx.AsyncClient(transport=self.transport_for(url), timeout=TIMEOUT_S)
            per_loop[url] = ClientFactory(ClientConfig(httpx_client=http, streaming=False)).create(card)
        return per_loop[url]

    async def _call_once(self, skill, payload, user_id, task_id, context_id) -> dict:
        card, scope = self.skills[skill]
        # Per-call headers: a fresh token for this agent + skill + user, and the trace context.
        headers = {"authorization": f"Bearer {issue_token(card.name, [scope], sub=user_id, issuer=self.issuer)}", SKILL_HEADER: skill}
        inject_trace_headers(headers)
        msg = new_data_message({"skill": skill, "input_json": json.dumps(payload)}, role=Role.ROLE_USER,
                               task_id=task_id, context_id=context_id)
        task = None
        async for resp in self._client_for(card).send_message(SendMessageRequest(message=msg),
                                                              context=ClientCallContext(service_parameters=headers)):
            task = resp.task
        if task is None:
            raise AgentCallError(skill, "NoTask", "agent returned no task")
        state = task.status.state
        if state == TaskState.TASK_STATE_COMPLETED:
            out = json.loads(get_data_parts(task.artifacts[-1].parts)[0]["output_json"])
            if not (isinstance(out, dict) and "__error__" in out):
                return out
            detail = {"error": out["__error__"]["kind"], "message": out["__error__"]["message"]}  # (ADK agents)
        else:
            detail = (get_data_parts(task.status.message.parts) or [{}])[0] if task.status.HasField("message") else {}
        if state == TaskState.TASK_STATE_INPUT_REQUIRED:
            raise InputRequired(detail, task.id, task.context_id)
        kind, message = detail.get("error", "AgentError"), detail.get("message", "agent failed")
        cls = self.errors.get(kind)
        raise cls(message) if cls else AgentCallError(skill, kind, message)
