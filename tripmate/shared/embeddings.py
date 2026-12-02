"""Text embeddings for memory and policy search: gemini-embedding-001 at 768 dims, cached in Postgres.

Called through Gemini's OpenAI-compatible endpoint with the same client as the LLM (no extra SDK). Each text is
embedded once: the cache key is sha256(model|text), so repeated queries and re-indexing cost no API calls.
# shortcut: vectors go to Postgres as text literals ('[...]'::vector); add the pgvector package for binary COPY
"""

import hashlib
import json

from psycopg_pool import AsyncConnectionPool

from tripmate.shared import metrics, resilience
from tripmate.shared.config import get_settings
from tripmate.shared.llm import GEMINI_URL, _client

MODEL = "gemini-embedding-001"
DIMS = 768


class EmbeddingError(RuntimeError):
    pass


def vector_literal(v: list[float]) -> str:
    if len(v) != DIMS:
        raise ValueError(f"expected {DIMS} dimensions, got {len(v)}")
    return "[" + ",".join(f"{x:.7g}" for x in v) + "]"


def _key(text: str) -> str:
    return hashlib.sha256(f"{MODEL}|{text}".encode()).hexdigest()


async def _call(texts: list[str]) -> list[list[float]]:
    async with resilience.breaker("embeddings").guard(), \
            metrics.timed("provider_latency_ms", errors="provider_errors_total", provider="gemini-embeddings"):
        resp = await _client(GEMINI_URL, get_settings().gemini_api_key).embeddings.create(
            model=MODEL, input=texts, dimensions=DIMS, timeout=20)
    return [d.embedding for d in resp.data]


async def embed(pool: AsyncConnectionPool, texts: list[str]) -> list[list[float]]:
    """Embeddings in the same order as `texts`; only texts never seen before reach the API (one batched call)."""
    if not texts:
        return []
    keys = [_key(t) for t in texts]
    async with pool.connection() as conn:
        rows = await (await conn.execute("SELECT key, embedding::text AS v FROM embedding_cache WHERE key = ANY(%s)",
                                         (keys,))).fetchall()
    found = {r["key"]: json.loads(r["v"]) for r in rows}
    missing = list(dict.fromkeys(t for t, k in zip(texts, keys, strict=True) if k not in found))
    if missing:
        try:
            fresh = await _call(missing)
        except Exception as e:  # provider down or rate-limited: callers degrade (no memory/policy context)
            raise EmbeddingError(str(e)) from e
        async with pool.connection() as conn:
            for t, v in zip(missing, fresh, strict=True):
                await conn.execute("INSERT INTO embedding_cache (key, embedding) VALUES (%s, %s::vector) "
                                   "ON CONFLICT (key) DO NOTHING", (_key(t), vector_literal(v)))
                found[_key(t)] = v
    return [found[k] for k in keys]
