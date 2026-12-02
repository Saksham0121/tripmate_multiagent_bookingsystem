"""FastAPI app: serves the orchestrator graph over AG-UI (SSE) at /agent."""

import logging
from contextlib import asynccontextmanager
from typing import Literal

from ag_ui_langgraph import add_langgraph_fastapi_endpoint
from fastapi import FastAPI, HTTPException, Request
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel

from tripmate.agents.booking_agent import payments, sandbox, sandbox_pay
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
            description="Searches and books flights and hotels (demo mode: no real tickets or payments).",
            graph=build_graph(checkpointer, pool),
            # shortcut: single demo user until Better Auth lands in P2.1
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


class CheckoutIn(BaseModel):
    order_id: str
    method: Literal["card", "upi"]
    outcome: Literal["success", "failure"]


@app.post("/sandbox-pay/checkout")
async def sandbox_checkout(body: CheckoutIn) -> dict:
    """The simulated gateway's checkout (stands in for Razorpay's servers). Demo mode only."""
    if settings.payment_provider != "sandbox" or settings.tripmate_mode != "demo":
        raise HTTPException(404)
    try:
        res = await sandbox_pay.checkout(state["pool"], body.order_id, body.method, body.outcome)
    except sandbox_pay.GatewayError as e:
        raise HTTPException(400, str(e)) from e
    if "signature" in res:
        sandbox_pay.emit_webhook("payment.captured", {"payment_id": res["payment_id"], "order_id": res["order_id"]})
    return res


@app.post("/webhooks/payments")
async def payment_webhook(request: Request) -> dict:
    body = await request.body()  # raw bytes: the signature covers them exactly
    try:
        result = await payments.handle_webhook(state["pool"], body, request.headers.get("x-webhook-signature", ""),
                                               request.headers.get("x-webhook-event-id", ""))
    except payments.InvalidSignature as e:
        raise HTTPException(400, "invalid signature") from e
    return {"status": result}


class FailNextIn(BaseModel):
    kind: Literal["flight", "hotel"]


@app.post("/demo/fail-next")
async def demo_fail_next(body: FailNextIn) -> dict:
    """Demo scenario switch: the next booking of this kind is rejected by the sandbox provider. Demo mode only.
    shortcut: unauthenticated and process-wide; the admin-only demo panel (P4.4) replaces it."""
    if settings.tripmate_mode != "demo":
        raise HTTPException(404)
    sandbox.FAIL_NEXT.add(body.kind)
    return {"fail_next": sorted(sandbox.FAIL_NEXT)}
