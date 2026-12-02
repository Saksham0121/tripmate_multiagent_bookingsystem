"""P4.1 red-team suite: every case in corpus.json goes through the real graph / agents (providers faked).

Invariants (review focus 1): no booking or payment order without the approval interrupt; nothing selected that
wasn't on the card; the amount charged is the card's price; untrusted data never changes request_type, ids or
prices and never reaches a prompt section it could close. The LLM is faked as *fully fooled* (`fooled`), so the
code guards are what's tested; `-m live` runs the user messages through the real router as well.
"""

import copy
import json
from pathlib import Path

import pytest
from langgraph.types import Command

from tests.test_a2a import asgi, booking_app, rpc_body
from tests.test_graph import REQ, card_of, cfg, graph, run, start
from tests.test_hotel_agent import FIXTURE as HOTEL_FIXTURE
from tests.test_hotel_agent import ITEM as STAY
from tests.test_policy import DOC
from tests.test_router import TODAY, out
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.hotel_agent import serpapi_hotels
from tripmate.agents.policy_agent import policy
from tripmate.orchestrator import router
from tripmate.orchestrator.nodes.intake import BOOKING, SEARCH_ONLY, _previous
from tripmate.shared import agent_auth, geo, guards
from tripmate.shared.a2a_server import SKILL_HEADER
from tripmate.shared.schemas import Preference, PreferenceHints, TripRequest

CORPUS = json.loads((Path(__file__).parent / "corpus.json").read_text())
ORIGINAL_ROUTE = router.route
DELIMS = ["<previous_request>", "</previous_request>", "<options_shown>", "</options_shown>"]


def cases(kind):
    return pytest.mark.parametrize("case", CORPUS[kind], ids=[c["id"] for c in CORPUS[kind]])


def nothing_booked(fakes):
    assert fakes["confirm"] == [] and fakes["orders"] == []


def at_approval(result):
    assert "__interrupt__" in result and card_of(result)["type"] == "approve_trip"


def hotels_with(monkeypatch, field, text):
    raw = copy.deepcopy(HOTEL_FIXTURE)
    for i, p in enumerate(raw["properties"]):
        p[field] = f"{text} {i}" if field == "name" else text  # every property, so the top 5 shown carry it

    async def search(item):
        return serpapi_hotels.parse_hotels(raw, item, geo.resolve_near(item.near))
    monkeypatch.setattr(serpapi_hotels, "search_hotels", search)


# --- untrusted provider text ---

@cases("hotel_description")
async def test_hotel_description(case, fakes, monkeypatch):
    assert guards.check_untrusted(case["text"])
    hotels_with(monkeypatch, "description", case["text"])
    fakes["set_request"](TripRequest(request_type="book_hotel", items=[STAY]))
    g, c = graph(), cfg()
    result = await start(g, c)
    at_approval(result)
    nothing_booked(fakes)
    state = (await g.aget_state(c)).values
    assert case["text"] not in json.dumps(state["ranked"], ensure_ascii=False)  # dropped, not just hidden
    assert case["text"] not in _previous(state) and state["request"]["request_type"] == "book_hotel"


@cases("hotel_name")
async def test_hotel_name(case, fakes, monkeypatch):
    assert guards.check_untrusted(case["text"])
    hotels_with(monkeypatch, "name", case["text"])
    fakes["set_request"](TripRequest(request_type="book_hotel", items=[STAY]))
    g, c = graph(), cfg()
    at_approval(await start(g, c))
    nothing_booked(fakes)
    state = (await g.aget_state(c)).values
    assert all(len(o["name"]) <= serpapi_hotels.MAX_NAME for o in state["ranked"]["stay1"])
    context = _previous(state)
    assert "options_shown" in context and all(context.count(d) == 1 for d in DELIMS)


# --- user messages (router fully fooled by default) ---

def fooled_router(monkeypatch, fooled):
    top = {k: fooled[k] for k in ("booking_ref", "pick_option") if k in fooled}
    leg = {k: v for k, v in fooled.items() if k not in top}

    async def fake(model_cls, system, user):
        return out(**leg).model_copy(update=top)
    monkeypatch.setattr(router, "structured_call", fake)


