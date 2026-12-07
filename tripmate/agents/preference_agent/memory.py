"""Preference / Memory Agent: what the user likes and where they stayed, in pgvector (COMPONENTS §2).

Every query filters by user_id in SQL before any similarity search (RULES.md #18). Memories hold history, never
live prices. Free text is stored for display and search only; ranking uses the structured hints (soft).
"""

import hashlib
import json
from datetime import date, datetime

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from tripmate.shared import geo
from tripmate.shared.embeddings import embed, vector_literal
from tripmate.shared.schemas import HotelOffer, Preference, PreferenceHints

Kind = str  # 'preference' | 'hotel_stay' | 'trip'
LIKE_PRICE_BAND = 0.4  # "like my Goa trip": within ±40 % of what the user paid per night
FILLER = {"my", "the", "a", "trip", "stay", "hotel", "holiday", "vacation", "last", "previous", "in", "to", "at"}
COLUMNS = ("id, kind, content, city, trip_date, star_rating, price_per_night_minor, amenities, rating, source_ref, "
           "hints, created_at")


class Memory(BaseModel):
    id: int
    kind: str
    content: str
    city: str | None = None
    trip_date: date | None = None
    star_rating: int | None = None
    price_per_night_minor: int | None = None
    amenities: list[str] | None = None
    rating: float | None = None
    source_ref: str | None = None
    hints: PreferenceHints = PreferenceHints()
    created_at: datetime


async def save_preferences(pool: AsyncConnectionPool, user_id: str, prefs: list[Preference]) -> list[str]:
    prefs = list({p.text.strip(): p for p in prefs if p.text.strip()}.values())
    vectors = await embed(pool, [p.text.strip() for p in prefs])
    async with pool.connection() as conn:
        for p, v in zip(prefs, vectors, strict=True):
            text = p.text.strip()
            await conn.execute(
                """INSERT INTO user_memory (user_id, kind, content, source_ref, hints, embedding)
                   VALUES (%s, 'preference', %s, %s, %s, %s::vector)
                   ON CONFLICT (user_id, kind, source_ref) DO UPDATE SET hints = EXCLUDED.hints""",
                (user_id, text, hashlib.sha256(text.lower().encode()).hexdigest()[:32],
                 Jsonb(p.hints.model_dump()), vector_literal(v)))
    return [p.text.strip() for p in prefs]


async def save_hotel_stay(pool: AsyncConnectionPool, user_id: str, booking_ref: str, offer: HotelOffer,
                          near: str | None) -> None:
    """Trip summary after a confirmed hotel booking; once per booking (source_ref = booking ref)."""
    city = geo.city_of(near)
    parts = [offer.name, city.title()]
    if offer.stars:
        parts.append(f"{offer.stars}★")
    if offer.rating:
        parts.append(f"rated {offer.rating}")
    parts.append(f"{offer.price_per_night.display()}/night")
    content = " · ".join(parts) + (f" · {', '.join(offer.amenities[:6])}" if offer.amenities else "")
    # Embedded with the provider description so "like this stay" can compare hotels; the description is never
    # shown to an LLM (RULES.md #15).
    [v] = await embed(pool, [f"{content}. {offer.description}"])
    async with pool.connection() as conn:
        await conn.execute(
            """INSERT INTO user_memory (user_id, kind, content, city, trip_date, star_rating, price_per_night_minor,
                                        amenities, rating, source_ref, embedding)
               VALUES (%s, 'hotel_stay', %s, %s, %s, %s, %s, %s, %s, %s, %s::vector)
               ON CONFLICT (user_id, kind, source_ref) DO NOTHING""",
            (user_id, content, city, offer.check_in, offer.stars, offer.price_per_night.amount_minor,
             offer.amenities, offer.rating, booking_ref, vector_literal(v)))


async def forget_stay(pool: AsyncConnectionPool, user_id: str, booking_ref: str) -> bool:
    """A cancelled booking is not a past stay: "like my Delhi trip" must never match it."""
    async with pool.connection() as conn:
        row = await (await conn.execute(
            "DELETE FROM user_memory WHERE user_id=%s AND kind='hotel_stay' AND source_ref=%s RETURNING id",
            (user_id, booking_ref))).fetchone()
    return row is not None


