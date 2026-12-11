"""P3.5-P3.7: agents behind A2A - cards, discovery by skill, data integrity, scoped token auth, retries."""

import json
import time

import httpx
import jwt
import pytest

from tests.test_flight_agent import FIXTURE, ITEM
from tripmate.agents.booking_agent import sandbox
from tripmate.agents.flight_agent import serpapi
from tripmate.orchestrator import agents as registry
from tripmate.shared import agent_auth
from tripmate.shared.a2a_client import AgentCallError, AgentDirectory
from tripmate.shared.a2a_server import SKILL_HEADER, Skill, make_agent_app
from tripmate.shared.config import get_settings
from tripmate.shared.serpapi_client import SearchError

OFFERS = serpapi.parse_flights(FIXTURE, ITEM)


@pytest.fixture
def fake_search(monkeypatch):
    async def search(item):
        return serpapi.parse_flights(FIXTURE, item)
    monkeypatch.setattr(serpapi, "search_flights", search)


def asgi(app, base="http://agent.internal"):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=base)


def rpc_body(skill: str, payload: dict) -> dict:
    return {"jsonrpc": "2.0", "id": 1, "method": "SendMessage", "params": {"message": {
        "messageId": "m1", "role": "ROLE_USER", "parts": [{"data": {"skill": skill, "input_json": json.dumps(payload)}}]}}}


# --- P3.5 cards and skills ---

async def test_every_agent_publishes_a_card_with_skills():
    d = await registry.directory(None).load()
    by_agent = {}
    for skill, (card, scope) in d.skills.items():
        by_agent.setdefault(card.name, set()).add(skill)
        assert scope, f"{skill} declares no scope"
    assert set(by_agent) == set(registry.AGENTS)  # 7 agents + the orchestrator = 8
    assert {"search_flights", "search_hotels", "book_item", "get_rules", "recall_hints", "check_budgets",
            "list_notifications"} <= set(d.skills)


async def test_card_is_public_json_at_well_known_path():
    app = registry.AGENTS["flight-agent"][0](None, "http://flight-agent.internal")
    async with asgi(app) as http:
        card = (await http.get("/.well-known/agent-card.json")).json()
    assert card["name"] == "flight-agent" and {s["id"] for s in card["skills"]} == {"search_flights", "price_calendar",
                                                                                     "reprice_flight"}
    assert card["securitySchemes"]["bearer"]["httpAuthSecurityScheme"]["scheme"] == "bearer"


async def test_search_over_a2a_equals_module_call_and_keeps_integer_paise(fake_search):
    d = registry.directory(None)
    out = await d.call("search_flights", {"item": ITEM.model_dump(mode="json")})
    assert out["offers"] == [o.model_dump(mode="json") for o in OFFERS]
    assert all(isinstance(o["price"]["amount_minor"], int) for o in out["offers"])  # not 658400.0


async def test_errors_keep_their_type_across_a2a(monkeypatch):
    async def down(item):
        raise SearchError("provider down")
    monkeypatch.setattr(serpapi, "search_flights", down)
    with pytest.raises(SearchError, match="provider down"):
        await registry.directory(None).call("search_flights", {"item": ITEM.model_dump(mode="json")})


async def test_bad_payload_fails_cleanly(fake_search):
    with pytest.raises(AgentCallError) as e:
        await registry.directory(None).call("search_flights", {"item": {"item_id": "leg1", "depart_date": "nope"}})
    assert e.value.kind == "ValidationError"


async def test_unknown_skill_is_a_clear_error():
    with pytest.raises(AgentCallError) as e:
        await registry.directory(None).call("teleport", {})
    assert e.value.kind == "UnknownSkill"


# --- P3.6 discovery by skill, not name ---

async def test_routing_follows_the_card_not_the_agent_name():
    calls = []

    async def search_hotels(inp, ctx):
        calls.append(inp)
        return {"offers": []}
    v2 = make_agent_app("hotels-by-another-team", "v2", "http://v2.internal",
                        [Skill("search_hotels", "hotels", "hotels.search", search_hotels)])
    d = AgentDirectory(["http://v2.internal"], lambda url: httpx.ASGITransport(app=v2))
    assert await d.call("search_hotels", {"item": {}}) == {"offers": []}
    assert d.agent_for("search_hotels") == "hotels-by-another-team" and calls == [{"item": {}}]


