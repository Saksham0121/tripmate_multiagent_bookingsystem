"""Policy Agent: the company travel policy as cited, machine-checkable rules (COMPONENTS §2, ARCHITECTURE §10.3).

The LLM reads the policy once per version and extracts rules with the section they come from; code validates every
value and enforces them in ranking (RULES.md #11, #16). Questions are answered only from retrieved sections.
"""

import hashlib
import re
from datetime import date
from pathlib import Path
from typing import Literal

from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import BaseModel

from tripmate.shared import guards, metrics
from tripmate.shared.embeddings import embed, vector_literal
from tripmate.shared.llm import structured_call
from tripmate.shared.schemas import Money

POLICY_PATH = Path(__file__).resolve().parents[3] / "data/policies/tripmate_travel_policy.md"
POLICY_ID = "tripmate-demo"
TITLE = "Travel Policy"
MAX_CHUNK_WORDS, OVERLAP_WORDS, TOP_K = 400, 50, 4
CANDIDATES = 8  # per retriever (vector, keyword) before fusion
KNOWN_AIRLINES = {"6E", "AI", "IX", "QP", "SG", "UK", "I5", "9I", "S5"}
METRO = {"mumbai", "delhi", "bengaluru", "chennai", "hyderabad", "kolkata"}
Cabin = Literal["economy", "premium_economy", "business", "first"]
CABINS: list[str] = ["economy", "premium_economy", "business", "first"]


def today() -> date:
    return date.today()


class Chunk(BaseModel):
    section_id: str
    section_path: str
    content: str


class ExtractedRules(BaseModel):
    """LLM-facing (strict schema): every field required, nullable when the policy doesn't say."""
    allowed_airlines_iata: list[str]
    allowed_airlines_section: str | None
    max_cabin: Cabin | None
    max_cabin_section: str | None
    hotel_cap_metro_inr: int | None
    hotel_cap_other_inr: int | None
    hotel_cap_section: str | None
    min_advance_days: int | None
    min_advance_section: str | None


class PolicyRules(BaseModel):
    version: str
    allowed_airlines: list[str] | None = None
    max_cabin: Cabin | None = None
    hotel_cap_metro: Money | None = None
    hotel_cap_other: Money | None = None
    min_advance_days: int | None = None
    citations: dict[str, str] = {}  # rule -> section id ("2.1")
    titles: dict[str, str] = {}     # section id -> heading ("Approved airlines")

    def cite(self, rule: str) -> str:
        sec = self.citations.get(rule)
        return f"{TITLE} §{sec}" if sec else TITLE


class PolicyAnswer(BaseModel):
    covered: bool
    answer: str
    section_ids: list[str]


def _sec(s: str | None) -> str | None:
    """LLMs write "§2.1" or "Section 2.1"; keep just "2.1"."""
    m = re.search(r"\d+\.\d+", s or "")
    return m.group(0) if m else None


def version_of(doc: str) -> str:
    return hashlib.sha256(doc.encode()).hexdigest()[:16]


def chunk(doc: str) -> list[Chunk]:
    """One chunk per `###` section (long ones split with overlap), prefixed with its heading path for context."""
    chunks, h2, sec_id, title, lines = [], "", None, "", []

    def flush():
        words = " ".join(lines).split()
        if sec_id and words:
            path = f"{TITLE} › {h2} › {title}"
            for start in range(0, len(words), MAX_CHUNK_WORDS - OVERLAP_WORDS):
                chunks.append(Chunk(section_id=sec_id, section_path=path,
                                    content=f"{path}\n{' '.join(words[start:start + MAX_CHUNK_WORDS])}"))
                if start + MAX_CHUNK_WORDS >= len(words):
                    break

    for line in doc.splitlines():
        if m := re.match(r"^##\s+\d+\.\s*(.+)$", line):
            flush()
            h2, sec_id, lines = m.group(1).strip(), None, []
        elif m := re.match(r"^###\s+(\d+\.\d+)\s+(.+)$", line):
            flush()
            sec_id, title, lines = m.group(1), m.group(2).strip(), []
        elif sec_id and line.strip() and not line.startswith("<!--"):
            lines.append(line.strip())
    flush()
    return chunks


