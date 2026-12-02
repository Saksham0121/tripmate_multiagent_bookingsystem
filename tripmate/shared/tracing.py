"""Langfuse tracing. Off unless init_tracing() runs with LANGFUSE_* keys (the API does; tests don't)."""

from ag_ui_langgraph import LangGraphAgent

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

    Langfuse(public_key=s.langfuse_public_key, secret_key=s.langfuse_secret_key, base_url=s.langfuse_host,
             environment=s.tripmate_mode)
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

    async def run(self, input):
        if not _enabled:
            async for event in super().run(input):
                yield event
            return
        from langfuse import propagate_attributes

        user_id = (self.config.get("configurable") or {}).get("user_id")
        with propagate_attributes(session_id=input.thread_id, user_id=user_id, trace_name="tripmate"):
            async for event in super().run(input):
                yield event


def inject_trace_headers(headers: dict) -> None:
    """W3C `traceparent` of the current span, so the called agent continues the same trace (no-op without one)."""
    from opentelemetry.propagate import inject
    inject(headers)
