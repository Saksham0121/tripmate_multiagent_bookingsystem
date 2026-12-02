"""FastAPI app: serves the orchestrator graph over AG-UI (SSE) at /agent."""

import logging
from contextlib import asynccontextmanager

from ag_ui_langgraph import add_langgraph_fastapi_endpoint
from fastapi import FastAPI
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from tripmate.orchestrator.graph import build_graph
from tripmate.shared.config import assert_safe_mode, get_settings
from tripmate.shared.db import open_pool
from tripmate.shared.tracing import TracedLangGraphAgent, init_tracing

logging.basicConfig(level=logging.INFO)

settings = get_settings()
assert_safe_mode(settings)  # refuse to start with live keys in demo mode (RULES.md #6)
state: dict = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The Postgres saver binds to the running event loop, so the graph is built here, not at import.
    pool = await open_pool()
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    state["pool"] = pool
    add_langgraph_fastapi_endpoint(
        app,
        TracedLangGraphAgent(
            name="tripmate",
            description="Searches and books flights (demo mode: no real tickets or payments).",
            graph=build_graph(checkpointer, pool),
            # shortcut: single demo user until Auth.js lands in P2.1
            config={"recursion_limit": 25, "configurable": {"user_id": "demo-user"},
                    "callbacks": init_tracing()},
            emit_raw_events=False,
            emit_interrupt_outcome=True,  # standard AG-UI interrupts for the CopilotKit v2 client
            enable_legacy_on_interrupt_event=False,
        ),
        "/agent",
    )
    yield
    await pool.close()


app = FastAPI(title="TripMate", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    async with state["pool"].connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok", "mode": settings.tripmate_mode}
