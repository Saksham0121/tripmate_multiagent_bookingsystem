"""Postgres pool and schema bootstrap for app tables (LangGraph creates its own checkpoint tables)."""

import asyncio

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from tripmate.shared.config import get_settings

# shortcut: CREATE IF NOT EXISTS instead of migrations; switch to Alembic when the schema starts changing
SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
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
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS refund_minor bigint;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS changed_from text;
ALTER TABLE bookings ADD COLUMN IF NOT EXISTS payment_keys text[] NOT NULL DEFAULT '{}';
ALTER TABLE bookings DROP CONSTRAINT IF EXISTS bookings_status_check;
ALTER TABLE bookings ADD CONSTRAINT bookings_status_check
    CHECK (status IN ('PENDING', 'CONFIRMED', 'FAILED', 'CANCELLED', 'CHANGED'));

CREATE TABLE IF NOT EXISTS outbox (
    id           bigserial PRIMARY KEY,
    event_id     uuid NOT NULL UNIQUE,
    type         text NOT NULL,
    user_id      text NOT NULL,
    payload      jsonb NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz
);
CREATE INDEX IF NOT EXISTS outbox_unpublished_idx ON outbox (id) WHERE published_at IS NULL;

-- In-app notifications (Notification Agent). One per outbox event; emailed_at set once the email went out.
CREATE TABLE IF NOT EXISTS notifications (
    id         bigserial PRIMARY KEY,
    event_id   uuid NOT NULL UNIQUE,
    user_id    text NOT NULL,
    title      text NOT NULL,
    body       text NOT NULL,
    read_at    timestamptz,
    emailed_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS notifications_user_idx ON notifications (user_id, created_at DESC);

-- TripMate's own payment ledger (merchant side).
CREATE TABLE IF NOT EXISTS payments (
    id             bigserial PRIMARY KEY,
    order_id       text NOT NULL UNIQUE,
    receipt        text NOT NULL UNIQUE,
    booking_key    text NOT NULL,
    user_id        text NOT NULL,
    provider       text NOT NULL,
    amount_minor   bigint NOT NULL,
    currency       text NOT NULL,
    status         text NOT NULL CHECK (status IN ('CREATED', 'CAPTURED', 'FAILED')),
    payment_id     text,
    refunded_minor bigint NOT NULL DEFAULT 0,
    created_at     timestamptz NOT NULL DEFAULT now(),
    updated_at     timestamptz NOT NULL DEFAULT now()
);
-- P4.8 sweeper: which thread a payment belongs to, and its recovery bookkeeping
ALTER TABLE payments ADD COLUMN IF NOT EXISTS thread_id text;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS sweep_attempts int NOT NULL DEFAULT 0;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS sweep_done boolean NOT NULL DEFAULT false;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS sweep_checked_at timestamptz;
CREATE TABLE IF NOT EXISTS refunds (
    idempotency_key text PRIMARY KEY,
    payment_id      text NOT NULL,
    refund_id       text NOT NULL,
    amount_minor    bigint NOT NULL,
    created_at      timestamptz NOT NULL DEFAULT now()
);
-- Lookups by booking key (approval, refunds), by user (spend, billing history), refunds by payment (history), and
-- the sweeper's poll of captured payments still in progress (it runs every few seconds).
CREATE INDEX IF NOT EXISTS payments_booking_key_idx ON payments (booking_key);
CREATE INDEX IF NOT EXISTS payments_user_idx ON payments (user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS refunds_payment_idx ON refunds (payment_id);
CREATE INDEX IF NOT EXISTS payments_sweep_idx ON payments (updated_at)
    WHERE status = 'CAPTURED' AND thread_id IS NOT NULL AND NOT sweep_done;
CREATE TABLE IF NOT EXISTS scenario_audit (
    id       bigserial PRIMARY KEY,
    user_id  text NOT NULL,
    scenario text NOT NULL,
    action   text NOT NULL,
    at       timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS mcp_audit (  -- Phase 5: one row per MCP tool call; arguments hashed, never stored
    id        bigserial PRIMARY KEY,
    user_hash text NOT NULL,
    tool      text NOT NULL,
    args_hash text NOT NULL,
    outcome   text NOT NULL,
    trace_id  text,
    at        timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS webhook_events (
    event_id    text PRIMARY KEY,
    type        text NOT NULL,
    received_at timestamptz NOT NULL DEFAULT now()
);

-- Phase 3 memory (Preference Agent) and policy (Policy Agent). Never live prices (COMPONENTS §2).
CREATE TABLE IF NOT EXISTS user_memory (
    id                    bigserial PRIMARY KEY,
    user_id               text NOT NULL,
    kind                  text NOT NULL CHECK (kind IN ('preference', 'hotel_stay', 'trip')),
    content               text NOT NULL,
    city                  text,
    trip_date             date,
    star_rating           int,
    price_per_night_minor bigint,
    amenities             text[],
    rating                real,
    source_ref            text,
    hints                 jsonb NOT NULL DEFAULT '{}',
    embedding             vector(768) NOT NULL,
    created_at            timestamptz NOT NULL DEFAULT now(),
    UNIQUE (user_id, kind, source_ref)
);
ALTER TABLE user_memory ADD COLUMN IF NOT EXISTS hints jsonb NOT NULL DEFAULT '{}';
CREATE INDEX IF NOT EXISTS user_memory_user_idx ON user_memory (user_id, kind);
-- No HNSW index here: every recall filters by user (and kind), and an approximate index takes its ~40 nearest rows
-- of ALL users first, then filters, so a busy user's few past stays came back empty (measured: 0 of 3). A user has a
-- few hundred rows at most, so the (user_id, kind) index plus an exact sort is both right and fast.
DROP INDEX IF EXISTS user_memory_embedding_idx;
CREATE TABLE IF NOT EXISTS policy_chunks (
    id           bigserial PRIMARY KEY,
    policy_id    text NOT NULL,
    version      text NOT NULL,
    section_id   text NOT NULL,
    section_path text NOT NULL,
    content      text NOT NULL,
    embedding    vector(768) NOT NULL
);
CREATE INDEX IF NOT EXISTS policy_chunks_embedding_idx ON policy_chunks USING hnsw (embedding vector_cosine_ops);
CREATE TABLE IF NOT EXISTS policy_rules (
    version    text PRIMARY KEY,
    rules      jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS embedding_cache (
    key       text PRIMARY KEY,
    embedding vector(768) NOT NULL
);

-- Simulated payment gateway's own tables (stand-in for Razorpay's servers; demo mode only).
CREATE TABLE IF NOT EXISTS gw_orders (
    order_id     text PRIMARY KEY,
    receipt      text NOT NULL UNIQUE,
    amount_minor bigint NOT NULL,
    currency     text NOT NULL,
    status       text NOT NULL,
    created_at   timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS gw_payments (
    payment_id     text PRIMARY KEY,
    order_id       text NOT NULL REFERENCES gw_orders(order_id),
    amount_minor   bigint NOT NULL,
    currency       text NOT NULL,
    method         text NOT NULL,
    status         text NOT NULL CHECK (status IN ('authorized', 'captured', 'failed', 'refunded')),
    refunded_minor bigint NOT NULL DEFAULT 0,
    created_at     timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS gw_refunds (
    refund_id       text PRIMARY KEY,
    payment_id      text NOT NULL REFERENCES gw_payments(payment_id),
    amount_minor    bigint NOT NULL,
    idempotency_key text NOT NULL UNIQUE,
    created_at      timestamptz NOT NULL DEFAULT now()
);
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
    async with pool.connection() as conn, conn.transaction():
        # Several services start at once (compose); concurrent CREATE/ALTERs deadlock, so bootstrap one at a time.
        await conn.execute("SELECT pg_advisory_xact_lock(7261001)")
        await conn.execute(SCHEMA)
    return pool


async def setup_checkpointer(checkpointer, attempts: int = 5) -> None:
    """LangGraph's checkpoint migrations. Several API workers start at once and can race on a fresh database (one
    gets a duplicate migration row); the loser retries after the winner has finished."""
    for n in range(attempts):
        try:
            await checkpointer.setup()
            return
        except psycopg.Error:
            if n == attempts - 1:
                raise
            await asyncio.sleep(0.5 * (n + 1))