def _memory(row: dict) -> Memory:
    return Memory.model_validate({**row, "hints": row.get("hints") or {}})


async def list_memories(pool: AsyncConnectionPool, user_id: str) -> list[Memory]:
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            f"SELECT {COLUMNS} FROM user_memory WHERE user_id=%s ORDER BY created_at DESC, id DESC LIMIT 100",
            (user_id,))).fetchall()
    return [_memory(r) for r in rows]


async def delete_memory(pool: AsyncConnectionPool, user_id: str, memory_id: int) -> bool:
    async with pool.connection() as conn:
        row = await (await conn.execute("DELETE FROM user_memory WHERE id=%s AND user_id=%s RETURNING id",
                                        (memory_id, user_id))).fetchone()
    return row is not None


async def recall(pool: AsyncConnectionPool, user_id: str, query: str, kinds: tuple[Kind, ...] = ("preference",),
                 k: int = 5) -> list[Memory]:
    [q] = await embed(pool, [query])
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            f"""SELECT {COLUMNS} FROM user_memory WHERE user_id=%s AND kind = ANY(%s)
                ORDER BY embedding <=> %s::vector LIMIT %s""", (user_id, list(kinds), vector_literal(q), k))).fetchall()
    return [_memory(r) for r in rows]


def merge_hints(memories: list[Memory]) -> PreferenceHints:
    hints = [m.hints for m in memories if m.kind == "preference"]
    windows = [h.time_window for h in hints if h.time_window != "any"]
    stars = [h.hotel_min_stars for h in hints if h.hotel_min_stars]
    return PreferenceHints(
        preferred_airlines=list(dict.fromkeys(a.upper() for h in hints for a in h.preferred_airlines)),
        avoid_red_eye=any(h.avoid_red_eye for h in hints),
        time_window=windows[0] if windows else "any",
        hotel_min_stars=max(stars) if stars else None,
        hotel_extras=list(dict.fromkeys(e for h in hints for e in h.hotel_extras)))


async def find_reference(pool: AsyncConnectionPool, user_id: str, text: str) -> Memory | None:
    """Two-step retrieval, step 1: resolve "my Goa trip" by metadata (city), never by guessing."""
    words = [w for w in text.replace(",", " ").split() if w.lower() not in FILLER]
    place = geo.city_of(" ".join(words))
    if not place:
        return None
    async with pool.connection() as conn:
        row = await (await conn.execute(
            f"""SELECT {COLUMNS} FROM user_memory WHERE user_id=%s AND kind='hotel_stay'
                AND (city ILIKE %s OR content ILIKE %s) ORDER BY trip_date DESC NULLS LAST, id DESC LIMIT 1""",
            (user_id, f"{place}%", f"%{place}%"))).fetchone()
    return _memory(row) if row else None


async def rank_like(pool: AsyncConnectionPool, offers: list[HotelOffer], ref: Memory) -> list[tuple[HotelOffer, str]]:
    """Step 2: hard filters from the reference's attributes, then similarity to it. Each hotel gets a reason."""
    band = ref.price_per_night_minor
    kept = [h for h in offers
            if (not ref.star_rating or (h.stars or 0) >= ref.star_rating)
            and (not band or abs(h.price_per_night.amount_minor - band) <= band * LIKE_PRICE_BAND)]
    if not kept:
        return []
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT embedding::text AS v FROM user_memory WHERE id=%s", (ref.id,))).fetchone()
    ref_vec = json.loads(row["v"])
    vectors = await embed(pool, [f"{h.name}. {', '.join(h.amenities[:6])}. {h.description}" for h in kept])
    sims = [sum(a * b for a, b in zip(ref_vec, v, strict=True)) for v in vectors]
    ref_amenities = {a.lower() for a in ref.amenities or []}
    out = []
    for h, sim in sorted(zip(kept, sims, strict=True), key=lambda p: (-p[1], p[0].total.amount_minor)):
        shared = [a for a in h.amenities if a.lower() in ref_amenities][:2]
        lead = f"{h.stars}★" if h.stars else "Similar"
        extra = f" with {', '.join(shared)}" if shared else ""
        out.append((h, f"{lead}{extra}, like your {(ref.city or 'past').title()} stay"))
    return out
