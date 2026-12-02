"""Run agents as their own A2A servers, each with its own DB pool.

    uv run python scripts/agents.py              # all 7 on localhost:8801-8807 (dev)
    uv run python scripts/agents.py hotel-agent  # one agent (compose: one container per agent, AGENT_HOST=its name)

Then start the API with AGENT_CARD_URLS=http://localhost:8801,...,http://localhost:8807 so the orchestrator
discovers them from their cards over HTTP.
"""

import asyncio
import os
import sys
from contextlib import asynccontextmanager

import uvicorn

from tripmate.orchestrator import events
from tripmate.orchestrator.agents import AGENTS
from tripmate.shared.config import get_settings
from tripmate.shared.db import open_pool
from tripmate.shared.logs import setup_logging
from tripmate.shared.tracing import init_tracing


def build(factory, url):
    holder = {}

    @asynccontextmanager
    async def lifespan(app):
        holder["pool"] = await open_pool()
        async with original(app):  # keep the app's own startup (Google ADK attaches its A2A routes there)
            yield
        await holder["pool"].close()

    class LazyPool:  # the app is built before its pool opens; skills look the pool up per call
        def __getattr__(self, name):
            return getattr(holder["pool"], name)
    app = factory(LazyPool(), url)
    original = app.router.lifespan_context
    app.router.lifespan_context = lifespan
    return app


async def main(names: list[str]):
    setup_logging()
    init_tracing()
    if get_settings().provider_mode == "fixtures":  # load profile (P4.6)
        from tripmate.shared import fixture_providers
        fixture_providers.install()
    host = os.environ.get("AGENT_HOST", "localhost")  # the hostname other services use to reach this agent
    bind = "0.0.0.0" if host != "localhost" else "127.0.0.1"
    chosen = {n: AGENTS[n] for n in (names or AGENTS)}
    servers = [uvicorn.Server(uvicorn.Config(build(f, f"http://{host}:{port}"), host=bind, port=port,
                                             log_level="warning")) for f, port in chosen.values()]
    print("agents on", ", ".join(f"{n}:{p}" for n, (_, p) in chosen.items()), flush=True)
    jobs = [s.serve() for s in servers]
    if "notification-agent" in chosen and get_settings().run_event_worker:
        # The Notification Agent owns delivery: outbox relay + Redis Stream consumer run in its process.
        events_pool = await open_pool()
        jobs.append(events.run_forever(events_pool, get_settings().redis_url))
    await asyncio.gather(*jobs)

if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