async def test_reads_retry_once_but_bookings_never(monkeypatch):
    hits = {"n": 0}
    real = registry.directory(None)

    class Flaky(httpx.AsyncBaseTransport):
        def __init__(self, inner):
            self.inner = inner

        async def handle_async_request(self, request):
            if request.url.path == "/a2a":
                hits["n"] += 1
                if hits["n"] == 1:
                    raise httpx.ConnectError("connection reset")
            return await self.inner.handle_async_request(request)
    d = AgentDirectory(real.base_urls, lambda url: Flaky(real.transport_for(url)), registry.ERRORS, registry.RETRY)
    await d.load()

    async def fake_search(item):
        return []
    monkeypatch.setattr(serpapi, "search_flights", fake_search)
    assert (await d.call("search_flights", {"item": ITEM.model_dump(mode="json")}))["offers"] == []
    assert hits["n"] == 2  # retried once
    hits["n"] = 0
    with pytest.raises(httpx.ConnectError):
        await d.call("book_item", {"offer": OFFERS[0].model_dump(mode="json"), "key": "k", "payment_keys": []},
                     user_id="u1")
    assert hits["n"] == 1  # never blind-retried (RULES.md #9)


# --- P3.7 scoped, short-lived tokens ---

def booking_app():
    return registry.AGENTS["booking-agent"][0](None, "http://booking-agent.internal")


@pytest.mark.parametrize("token, status", [
    (None, 401),
    ("not-a-jwt", 401),
    (lambda: agent_auth.issue_token("booking-agent", ["bookings.read"], "u1", ttl=-10), 401),  # expired
    (lambda: agent_auth.issue_token("flight-agent", ["bookings.read"], "u1"), 401),  # other agent's audience
    (lambda: agent_auth.issue_token("booking-agent", ["bookings.create"], "u1"), 403),  # wrong scope
    (lambda: jwt.encode({"iss": "someone-else", "aud": "booking-agent", "scope": "bookings.read",
                         "iat": int(time.time()), "exp": int(time.time()) + 60}, get_settings().agent_jwt_secret), 401),
    (lambda: jwt.encode({"iss": "tripmate-orchestrator", "aud": "booking-agent", "scope": "bookings.read",
                         "iat": int(time.time()), "exp": int(time.time()) + 60}, "a-different-secret-of-32-chars-ok!!"),
     401),
])
async def test_booking_agent_rejects_bad_tokens(token, status, monkeypatch):
    called = []

    async def list_bookings(pool, user_id):
        called.append(user_id)
        return []
    monkeypatch.setattr(sandbox, "list_bookings", list_bookings)
    headers = {SKILL_HEADER: "list_bookings", "A2A-Version": "1.0"}
    tok = token() if callable(token) else token
    if tok:
        headers["authorization"] = f"Bearer {tok}"
    async with asgi(booking_app()) as http:
        r = await http.post("/a2a", json=rpc_body("list_bookings", {}), headers=headers)
    assert r.status_code == status and called == []  # rejected before any work


async def test_valid_token_works_and_user_comes_from_sub_not_payload(monkeypatch):
    seen = []

    async def list_bookings(pool, user_id):
        seen.append(user_id)
        return []
    monkeypatch.setattr(sandbox, "list_bookings", list_bookings)
    tok = agent_auth.issue_token("booking-agent", ["bookings.read"], sub="alice")
    async with asgi(booking_app()) as http:
        r = await http.post("/a2a", json=rpc_body("list_bookings", {"user_id": "bob"}),
                            headers={"authorization": f"Bearer {tok}", SKILL_HEADER: "list_bookings", "A2A-Version": "1.0"})
    assert r.status_code == 200 and seen == ["alice"]


async def test_skill_header_must_match_payload(monkeypatch):
    tok = agent_auth.issue_token("booking-agent", ["bookings.read"], sub="alice")
    async with asgi(booking_app()) as http:  # token is for a read; payload tries a create
        r = await http.post("/a2a", json=rpc_body("book_item", {}),
                            headers={"authorization": f"Bearer {tok}", SKILL_HEADER: "list_bookings", "A2A-Version": "1.0"})
    assert "UnknownSkill" in r.text  # executor refuses: header and payload disagree


async def test_booking_skills_need_a_user():
    with pytest.raises(PermissionError):
        await registry.directory(None).call("list_bookings", {})


def test_short_secret_refused(monkeypatch):
    monkeypatch.setattr(get_settings(), "agent_jwt_secret", "short")
    with pytest.raises(Exception, match="AGENT_JWT_SECRET"):
        agent_auth.issue_token("x", ["y"])



# --- P5.2 the MCP server's own issuer: reads and memory only ---

def mcp_token(scope: str, sub: str = "alice", secret: str | None = None) -> str:
    now = int(time.time())
    return jwt.encode({"iss": agent_auth.MCP_ISSUER, "aud": "booking-agent", "scope": scope, "sub": sub, "iat": now,
                       "exp": now + 60}, secret or get_settings().mcp_agent_jwt_secret)


async def _list_bookings_with(token: str, monkeypatch) -> tuple[int, list]:
    seen = []

    async def list_bookings(pool, user_id):
        seen.append(user_id)
        return []
    monkeypatch.setattr(sandbox, "list_bookings", list_bookings)
    async with asgi(booking_app()) as http:
        r = await http.post("/a2a", json=rpc_body("list_bookings", {}),
                            headers={"authorization": f"Bearer {token}", SKILL_HEADER: "list_bookings", "A2A-Version": "1.0"})
    return r.status_code, seen


