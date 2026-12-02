import psycopg
import pytest

from tripmate.shared.config import get_settings
from tripmate.shared.db import open_pool


def _db_up() -> bool:
    try:
        psycopg.connect(get_settings().database_url, connect_timeout=2).close()
        return True
    except Exception:  # noqa: BLE001 - any failure means "not reachable"
        return False


DB_UP = _db_up()


@pytest.fixture
async def pool():
    if not DB_UP:
        pytest.skip("Postgres not running (make up)")
    p = await open_pool()
    yield p
    await p.close()
