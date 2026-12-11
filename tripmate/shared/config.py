from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class UnsafeConfigError(RuntimeError):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tripmate_mode: Literal["demo", "live"] = "demo"

    groq_api_key: str = ""
    groq_api_key_2: str = ""  # optional second Groq key: used when the first is rate-limited or failing
    gemini_api_key: str = ""
    serpapi_api_key: str = ""
    razorpay_key_id: str = ""
    razorpay_key_secret: str = ""
    duffel_access_token: str = ""
    resend_api_key: str = ""

    database_url: str = "postgresql://tripmate:tripmate@localhost:55432/tripmate"
    redis_url: str = "redis://localhost:56379/0"

    llm_primary_model: str = "openai/gpt-oss-120b"
    llm_fallback_model: str = "gemini-3.5-flash-lite"

    internal_api_token: str = ""  # shared by the Next.js server and this API; the browser never sees it
    payment_provider: Literal["sandbox", "razorpay"] = "sandbox"
    # Local-only secrets for the simulated gateway (test defaults; real values come from .env).
    sandbox_pay_key_secret: str = "test-sandbox-key-secret"
    payment_webhook_secret: str = "test-webhook-secret"
    tripmate_public_api_url: str = "http://localhost:8765"
    agent_jwt_secret: str = ""  # signs agent-to-agent tokens (HS256); 32+ chars
    mcp_agent_jwt_secret: str = ""  # signs the MCP server's agent tokens (Phase 5); must differ from the above
    agent_card_urls: str = ""   # comma-separated agent base URLs; empty = run every agent in-process (tests/dev)
    run_sweeper: bool = True  # resume threads stuck after payment capture / mid-compensation (P4.8; off in tests)
    run_event_worker: bool = True  # outbox relay + notification consumer inside the API process (off in tests)

    redis_prefix: str = "tm:"  # every Phase 4 Redis key (metrics, breakers, limits, scenarios); tests use "test:"
    admin_emails: str = ""  # comma-separated; may open the demo panel (P4.4)
    # Same search within this many seconds = no SerpApi call (250 searches/month); approval re-checks the price anyway.
    serpapi_cache_ttl_s: int = 1800
    hotel_address_lookup: bool = False  # off: costs 1 SerpApi search per hotel booking (owner request, 2026-12-07)
    provider_mode: Literal["real", "fixtures"] = "real"  # fixtures = load profile (P4.6), demo mode only
    user_runs_per_min: int = 10  # per user at /agent (P4.3)
    user_api_per_min: int = 120  # per user across the other user routes (trips, memories, …); the bell polls 6/min/tab

    # MCP server (Phase 5): one local user over stdio
    mcp_user_id: str = ""  # Better Auth user id the MCP server acts for; empty = refuse to start
    mcp_tools: str = "read,memory,plan"  # tool groups to expose
    mcp_calls_per_min: int = 30
    mcp_searches_per_day: int = 10  # SerpApi-backed calls (search tools, plan_trip) per user per day
    web_base_url: str = "http://localhost:3007"

    langfuse_public_key: str = ""
    langfuse_secret_key: str = ""
    langfuse_host: str = "http://localhost:3000"


LIVE_PREFIXES = ("rzp_live_", "duffel_live_")
TEST_PREFIXES = ("rzp_test_", "duffel_test_")


def assert_safe_mode(s: Settings) -> None:
    """RULES.md #6: demo mode must never hold live keys (and live mode never test keys)."""
    keys = [s.razorpay_key_id, s.duffel_access_token]
    bad = LIVE_PREFIXES if s.tripmate_mode == "demo" else TEST_PREFIXES
    if any(k.startswith(bad) for k in keys if k):
        raise UnsafeConfigError(f"{s.tripmate_mode} mode refuses keys starting with {bad}")
    if s.tripmate_mode == "live" and s.provider_mode == "fixtures":
        raise UnsafeConfigError("live mode can't use fixture providers")
    if s.tripmate_mode == "live" and s.payment_provider == "sandbox":
        raise UnsafeConfigError("live mode can't use the simulated payment gateway")


@lru_cache
def get_settings() -> Settings:
    return Settings()
