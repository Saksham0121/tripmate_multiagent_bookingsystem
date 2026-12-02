"""P3.1 pgvector + embeddings: extension, 768-dim vectors, cache, cosine search. The embedding API is faked."""

import math
import uuid

import pytest

from tripmate.shared import embeddings
from tripmate.shared.embeddings import DIMS, vector_literal

pytestmark = pytest.mark.db


def fake_vector(text: str) -> list[float]:
    """Deterministic unit vector per text (no network)."""
    seed = sum(ord(c) for c in text)
    v = [math.sin(seed * (i + 1)) for i in range(DIMS)]
    n = math.sqrt(sum(x * x for x in v))
    return [x / n for x in v]


@pytest.fixture
def calls(monkeypatch):
    seen = []

    async def fake_call(texts):
        seen.append(list(texts))
        return [fake_vector(t) for t in texts]
    monkeypatch.setattr(embeddings, "_call", fake_call)
    return seen


async def test_vector_extension_installed(pool):
    async with pool.connection() as c:
        row = await (await c.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")).fetchone()
    assert row is not None


def test_vector_literal_checks_dimensions():
    assert vector_literal([0.5] * DIMS).startswith("[0.5")
    with pytest.raises(ValueError):
        vector_literal([0.5] * 3)


async def test_embed_caches_and_keeps_order(pool, calls):
    a, b, c = (f"text {uuid.uuid4()}" for _ in range(3))
    first = await embeddings.embed(pool, [a, b])
    assert calls == [[a, b]] and len(first) == 2 and len(first[0]) == DIMS
    again = await embeddings.embed(pool, [b, c, a])  # only c is new
    assert calls[-1] == [c] and len(calls) == 2
    assert again[0] == pytest.approx(first[1], abs=1e-6) and again[2] == pytest.approx(first[0], abs=1e-6)
    assert await embeddings.embed(pool, []) == []


async def test_embed_failure_raises_embedding_error(pool, monkeypatch):
    async def down(texts):
        raise RuntimeError("503")
    monkeypatch.setattr(embeddings, "_call", down)
    with pytest.raises(embeddings.EmbeddingError):
        await embeddings.embed(pool, [f"x {uuid.uuid4()}"])


async def test_cosine_search_returns_nearest_first(pool, calls):
    user = f"u-{uuid.uuid4()}"
    texts = ["4-star beach resort in Goa with pool", "budget hostel near Mumbai station", "Goa beach hotel, pool, spa"]
    vectors = await embeddings.embed(pool, texts)
    async with pool.connection() as c:
        for t, v in zip(texts, vectors, strict=True):
            await c.execute("INSERT INTO user_memory (user_id, kind, content, embedding) VALUES (%s, 'preference', %s, "
                            "%s::vector)", (user, t, vector_literal(v)))
        rows = await (await c.execute(
            "SELECT content FROM user_memory WHERE user_id=%s ORDER BY embedding <=> %s::vector LIMIT 2",
            (user, vector_literal(vectors[0])))).fetchall()
    assert rows[0]["content"] == texts[0]  # identical vector is nearest


@pytest.mark.live
async def test_live_gemini_embeddings_are_768_dims():
    out = await embeddings._call(["4-star beach resort in Goa with pool", "airport hotel in Delhi"])
    assert [len(v) for v in out] == [DIMS, DIMS]
