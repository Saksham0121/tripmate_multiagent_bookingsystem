import os

import psycopg
import pytest

# Tests use their own database (never the dev one). Must be set before anything reads settings.
DEV_URL = os.environ.get("DATABASE_URL") or "postgresql://tripmate:tripmate@localhost:55432/tripmate"
TEST_URL = DEV_URL.rsplit("/", 1)[0] + "/tripmate_test"
os.environ["DATABASE_URL"] = TEST_URL
os.environ["INTERNAL_API_TOKEN"] = "test-internal-token-0123456789abcdef"
os.environ["LANGFUSE_PUBLIC_KEY"] = ""  # tests never send traces (an empty env var beats the value in .env)
os.environ["AGENT_JWT_SECRET"] = "test-agent-jwt-secret-0123456789abcdef"
os.environ["AGENT_CARD_URLS"] = ""  # every agent in-process over real A2A (ASGI)
os.environ["RUN_SWEEPER"] = "false"  # tests call sweeper.sweep_once themselves
os.environ["RUN_EVENT_WORKER"] = "false"  # tests drive the relay/consumer themselves (never the dev stream)
os.environ["RESEND_API_KEY"] = ""  # tests never send email
os.environ["REDIS_PREFIX"] = "test:"  # never mix with the dev stack's metrics/limits/switches
os.environ["ADMIN_EMAILS"] = "admin@tripmate.test"
os.environ["PROVIDER_MODE"] = "real"

from tripmate.shared.config import get_settings
from tripmate.shared.db import open_pool


def _ensure_test_db() -> bool:
    try:
        with psycopg.connect(DEV_URL, connect_timeout=2, autocommit=True) as conn:
            if not conn.execute("SELECT 1 FROM pg_database WHERE datname='tripmate_test'").fetchone():
                conn.execute("CREATE DATABASE tripmate_test")
        return True
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        return False


DB_UP = _ensure_test_db()
assert get_settings().database_url.endswith("/tripmate_test")


@pytest.fixture(scope="session", autouse=True)
def _fresh_redis_state():
    """Each run starts with no leftover test limits/breakers/switches (two runs within a minute shared LLM limits)."""
    import redis
    try:
        r = redis.Redis.from_url(get_settings().redis_url, socket_timeout=2)
        for k in r.scan_iter(match=f"{get_settings().redis_prefix}*", count=500):
            r.delete(k)
    except redis.RedisError:
        pass  # Redis-backed code is best-effort; tests that need Redis fail on their own


@pytest.fixture
async def pool():
    if not DB_UP:
        pytest.skip("Postgres not running (make up)")
    p = await open_pool()
    yield p
    await p.close()


def bag_of_words_vector(text: str) -> list[float]:
    """Offline stand-in for the embedding API: texts sharing words get similar vectors."""
    import hashlib
    import math
    import re
    v = [0.0] * 768
    for w in re.findall(r"[a-z0-9]+", text.lower()):
        v[int(hashlib.md5(w.encode()).hexdigest(), 16) % 768] += 1.0
    n = math.sqrt(sum(x * x for x in v)) or 1.0
    return [x / n for x in v] if any(v) else [1.0] + [0.0] * 767


@pytest.fixture(autouse=True)
def _offline_embeddings(request, monkeypatch):
    """Tests never call the embedding API (RULES.md #23); live tests use the real one."""
    if request.node.get_closest_marker("live"):
        return
    from tripmate.shared import embeddings

    async def fake(texts):
        return [bag_of_words_vector(t) for t in texts]
    monkeypatch.setattr(embeddings, "_call", fake)


@pytest.fixture(autouse=True)
def _offline_policy(request, monkeypatch):
    """Policy rules come from a fixed extraction of the demo policy (no LLM in tests)."""
    if request.node.get_closest_marker("live"):
        return
    from tripmate.agents.policy_agent import policy

    async def fake_extract(doc, sections):
        return policy.ExtractedRules(
            allowed_airlines_iata=["6E", "AI"], allowed_airlines_section="2.1", max_cabin="economy",
            max_cabin_section="2.2", hotel_cap_metro_inr=6000, hotel_cap_other_inr=4000, hotel_cap_section="3.2",
            min_advance_days=3, min_advance_section="2.3")
    monkeypatch.setattr(policy, "_extract", fake_extract)
