"""FastAPI app: the orchestrator graph over AG-UI (SSE) at /agent, plus payment and demo endpoints.

Only the Next.js server calls this API (internal token + verified user id), except the payment webhook (signed) and
/health. A chat thread belongs to the user who started it; nobody else can run or resume it.
"""

import asyncio
import contextlib
from contextlib import asynccontextmanager
from dataclasses import asdict
from typing import Annotated, Literal

from ag_ui.core import RunAgentInput
from ag_ui.encoder import EventEncoder
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi import Path as FPath
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import BaseModel

from tripmate.agents.booking_agent import payments, sandbox_pay
from tripmate.orchestrator import events, sweeper
from tripmate.orchestrator.agents import directory
from tripmate.orchestrator.graph import build_graph
from tripmate.orchestrator.nodes.common import MAX_MESSAGES
from tripmate.orchestrator.nodes.manage import city_of, passengers_of
from tripmate.shared import metrics, resilience, scenarios
from tripmate.shared.auth import UserContext, require_admin, verify_internal
from tripmate.shared.config import UnsafeConfigError, assert_safe_mode, get_settings
from tripmate.shared.db import open_pool, setup_checkpointer
from tripmate.shared.logs import bind, setup_logging, unbind, user_hash
from tripmate.shared.schemas import BookingView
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
AdminUser = Annotated[UserContext, Depends(require_admin)]


async def limited_user(user: CurrentUser) -> UserContext:
    """The signed-in user, within their per-minute budget for the read/write routes (each costs an agent call or a
    query); /agent has its own, tighter limit."""
    if retry := await resilience.rate_limit(f"user-api:{user.user_id}", settings.user_api_per_min, 60):
        raise HTTPException(429, "too many requests, slow down", headers={"Retry-After": str(max(1, int(retry)))})
    return user


LimitedUser = Annotated[UserContext, Depends(limited_user)]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # The Postgres saver binds to the running event loop, so the graph is built here, not at import.
    if settings.provider_mode == "fixtures":  # load profile (P4.6); refused in live mode at startup
        from tripmate.shared import fixture_providers
        fixture_providers.install()
    pool = await open_pool()
    checkpointer = AsyncPostgresSaver(pool)
    await setup_checkpointer(checkpointer)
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
    sweeper_task = asyncio.create_task(sweeper.run_forever(pool, graph)) if settings.run_sweeper else None
    yield
    for task in (worker, sweeper_task):
        if task:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
    await pool.close()


# No /docs, /redoc or /openapi.json: nothing needs them and they would publish the internal API (P4.7).
app = FastAPI(title="TripMate", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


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


MAX_HISTORY = MAX_MESSAGES  # messages returned when the web server restores a chat (all that state keeps)


@app.get("/threads/{thread_id}/messages")
async def thread_messages(thread_id: Annotated[str, FPath(pattern=r"^[A-Za-z0-9_-]{8,64}$")], user: LimitedUser) -> list[dict]:
    """The chat's messages from the checkpoint, for a web server that lost its in-memory copy (a restart). Only the
    thread's owner gets them; anyone else gets an empty list, which says nothing about whether the thread exists."""
    values = (await state["graph"].aget_state({"configurable": {"thread_id": thread_id}})).values or {}
    if values.get("owner_id") != user.user_id:
        return []
    return [{"id": m.id, "role": "user" if isinstance(m, HumanMessage) else "assistant", "content": m.content}
            for m in values.get("messages", [])
            if isinstance(m, HumanMessage | AIMessage) and isinstance(m.content, str) and m.content and m.id
            ][-MAX_HISTORY:]


@app.get("/trips")
async def trips(user: LimitedUser) -> list[dict]:
    """My Trips: the caller's own bookings, newest first (RULES.md #18), each with its city and passenger count."""
    rows = (await state["agents"].call("list_bookings", user_id=user.user_id))["bookings"]
    views = [BookingView.model_validate(b) for b in rows]
    return [{**b, "city": city_of(v), "passengers": passengers_of(v) if v.kind == "flight" else None}
            for b, v in zip(rows, views, strict=True)]


@app.get("/notifications")
async def notifications(user: LimitedUser) -> dict:
    return await state["agents"].call("list_notifications", user_id=user.user_id)


@app.post("/notifications/read")
async def notifications_read(user: LimitedUser) -> dict:
    await state["agents"].call("mark_notifications_read", user_id=user.user_id)
    return {"ok": True}


@app.get("/memories")
async def memories(user: LimitedUser) -> list[dict]:
    """What TripMate remembers about the caller (Preferences tab). Own rows only (RULES.md #18)."""
    return (await state["agents"].call("list_memories", user_id=user.user_id))["memories"]


@app.delete("/memories/{memory_id}")
async def forget(memory_id: int, user: LimitedUser) -> dict:
    if not (await state["agents"].call("delete_memory", {"id": memory_id}, user_id=user.user_id))["deleted"]:
        raise HTTPException(404, "not found")
    return {"ok": True}


class CheckoutIn(BaseModel):
    order_id: str
    method: Literal["card", "upi"]
    outcome: Literal["success", "failure"]


@app.post("/sandbox-pay/checkout")
async def sandbox_checkout(body: CheckoutIn, user: LimitedUser) -> dict:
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


@app.get("/admin/scenarios")
async def admin_scenarios(user: AdminUser) -> dict:
    """Demo panel: every switch, what it shows, and how many shots are armed for this admin."""
    if settings.tripmate_mode != "demo":
        raise HTTPException(404)
    armed = await scenarios.armed(user.user_id)
    return {"scenarios": [{**asdict(s), "armed": armed.get(s.id, 0)} for s in scenarios.SCENARIOS.values()]}


class ScenarioIn(BaseModel):
    action: Literal["arm", "disarm"]


@app.post("/admin/scenarios/{scenario_id}")
async def admin_set_scenario(scenario_id: str, body: ScenarioIn, user: AdminUser) -> dict:
    if settings.tripmate_mode != "demo":
        raise HTTPException(404)
    if scenario_id not in scenarios.SCENARIOS:
        raise HTTPException(404, "unknown scenario")
    if body.action == "arm":
        await scenarios.arm(user.user_id, scenario_id)
    else:
        await scenarios.disarm(user.user_id, scenario_id)
    async with state["pool"].connection() as conn:  # who flipped what, when (audited)
        await conn.execute("INSERT INTO scenario_audit (user_id, scenario, action) VALUES (%s, %s, %s)",
                           (user.user_id, scenario_id, body.action))
    return {"scenario": scenario_id, "armed": (await scenarios.armed(user.user_id)).get(scenario_id, 0)}


@app.get("/admin/audit")
async def admin_audit(user: AdminUser) -> list[dict]:
    async with state["pool"].connection() as conn:
        rows = await (await conn.execute(
            "SELECT user_id, scenario, action, at FROM scenario_audit ORDER BY id DESC LIMIT 50")).fetchall()
    return [{"user_hash": user_hash(r["user_id"]), "scenario": r["scenario"], "action": r["action"],
             "at": r["at"].isoformat()} for r in rows]


@app.get("/admin/metrics")
async def admin_metrics(user: AdminUser) -> dict:
    snap = await metrics.snapshot()
    names = ["serpapi", "llm-groq", "llm-gemini", "embeddings", "resend"]
    snap["breakers"] = {n: await resilience.breaker(n).state() for n in names}
    return snap
