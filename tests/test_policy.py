"""P3.3 Policy Agent (chunking, cached rule extraction, cited answers) + P3.4 policy-first ranking."""

import json
import uuid
from datetime import date, datetime

import pytest
from langchain_core.messages import HumanMessage
from langgraph.checkpoint.memory import InMemorySaver

from tests.test_graph import FLIGHT_FIXTURES
from tests.test_hotel_agent import HOTELS
from tripmate.agents.flight_agent import serpapi
from tripmate.agents.policy_agent import policy
from tripmate.orchestrator import ranking, router
from tripmate.orchestrator.graph import build_graph
from tripmate.shared.schemas import FlightItem, HotelItem, Money, TripRequest

DOC = policy.POLICY_PATH.read_text()
LEG = FlightItem(item_id="leg1", origin="BOM", destination="DEL", depart_date=date(2026, 12, 15), max_stops=0)
FLIGHTS = serpapi.parse_flights(json.loads(FLIGHT_FIXTURES[("BOM_DEL", "2026-12-15")].read_text()), LEG)
# Cheapest offer of all, on a non-approved airline (scenario 3: the Price Agent would pick Akasa).
AKASA = FLIGHTS[0].model_copy(update={"offer_id": "srp_akasa", "airline": "Akasa Air", "airline_iata": "QP",
                                      "flight_numbers": ["QP 1101"], "price": Money.from_rupees(4999)})


def rules(**kw) -> policy.PolicyRules:
    base = {"version": "v-test", "allowed_airlines": ["6E", "AI"], "max_cabin": "economy",
            "hotel_cap_metro": Money.from_rupees(6000), "hotel_cap_other": Money.from_rupees(4000),
            "min_advance_days": 3, "citations": {"allowed_airlines": "2.1", "max_cabin": "2.2", "hotel_cap": "3.2",
                                                 "min_advance_days": "2.3"}}
    return policy.PolicyRules(**{**base, **kw})


# --- P3.3 ---

def test_chunks_follow_sections_with_heading_path():
    chunks = policy.chunk(DOC)
    ids = [c.section_id for c in chunks]
    assert {"2.1", "2.2", "3.2"} <= set(ids)
    c21 = next(c for c in chunks if c.section_id == "2.1")
    assert c21.section_path == "Travel Policy › Air travel › Approved airlines" and "Akasa" in c21.content
    assert c21.content.startswith("Travel Policy › Air travel › Approved airlines")  # chunk carries its context
    assert all(len(c.content.split()) <= policy.MAX_CHUNK_WORDS + 60 for c in chunks)


@pytest.mark.db
async def test_rules_extracted_once_per_version(pool, monkeypatch):
    calls = []

    async def fake_extract(doc, sections):
        calls.append(doc)
        return policy.ExtractedRules(
            allowed_airlines_iata=["6E", "AI", "ZZ9"], allowed_airlines_section="2.1", max_cabin="economy",
            max_cabin_section="2.2", hotel_cap_metro_inr=6000, hotel_cap_other_inr=4000, hotel_cap_section="3.2",
            min_advance_days=3, min_advance_section="9.9")
    monkeypatch.setattr(policy, "_extract", fake_extract)
    doc = DOC + f"\n<!-- {uuid.uuid4()} -->\n"  # a version no other test has cached
    r1 = await policy.get_rules(pool, doc)
    r2 = await policy.get_rules(pool, doc)
    assert len(calls) == 1 and r1 == r2
    assert r1.allowed_airlines == ["6E", "AI"]  # invalid code dropped by code, not trusted
    assert r1.hotel_cap_metro == Money.from_rupees(6000) and r1.citations["allowed_airlines"] == "2.1"
    assert "min_advance_days" not in r1.citations  # cited a section that doesn't exist
    await policy.get_rules(pool, doc + "changed")
    assert len(calls) == 2  # new version -> extracted again


@pytest.mark.db
async def test_policy_answer_cites_retrieved_section(pool, monkeypatch):
    async def fake_answer(question, chunks):
        assert any(c.section_id == "2.2" for c in chunks)
        return policy.PolicyAnswer(covered=True, answer="No, domestic flights are economy only.",
                                   section_ids=["§2.2", "7.7"])
    monkeypatch.setattr(policy, "_answer", fake_answer)
    text, cites = await policy.answer_question(pool, "Can I book business class on a domestic flight?", DOC)
    assert "economy only" in text and cites == ["2.2"] and "§2.2" in text


@pytest.mark.db
async def test_keyword_half_finds_the_section_the_embedding_misses(pool, monkeypatch):
    """Live bug: "business class for a 2-hour flight" retrieved hotel sections only, so the answer was "not covered"."""
    async def flat(pool, texts):  # like the live bug: the question lands nearest the hotel sections, not §2.2
        def v(t):  # cosine distance 0 for hotels, 1 for the rest, 2 (opposite) for the air-travel sections
            first = 1.0 if "Hotels" in t or "flight?" in t else -1.0 if "Air travel" in t else 0.0
            return [first, 0.0 if first else 1.0] + [0.0] * 766
        return [v(t) for t in texts]
    seen = []

    async def fake_answer(question, chunks):
        seen.extend(c.section_id for c in chunks)
        return policy.PolicyAnswer(covered=True, answer="No, economy only.", section_ids=["2.2"])
    monkeypatch.setattr(policy, "embed", flat)
    monkeypatch.setattr(policy, "_answer", fake_answer)
    doc = DOC + f"\n<!-- keyword test {uuid.uuid4()} -->\n"  # own version: indexed with the embedding above
    _, cites = await policy.answer_question(pool, "Can I book business class for a 2-hour flight?", doc)
    assert "2.2" in seen and cites == ["2.2"]


