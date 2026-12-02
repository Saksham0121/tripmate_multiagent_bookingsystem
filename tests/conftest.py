import os

import psycopg
import pytest

# Tests use their own database (never the dev one). Must be set before anything reads settings.
DEV_URL = os.environ.get("DATABASE_URL") or "postgresql://tripmate:tripmate@localhost:55432/tripmate"
TEST_URL = DEV_URL.rsplit("/", 1)[0] + "/tripmate_test"
os.environ["DATABASE_URL"] = TEST_URL
os.environ["INTERNAL_API_TOKEN"] = "test-internal-token-0123456789abcdef"
os.environ.pop("LANGFUSE_PUBLIC_KEY", None)  # tests never send traces
os.environ["RUN_EVENT_WORKER"] = "false"  # tests drive the relay/consumer themselves (never the dev stream)
os.environ["RESEND_API_KEY"] = ""  # tests never send email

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


@pytest.fixture
async def pool():
    if not DB_UP:
        pytest.skip("Postgres not running (make up)")
    p = await open_pool()
    yield p
    await p.close()
