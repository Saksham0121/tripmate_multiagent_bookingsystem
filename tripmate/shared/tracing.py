"""Langfuse tracing. Off unless init_tracing() runs with LANGFUSE_* keys (the API does; tests don't).

One request = one trace across all agents (ARCHITECTURE §10.6): the orchestrator opens a root span per run, every
A2A call carries W3C `traceparent`, each agent opens its span as a child, and the trace context also travels inside
outbox events so the asynchronous notification joins the same trace. With Langfuse on, spans go through its API
(it only exports its own spans); without it they are plain OpenTelemetry spans (tests use an in-memory exporter).
"""

from contextlib import contextmanager
from typing import ClassVar

from ag_ui_langgraph import LangGraphAgent
from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.propagate import extract, inject

from tripmate.shared.config import get_settings

_enabled = False


def init_tracing() -> list:
    """Initialise Langfuse once; returns the LangGraph callbacks to use (empty when tracing is off)."""
    global _enabled
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        return []
    from langfuse import Langfuse
    from langfuse.langchain import CallbackHandler

    from tripmate.shared.guards import mask
    Langfuse(public_key=s.langfuse_public_key, secret_key=s.langfuse_secret_key, base_url=s.langfuse_host,
             environment=s.tripmate_mode, mask=mask)  # PII never leaves in a trace (P4.5)
    _enabled = True
    return [CallbackHandler(public_key=s.langfuse_public_key)]


def openai_client_cls():
    """OpenAI client class for LLM calls: Langfuse's traced drop-in when tracing is on."""
    if _enabled:
        from langfuse.openai import AsyncOpenAI
    else:
        from openai import AsyncOpenAI
    return AsyncOpenAI


class TracedLangGraphAgent(LangGraphAgent):
    """Tags every AG-UI run with the chat thread as Langfuse session, so the run before the approval
    pause and the run after it show up together."""

    _schema_keys: ClassVar[dict[int, dict]] = {}  # graph id -> keys; shared by the per-request clones

    def get_schema_keys(self, config):
        # The library rebuilds the graph's JSON schema on every run: ~40% of API CPU under load (P4.6 profile).
        # Our graph's schema never changes per request, so compute it once per graph.
        key = id(self.graph)
        if key not in self._schema_keys:
            self._schema_keys[key] = super().get_schema_keys(config)
        return self._schema_keys[key]

    async def run(self, input):
        if not _enabled:
            async for event in super().run(input):
                yield event
            return
        from langfuse import propagate_attributes

        user_id = (self.config.get("configurable") or {}).get("user_id")
        carrier = None
        if input.resume:  # approve / pay / answer: continue the request's trace, stored in state by the router
            snap = await self.graph.aget_state({"configurable": {"thread_id": input.thread_id}})
            carrier = (snap.values or {}).get("trace")
        span = agent_span("agent.orchestrator.resume", carrier) if carrier else orchestrator_span("run")
        with propagate_attributes(session_id=input.thread_id, user_id=user_id, trace_name="tripmate"), span:
            async for event in super().run(input):
                yield event


def inject_trace_headers(carrier: dict) -> None:
    """W3C `traceparent` of the current span, so the callee continues the same trace (no-op without one)."""
    inject(carrier)


@contextmanager
def _span(name: str):
    if _enabled:
        from langfuse import get_client
        with get_client().start_as_current_observation(name=name, as_type="span"):
            yield
    else:
        with trace.get_tracer("tripmate.agents").start_as_current_span(name):
            yield


@contextmanager
def orchestrator_span(run: str):
    with _span(f"agent.orchestrator.{run}"):
        yield


@contextmanager
def agent_span(name: str, carrier: dict | None):
    """Span `name` as a child of the trace in `carrier` (HTTP headers or an event's trace field)."""
    token = otel_context.attach(extract(carrier or {}))
    try:
        with _span(name):
            yield
    finally:
        otel_context.detach(token)
