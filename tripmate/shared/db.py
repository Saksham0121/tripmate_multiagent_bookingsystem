"""Postgres pool and schema bootstrap for app tables (LangGraph creates its own checkpoint tables)."""

from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from tripmate.shared.config import get_settings

# shortcut: CREATE IF NOT EXISTS instead of migrations; switch to Alembic when the schema starts changing
SCHEMA = """
CREATE TABLE IF NOT EXISTS bookings (
    id              bigserial PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    booking_ref     text UNIQUE,
    user_id         text NOT NULL,
    mode            text NOT NULL,
    status          text NOT NULL CHECK (status IN ('PENDING', 'CONFIRMED', 'FAILED', 'CANCELLED')),
    provider        text NOT NULL,
    item            jsonb NOT NULL,
    price_minor     bigint NOT NULL,
    currency        text NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS bookings_user_idx ON bookings (user_id, created_at DESC);
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'flight';
"""


def make_pool(url: str | None = None) -> AsyncConnectionPool:
    """Unopened pool (autocommit + dict rows, as LangGraph's Postgres saver requires)."""
    return AsyncConnectionPool(
        url or get_settings().database_url,
        min_size=1, max_size=10, open=False,
        kwargs={"autocommit": True, "row_factory": dict_row, "prepare_threshold": None},
    )


async def open_pool(pool: AsyncConnectionPool | None = None) -> AsyncConnectionPool:
    pool = pool or make_pool()
    await pool.open(wait=True, timeout=10)
    async with pool.connection() as conn:
        await conn.execute(SCHEMA)
    return pool
