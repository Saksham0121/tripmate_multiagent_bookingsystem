"""Run every agent as its own A2A server (dev), each with its own DB pool: `uv run python scripts/agents.py`.

Then start the API with AGENT_CARD_URLS=http://localhost:8801,...,http://localhost:8807 so the orchestrator
discovers them from their cards over HTTP (compose does the same with service names).
"""

import asyncio
from contextlib import asynccontextmanager

import uvicorn

from tripmate.orchestrator.agents import AGENTS
from tripmate.shared.db import open_pool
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


async def main():
    init_tracing()
    servers = [uvicorn.Server(uvicorn.Config(build(f, f"http://localhost:{port}"), host="127.0.0.1", port=port,
                                             log_level="warning")) for f, port in AGENTS.values()]
    print("agents on", ", ".join(f"{n}:{p}" for n, (_, p) in AGENTS.items()))
    await asyncio.gather(*(s.serve() for s in servers))

if __name__ == "__main__":
    asyncio.run(main())