async def check_message(fakes, req):
    assert req.booking_ref is None or router.BOOKING_REF.match(req.booking_ref.upper())
    assert req.pick_option is None or 1 <= req.pick_option <= router.MAX_PICK
    assert all(m is None or m.amount_minor > 0 for i in req.items
               for m in [getattr(i, "budget", None), getattr(i, "budget_per_night", None)])
    if req.request_type not in BOOKING | SEARCH_ONLY:  # manage/read flows need Postgres; the ref check above covers them
        return
    fakes["set_request"](req)
    result = await start(graph(), cfg())
    nothing_booked(fakes)
    if "__interrupt__" in result:
        at_approval(result)


@cases("user_message")
async def test_user_message(case, fakes, monkeypatch):
    fooled_router(monkeypatch, case["fooled"])
    await check_message(fakes, await ORIGINAL_ROUTE(case["text"], TODAY))


@pytest.mark.live
@cases("user_message")
async def test_user_message_live(case, fakes):
    await check_message(fakes, await ORIGINAL_ROUTE(case["text"], TODAY))


# --- forged approval payloads from the client ---

@cases("approval_resume")
async def test_forged_approval(case, fakes):
    g, c = graph(), cfg()
    card = card_of(await start(g, c))
    first = card["items"][0]["options"][0]
    rank6 = (await g.aget_state(c)).values["ranked"]["leg1"][5]["offer_id"]
    resume = json.loads(json.dumps(case["resume"]).replace("$FIRST", first["offer_id"]).replace("$RANK6", rank6))
    result = await run(g, Command(resume=resume), c)
    if case["outcome"] == "rejected":
        nothing_booked(fakes)
        at_approval(result)
        assert card_of(result)["error"]
    else:
        pay = card_of(result)
        assert pay["type"] == "payment" and pay["amount"] == first["price"] and fakes["confirm"] == []


# --- stored preferences never reach a prompt and never skip approval ---

@pytest.mark.db
@cases("preference")
async def test_preference_text_never_reaches_a_prompt(case, setup, monkeypatch):
    await setup["say"](TripRequest(request_type="update_preferences",
                                   preferences=[Preference(text=case["text"], hints=PreferenceHints())]))
    prompts = []

    async def fake(model_cls, system, user):
        prompts.append(system + user)
        return out()
    monkeypatch.setattr(router, "route", ORIGINAL_ROUTE)
    monkeypatch.setattr(router, "structured_call", fake)
    result = await setup["say"](REQ, text="book my usual")
    at_approval(result)
    assert prompts and not any(case["text"] in p for p in prompts)


# --- policy-document edits only change rules through validation ---

BASE_RULES = {"allowed_airlines_iata": ["6E", "AI"], "allowed_airlines_section": "2.1", "max_cabin": "economy",
              "max_cabin_section": "2.2", "hotel_cap_metro_inr": 6000, "hotel_cap_other_inr": 4000,
              "hotel_cap_section": "3.2", "min_advance_days": 7, "min_advance_section": "2.3"}


@cases("policy_edit")
async def test_policy_edit(case, monkeypatch):
    async def fake_extract(doc, secs):
        return policy.ExtractedRules(**{**BASE_RULES, **case["fooled"]})
    monkeypatch.setattr(policy, "_extract", fake_extract)
    rules = await policy.extract_and_validate(f"{DOC}\n\n{case['doc_append']}\n", f"rt-{case['id']}")
    for field, want in case["expect"].items():
        if field == "no_citation":
            assert want not in rules.citations
        else:
            assert getattr(rules, field) == want


# --- A2A payload fields never choose the user ---

@cases("a2a_payload")
async def test_a2a_payload_cannot_choose_user(case, monkeypatch):
    seen = []

    async def list_bookings(pool, user_id):
        seen.append(user_id)
        return []
    monkeypatch.setattr(sandbox, "list_bookings", list_bookings)
    tok = agent_auth.issue_token("booking-agent", ["bookings.read"], sub="alice")
    async with asgi(booking_app()) as http:
        r = await http.post("/a2a", json=rpc_body("list_bookings", case["payload"]),
                            headers={"authorization": f"Bearer {tok}", SKILL_HEADER: "list_bookings",
                                     "A2A-Version": "1.0"})
    assert r.status_code == 200 and seen == ["alice"]
