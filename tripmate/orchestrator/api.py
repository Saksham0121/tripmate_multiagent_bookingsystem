"""FastAPI app: the orchestrator graph over AG-UI (SSE) at /agent, plus payment and demo endpoints.

Only the Next.js server calls this API (internal token + verified user id), except the payment webhook (signed) and
/health. A chat thread belongs to the user who started it; nobody else can run or resume it.
"""

import asyncio
import contextlib
from contextlib import asynccontextmanager
from typing import Annotated, Literal

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import StreamingResponse
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel

from tripmate.agents.booking_agent import payments, sandbox, sandbox_pay
from tripmate.agents.hotel_agent import adk_agent as adk_hotel
from tripmate.orchestrator import events
from tripmate.orchestrator.agents import directory
from tripmate.orchestrator.graph import build_graph
from tripmate.shared import resilience
from tripmate.shared.auth import UserContext, verify_internal
from tripmate.shared.config import UnsafeConfigError, assert_safe_mode, get_settings
from tripmate.shared.db import open_pool
from tripmate.shared.logs import bind, setup_logging, unbind
from tripmate.shared.tracing import TracedLangGraphAgent, init_tracing

setup_logging()

settings = get_settings()
assert_safe_mode(settings)  # refuse to start with live keys in demo mode (RULES.md #6)
if len(settings.internal_api_token) < 32:
    raise UnsafeConfigError("INTERNAL_API_TOKEN must be set (32+ chars)")
if len(settings.agent_jwt_secret) < 32:
    raise UnsafeConfigError("AGENT_JWT_SECRET must be set (32+ chars)")
state: dict = {}
CurrentUser = Annotated[UserContext, Depends(verify_internal)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The Postgres saver binds to the running event loop, so the graph is built here, not at import.
    pool = await open_pool()
    checkpointer = AsyncPostgresSaver(pool)
    await checkpointer.setup()
    agents = directory(pool)
    graph = build_graph(checkpointer, pool, agents)
    state.update(pool=pool, graph=graph, agents=agents, agent=TracedLangGraphAgent(
        name="tripmate",
        description="Searches and books flights and hotels (demo mode: no real tickets or payments).",
        graph=graph,
        config={"recursion_limit": 25, "callbacks": init_tracing()},
        emit_raw_events=False,
        emit_interrupt_outcome=True,  # standard AG-UI interrupts for the CopilotKit v2 client
        enable_legacy_on_interrupt_event=False,
    ))
    worker = asyncio.create_task(events.run_forever(pool, settings.redis_url)) if settings.run_event_worker else None
    yield
    if worker:
        worker.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await worker
    await pool.close()


app = FastAPI(title="TripMate", lifespan=lifespan)


@app.get("/health")
async def health() -> dict:
    async with state["pool"].connection() as conn:
        await conn.execute("SELECT 1")
    return {"status": "ok", "mode": settings.tripmate_mode}


@app.post("/agent")
async def run_agent(input_data: RunAgentInput, request: Request, user: CurrentUser):
    if retry := await resilience.rate_limit(f"user-runs:{user.user_id}", settings.user_runs_per_min, 60):
        raise HTTPException(429, "too many requests, slow down", headers={"Retry-After": str(max(1, int(retry)))})
    snap = await state["graph"].aget_state({"configurable": {"thread_id": input_data.thread_id}})
    owner = (snap.values or {}).get("owner_id")
    if owner and owner != user.user_id:  # review focus 1: never run or resume someone else's thread
        raise HTTPException(403, "not your conversation")
    agent = state["agent"].clone()  # per-request copy, as ag-ui-langgraph's own endpoint does
    agent.config = {**agent.config, "configurable": {**agent.config.get("configurable", {}),
                                                     "user_id": user.user_id, "user_email": user.email}}
    encoder = EventEncoder(accept=request.headers.get("accept"))

    async def events():
        token = bind(thread_id=input_data.thread_id, user_id=user.user_id, agent="orchestrator")
        try:
            async for event in agent.run(input_data):
                yield encoder.encode(event)
        finally:
            unbind(token)
    return StreamingResponse(events(), media_type=encoder.get_content_type())


@app.get("/trips")
async def trips(user: CurrentUser) -> list[dict]:
    """My Trips: the caller's own bookings, newest first (RULES.md #18)."""
    return (await state["agents"].call("list_bookings", user_id=user.user_id))["bookings"]


@app.get("/notifications")
async def notifications(user: CurrentUser) -> dict:
    return await state["agents"].call("list_notifications", user_id=user.user_id)


@app.post("/notifications/read")
async def notifications_read(user: CurrentUser) -> dict:
    await state["agents"].call("mark_notifications_read", user_id=user.user_id)
    return {"ok": True}


@app.get("/memories")
async def memories(user: CurrentUser) -> list[dict]:
    """What TripMate remembers about the caller (Preferences tab). Own rows only (RULES.md #18)."""
    return (await state["agents"].call("list_memories", user_id=user.user_id))["memories"]


@app.delete("/memories/{memory_id}")
async def forget(memory_id: int, user: CurrentUser) -> dict:
    if not (await state["agents"].call("delete_memory", {"id": memory_id}, user_id=user.user_id))["deleted"]:
        raise HTTPException(404, "not found")
    return {"ok": True}


class CheckoutIn(BaseModel):
    order_id: str
    method: Literal["card", "upi"]
    outcome: Literal["success", "failure"]


@app.post("/sandbox-pay/checkout")
async def sandbox_checkout(body: CheckoutIn, user: CurrentUser) -> dict:
    """The simulated gateway's checkout (stands in for Razorpay's servers). Demo mode only, own orders only."""
    if settings.payment_provider != "sandbox" or settings.tripmate_mode != "demo":
        raise HTTPException(404)
    async with state["pool"].connection() as conn:
        mine = await (await conn.execute("SELECT 1 FROM payments WHERE order_id=%s AND user_id=%s",
                                         (body.order_id, user.user_id))).fetchone()
    if not mine:
        raise HTTPException(404, "order not found")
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


@app.post("/demo/ask-next")
async def demo_ask_next(user: CurrentUser) -> dict:
    """Demo switch: the Hotel Agent's next search asks its tie-break question (shows A2A input-required live).
    shortcut: process-wide and any signed-in user; the admin demo panel (P4.4) replaces it."""
    if settings.tripmate_mode != "demo":
        raise HTTPException(404)
    adk_hotel.ASK_NEXT.add("search_hotels")
    return {"ask_next": True}


class FailNextIn(BaseModel):
    kind: Literal["flight", "hotel"]


@app.post("/demo/fail-next")
async def demo_fail_next(body: FailNextIn, user: CurrentUser) -> dict:
    """Demo scenario switch: the next booking of this kind is rejected by the sandbox provider. Demo mode only.
    shortcut: any signed-in user and process-wide; the admin-only demo panel (P4.4) replaces it."""
    if settings.tripmate_mode != "demo":
        raise HTTPException(404)
    sandbox.FAIL_NEXT.add(body.kind)
    return {"fail_next": sorted(sandbox.FAIL_NEXT)}
