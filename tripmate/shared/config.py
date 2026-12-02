from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict


class UnsafeConfigError(RuntimeError):
    pass


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    tripmate_mode: Literal["demo", "live"] = "demo"

    groq_api_key: str = ""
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


@lru_cache
def get_settings() -> Settings:
    return Settings()
