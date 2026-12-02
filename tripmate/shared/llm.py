"""Structured LLM calls: Groq primary, Gemini fallback, both via OpenAI-compatible APIs.

Output is schema-enforced and Pydantic-validated (RULES.md #14). Callers never parse free text.
"""

import asyncio
import logging
import weakref
from collections.abc import Awaitable, Callable

import openai
from pydantic import BaseModel

from tripmate.shared import metrics, resilience
from tripmate.shared.config import get_settings
from tripmate.shared.tracing import openai_client_cls

log = logging.getLogger(__name__)

GROQ_URL = "https://api.groq.com/openai/v1"
GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/openai/"


RPM = {"groq": 25, "groq2": 25, "gemini": 8}  # free-tier requests/min per key, shared by every process (P4.3)


class LLMUnavailableError(RuntimeError):
    pass


_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict]" = weakref.WeakKeyDictionary()


def _client(base_url: str, api_key: str):
    """One client per event loop: its HTTP pool is bound to the loop that created it."""
    per_loop = _clients.setdefault(asyncio.get_running_loop(), {})
    if (base_url, api_key) not in per_loop:  # two Groq keys share a URL: one client per key
        # SDK retries 429/5xx with exponential backoff and honours Retry-After
        per_loop[base_url, api_key] = openai_client_cls()(base_url=base_url, api_key=api_key, max_retries=2,
                                                          timeout=60)
    return per_loop[base_url, api_key]


def _caller(base_url: str, api_key: str) -> Callable[..., Awaitable[BaseModel]]:
    async def call[T: BaseModel](model_cls: type[T], system: str, user: str, model: str) -> T:
        resp = await _client(base_url, api_key).chat.completions.parse(
            model=model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format=model_cls,
            temperature=0,
        )
        parsed = resp.choices[0].message.parsed
        if parsed is None:
            raise ValueError("model returned no parsable output")
        return parsed
    return call


def _providers() -> list[tuple[str, Callable[..., Awaitable[BaseModel]], str]]:
    """In order: Groq (primary key), Groq (second key, if set: its own quota), then Gemini."""
    s = get_settings()
    return [
        ("groq", _caller(GROQ_URL, s.groq_api_key), s.llm_primary_model),
        *([("groq2", _caller(GROQ_URL, s.groq_api_key_2), s.llm_primary_model)] if s.groq_api_key_2 else []),
        ("gemini", _caller(GEMINI_URL, s.gemini_api_key), s.llm_fallback_model),
    ]


async def structured_call[T: BaseModel](model_cls: type[T], system: str, user: str) -> T:
    errors = []
    for provider, call, model in _providers():
        if await resilience.rate_limit(f"llm-{provider}", RPM[provider], 60):  # over our share: next provider now
            await metrics.inc("llm_calls_total", provider=provider, outcome="rate_limited_local")
            errors.append(f"{provider}/{model}: local rate limit")
            continue
        try:
            async with resilience.breaker(f"llm-{provider}").guard(), metrics.timed("provider_latency_ms",
                                                                                     provider=provider):
                out = await call(model_cls, system, user, model)
            await metrics.inc("llm_calls_total", provider=provider, outcome="ok")
            return out
        except Exception as e:  # noqa: BLE001 - provider down, rate-limited or invalid output: try the next one
            outcome = ("breaker_open" if isinstance(e, resilience.BreakerOpen)
                       else "rate_limited" if isinstance(e, openai.RateLimitError) else "error")
            await metrics.inc("llm_calls_total", provider=provider, outcome=outcome)
            log.warning("LLM %s/%s failed: %s", provider, model, e)
            errors.append(f"{provider}/{model}: {e}")
    raise LLMUnavailableError("; ".join(errors))