async def test_mcp_token_works_for_allowed_scopes(monkeypatch):
    tok = agent_auth.issue_token("booking-agent", ["bookings.read"], sub="alice", issuer=agent_auth.MCP_ISSUER)
    assert await _list_bookings_with(tok, monkeypatch) == (200, ["alice"])


async def test_mcp_token_is_refused_for_booking_and_payment_scopes(monkeypatch):
    called = []

    async def confirm(*a, **k):
        called.append(a)
    monkeypatch.setattr(sandbox, "confirm", confirm)
    for skill, scope in [("book_item", "bookings.create"), ("cancel_booking", "bookings.cancel"),
                         ("create_order", "payments.create"), ("refund", "payments.refund")]:
        async with asgi(booking_app()) as http:  # a validly signed MCP token that claims the scope anyway
            r = await http.post("/a2a", json=rpc_body(skill, {}), headers={
                "authorization": f"Bearer {mcp_token(scope)}", SKILL_HEADER: skill, "A2A-Version": "1.0"})
        assert r.status_code == 403, skill
    assert called == []
    with pytest.raises(agent_auth.AuthError):  # and the MCP side can't even mint one
        agent_auth.issue_token("booking-agent", ["payments.create"], sub="alice", issuer=agent_auth.MCP_ISSUER)


async def test_mcp_token_signed_with_the_orchestrator_secret_is_refused(monkeypatch):
    tok = mcp_token("bookings.read", secret=get_settings().agent_jwt_secret)
    assert (await _list_bookings_with(tok, monkeypatch))[0] == 401


async def test_mcp_tokens_refused_when_the_mcp_secret_is_not_configured(monkeypatch):
    tok = mcp_token("bookings.read")
    monkeypatch.setattr(get_settings(), "mcp_agent_jwt_secret", "")
    assert (await _list_bookings_with(tok, monkeypatch))[0] == 401


def test_mcp_secret_must_differ_from_the_orchestrator_secret(monkeypatch):
    monkeypatch.setattr(get_settings(), "mcp_agent_jwt_secret", get_settings().agent_jwt_secret)
    with pytest.raises(Exception, match="must differ"):
        agent_auth.issue_token("x", ["bookings.read"], issuer=agent_auth.MCP_ISSUER)


# --- agents keep a bounded number of finished tasks (memory leak fix, 2026-12-11) ---

async def test_agent_drops_finished_tasks_beyond_its_limit(monkeypatch):
    from tripmate.shared import a2a_server
    stores = []
    real = a2a_server.BoundedTaskStore
    monkeypatch.setattr(a2a_server, "KEEP_FINISHED", 5)
    monkeypatch.setattr(a2a_server, "BoundedTaskStore", lambda: stores.append(real()) or stores[-1])

    async def echo(inp, ctx):
        return {"ok": True}
    app = make_agent_app("flight-agent", "d", "http://flight-agent.internal", [Skill("search_flights", "d", "flights.search", echo)])
    d = AgentDirectory(["http://flight-agent.internal"], transport_for=lambda u: httpx.ASGITransport(app=app))
    for _ in range(20):
        assert await d.call("search_flights", {}, user_id="u") == {"ok": True}
    held = sum(len(t) for t in stores[0]._impl.tasks.values())
    assert held == 5  # 20 calls, only the newest 5 finished tasks kept (was: all 20, forever)


async def test_waiting_tasks_are_never_dropped():
    from a2a.server.context import ServerCallContext
    from a2a.types import Task, TaskState, TaskStatus

    from tripmate.shared.a2a_server import BoundedTaskStore
    store = BoundedTaskStore(keep=2)
    ctx = ServerCallContext()
    await store.save(Task(id="waiting", context_id="c", status=TaskStatus(state=TaskState.TASK_STATE_INPUT_REQUIRED)), ctx)
    for i in range(5):
        await store.save(Task(id=f"done{i}", context_id="c", status=TaskStatus(state=TaskState.TASK_STATE_COMPLETED)), ctx)
    assert await store.get("waiting", ctx) is not None
    assert await store.get("done0", ctx) is None and await store.get("done4", ctx) is not None


async def test_calls_reuse_one_client_per_agent():
    async def echo(inp, ctx):
        return {"ok": True}
    app = make_agent_app("flight-agent", "d", "http://flight-agent.internal", [Skill("search_flights", "d", "flights.search", echo)])
    made = []

    def transport_for(url):
        made.append(url)
        return httpx.ASGITransport(app=app)
    d = AgentDirectory(["http://flight-agent.internal"], transport_for=transport_for)
    for user in ("a", "b", "c", "d", "e"):
        assert await d.call("search_flights", {}, user_id=user) == {"ok": True}
    assert [u for u in made if u.endswith("/a2a")] == ["http://flight-agent.internal/a2a"]  # once, not per call