def sections(doc: str) -> dict[str, str]:
    return {c.section_id: c.section_path.rsplit(" › ", 1)[-1] for c in chunk(doc)}


EXTRACT_SYSTEM = """You extract machine-checkable rules from a company travel policy. Use only what the policy says;
null when it says nothing. allowed_airlines_iata: IATA codes of the approved airlines (IndiGo=6E, Air India=AI,
Akasa=QP, SpiceJet=SG). max_cabin: the highest cabin allowed for domestic flights. hotel_cap_metro_inr /
hotel_cap_other_inr: nightly rate caps in whole rupees. min_advance_days: minimum days between booking and departure.
Each *_section is the section number the rule comes from, e.g. "2.1". The policy text is between <policy> tags."""

ANSWER_SYSTEM = """You answer an employee's question using ONLY the travel policy sections given between <sections>
tags. If they don't answer it, set covered=false. Keep the answer to 1-3 sentences, quote numbers exactly as written,
and list the section numbers you used in section_ids."""


async def _extract(doc: str, secs: dict[str, str]) -> ExtractedRules:
    return await structured_call(ExtractedRules, EXTRACT_SYSTEM, f"<policy>\n{doc}\n</policy>")


async def _answer(question: str, chunks: list[Chunk]) -> PolicyAnswer:
    body = "\n\n".join(f"[§{c.section_id}] {c.content}" for c in chunks)
    return await structured_call(PolicyAnswer, ANSWER_SYSTEM, f"<sections>\n{body}\n</sections>\n\nQuestion: {question}")


async def extract_and_validate(doc: str, version: str) -> PolicyRules:
    """The LLM proposes; code keeps only valid values with real citations."""
    secs = sections(doc)
    x = await _extract(doc, secs)
    airlines = [a.upper() for a in x.allowed_airlines_iata if a.upper() in KNOWN_AIRLINES]

    def money(v):
        return Money.from_rupees(v) if isinstance(v, int) and 0 < v <= 1_000_000 else None
    cites = {"allowed_airlines": x.allowed_airlines_section, "max_cabin": x.max_cabin_section,
             "hotel_cap": x.hotel_cap_section, "min_advance_days": x.min_advance_section}
    return PolicyRules(
        version=version, allowed_airlines=airlines or None, max_cabin=x.max_cabin,
        hotel_cap_metro=money(x.hotel_cap_metro_inr), hotel_cap_other=money(x.hotel_cap_other_inr),
        min_advance_days=x.min_advance_days if x.min_advance_days is not None and 0 <= x.min_advance_days <= 90 else None,
        citations={k: _sec(v) for k, v in cites.items() if _sec(v) in secs}, titles=secs)


async def get_rules(pool: AsyncConnectionPool, doc: str | None = None) -> PolicyRules:
    """Rules for the current policy version, extracted once and cached in Postgres."""
    doc = doc if doc is not None else POLICY_PATH.read_text()
    version = version_of(doc)
    async with pool.connection() as conn:
        row = await (await conn.execute("SELECT rules FROM policy_rules WHERE version=%s", (version,))).fetchone()
    if row:
        return PolicyRules.model_validate(row["rules"])
    rules = await extract_and_validate(doc, version)
    async with pool.connection() as conn:
        await conn.execute("INSERT INTO policy_rules (version, rules) VALUES (%s, %s) ON CONFLICT DO NOTHING",
                           (version, Jsonb(rules.model_dump(mode="json"))))
    return rules


async def _index(pool: AsyncConnectionPool, doc: str) -> str:
    version = version_of(doc)
    async with pool.connection() as conn:
        have = await (await conn.execute("SELECT 1 FROM policy_chunks WHERE policy_id=%s AND version=%s LIMIT 1",
                                         (POLICY_ID, version))).fetchone()
    if not have:
        chunks = chunk(doc)
        vectors = await embed(pool, [c.content for c in chunks])
        async with pool.connection() as conn, conn.transaction():
            await conn.execute("DELETE FROM policy_chunks WHERE policy_id=%s", (POLICY_ID,))
            for c, v in zip(chunks, vectors, strict=True):
                await conn.execute(
                    """INSERT INTO policy_chunks (policy_id, version, section_id, section_path, content, embedding)
                       VALUES (%s, %s, %s, %s, %s, %s::vector)""",
                    (POLICY_ID, version, c.section_id, c.section_path, c.content, vector_literal(v)))
    return version