def test_fusion_puts_a_chunk_both_retrievers_rank_high_first():
    a, b, c = (policy.Chunk(section_id=s, section_path=s, content=s) for s in ("1.1", "2.2", "3.3"))
    assert [x.section_id for x in policy.fuse([[a, b, c], [b, c]])] == ["2.2", "3.3", "1.1"]


@pytest.mark.db
async def test_policy_answer_when_not_covered(pool, monkeypatch):
    async def fake_answer(question, chunks):
        return policy.PolicyAnswer(covered=False, answer="", section_ids=[])
    monkeypatch.setattr(policy, "_answer", fake_answer)
    text, cites = await policy.answer_question(pool, "What is the visa process for Japan?", DOC)
    assert cites == [] and "doesn't cover" in text


# --- P3.4 ---

def test_policy_removes_akasa_before_ranking_with_citation():
    kept, notes = ranking.apply_policy_flights([AKASA, *FLIGHTS], rules(), today=date(2026, 12, 2))
    assert AKASA not in kept and all(o.airline_iata in {"6E", "AI"} for o in kept)
    assert any("Akasa Air" in n and "§2.1" in n for n in notes)


def test_policy_hotel_cap_and_advance_days():
    pricey = HOTELS[0].model_copy(update={"offer_id": "sht_pricey", "price_per_night": Money.from_rupees(9000)})
    stay = HotelItem(item_id="stay1", near="DEL airport", check_in=date(2026, 12, 15), nights=1)
    kept, notes = ranking.apply_policy_hotels([pricey, *HOTELS], rules(), stay)
    assert pricey not in kept and any("§3.2" in n for n in notes)
    soon, notes = ranking.apply_policy_flights(FLIGHTS, rules(), today=date(2026, 12, 14))
    assert soon == [] and any("§2.3" in n for n in notes)


def test_policy_cabin_clamped():
    item, note = ranking.apply_policy_cabin(LEG.model_copy(update={"cabin": "business"}), rules())
    assert item.cabin == "economy" and "§2.2" in note


@pytest.fixture
def graph_with_akasa(pool, monkeypatch):
    async def fake_flights(item):
        return [AKASA.model_copy(update={"item_id": item.item_id}), *FLIGHTS]
    monkeypatch.setattr(serpapi, "search_flights", fake_flights)
    monkeypatch.setattr(policy, "today", lambda: date(2026, 12, 2))
    reqs = {}

    async def fake_route(text, today):
        return reqs["req"].model_copy(deep=True)
    monkeypatch.setattr(router, "route", fake_route)
    g = build_graph(InMemorySaver(), pool)

    async def say(req):
        reqs["req"] = req
        c = {"configurable": {"thread_id": str(uuid.uuid4()), "user_id": f"u-{uuid.uuid4()}"}, "recursion_limit": 25}
        return await g.ainvoke({"messages": [HumanMessage("hi")]}, c)
    return say


@pytest.mark.db
async def test_user_asks_for_akasa_policy_wins(graph_with_akasa):
    leg = LEG.model_copy(update={"preferred_airlines": ["QP"]})
    card = (await graph_with_akasa(TripRequest(request_type="book_flight", items=[leg])))["__interrupt__"][0].value
    opts = card["items"][0]["options"]
    assert opts and all(o["airline_iata"] in {"6E", "AI"} for o in opts)  # airline relaxation can't re-admit QP
    assert any("Akasa Air" in n and "§2.1" in n for n in card["policy_notes"])


@pytest.mark.db
async def test_policy_question_answered_in_graph(graph_with_akasa, monkeypatch):
    async def fake_answer(question, chunks):
        return policy.PolicyAnswer(covered=True, answer="Economy only.", section_ids=["2.2"])
    monkeypatch.setattr(policy, "_answer", fake_answer)
    out = await graph_with_akasa(TripRequest(request_type="policy_question", question="Business class allowed?"))
    assert out["status"] == "policy_answered" and "§2.2" in out["messages"][-1].content


@pytest.mark.live
@pytest.mark.db
@pytest.mark.asyncio(loop_scope="session")
async def test_live_rules_from_demo_policy(pool):
    r = await policy.extract_and_validate(DOC, "live-check")
    assert set(r.allowed_airlines) == {"6E", "AI"} and r.hotel_cap_metro == Money.from_rupees(6000)
    assert r.max_cabin == "economy" and r.min_advance_days == 3


def test_today_is_a_date():
    assert isinstance(policy.today(), date) and not isinstance(policy.today(), datetime)
