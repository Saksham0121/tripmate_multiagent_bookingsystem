"""Langfuse tracing. No-op unless LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY are set."""

from tripmate.shared.config import get_settings


def tracing_callbacks() -> list:
    s = get_settings()
    if not (s.langfuse_public_key and s.langfuse_secret_key):
        return []
    from langfuse import Langfuse
    from langfuse.langchain import CallbackHandler

    Langfuse(public_key=s.langfuse_public_key, secret_key=s.langfuse_secret_key, base_url=s.langfuse_host,
             environment=s.tripmate_mode)
    return [CallbackHandler(public_key=s.langfuse_public_key)]
