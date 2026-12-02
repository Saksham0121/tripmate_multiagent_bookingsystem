"""One async Redis client per event loop (a client is bound to the loop that created it)."""

import asyncio
import weakref

import redis.asyncio as aioredis

from tripmate.shared.config import get_settings

_clients: "weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, aioredis.Redis]" = weakref.WeakKeyDictionary()


def get() -> aioredis.Redis:
    loop = asyncio.get_running_loop()
    client = _clients.get(loop)
    if client is None:
        client = _clients[loop] = aioredis.from_url(get_settings().redis_url, socket_timeout=2, decode_responses=True)
    return client


def key(*parts: str) -> str:
    return get_settings().redis_prefix + ":".join(parts)