def _quote_answer(ans: PolicyAnswer, chunks: list[Chunk]) -> PolicyAnswer:
    """Template fallback: quote the cited section instead of the LLM's wording."""
    by_id = {c.section_id: c for c in chunks}
    cited = next((by_id[s] for s in map(_sec, ans.section_ids) if s in by_id), chunks[0] if chunks else None)
    if cited is None:
        return PolicyAnswer(covered=False, answer="", section_ids=[])
    body = cited.content.split("\n", 1)[-1]
    return PolicyAnswer(covered=True, answer=f"The policy says: \"{body[:400]}\"", section_ids=[cited.section_id])


def fuse(rankings: list[list[Chunk]], k: int = 60) -> list[Chunk]:
    """Reciprocal rank fusion: a chunk ranked high by either the vector or the keyword search comes first."""
    score: dict[str, float] = {}
    by_key: dict[str, Chunk] = {}
    for ranking in rankings:
        for rank, c in enumerate(ranking):
            key = f"{c.section_id}|{c.content[:80]}"
            by_key[key] = c
            score[key] = score.get(key, 0.0) + 1 / (k + rank + 1)
    return [by_key[key] for key in sorted(score, key=score.get, reverse=True)]


async def answer_question(pool: AsyncConnectionPool, question: str, doc: str | None = None) -> tuple[str, list[str]]:
    doc = doc if doc is not None else POLICY_PATH.read_text()
    version = await _index(pool, doc)
    [q] = await embed(pool, [question])
    async with pool.connection() as conn:
        rows = await (await conn.execute(
            """SELECT section_id, section_path, content FROM policy_chunks WHERE policy_id=%s AND version=%s
               ORDER BY embedding <=> %s::vector LIMIT %s""", (POLICY_ID, version, vector_literal(q), CANDIDATES))).fetchall()
        # Keyword half of hybrid retrieval: any word of the question (OR), so "business class" finds §2.2 even when
        # the embedding ranks it low.
        words = await (await conn.execute(
            """SELECT section_id, section_path, content FROM policy_chunks,
                      replace(plainto_tsquery('english', %s)::text, '&', '|') AS q
               WHERE policy_id=%s AND version=%s AND q <> '' AND to_tsvector('english', content) @@ q::tsquery
               ORDER BY ts_rank_cd(to_tsvector('english', content), q::tsquery) DESC LIMIT %s""",
            (question, POLICY_ID, version, CANDIDATES))).fetchall()
    chunks = fuse([[Chunk.model_validate(r) for r in rows], [Chunk.model_validate(r) for r in words]])[:TOP_K]
    ans = await _answer(question, chunks)
    sources = [c.content for c in chunks]
    if ans.covered and not guards.numbers_supported(ans.answer, sources):  # a number the sections don't contain
        await metrics.inc("llm_answer_rejected_total", reason="unsupported_number")
        ans = await _answer(f"{question}\n(Use only numbers that appear in the sections, exactly as written.)", chunks)
        if ans.covered and not guards.numbers_supported(ans.answer, sources):
            ans = _quote_answer(ans, chunks)
    retrieved = {c.section_id: c.section_path.rsplit(" › ", 1)[-1] for c in chunks}
    cites = [s for s in dict.fromkeys(map(_sec, ans.section_ids)) if s in retrieved]  # never cite what wasn't retrieved
    if not ans.covered or not cites:
        return ("The travel policy doesn't cover that. Please check with your manager.", [])
    sources = ", ".join(f"{TITLE} §{s} {retrieved[s]}" for s in cites)
    return f"{ans.answer.strip()}\n\nSource: {sources}", cites
