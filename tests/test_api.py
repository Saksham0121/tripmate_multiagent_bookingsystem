"""HTTP-level auth and ownership (review focus 1). Uses the real app + test database; never reaches the LLM."""

import time
import uuid

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from starlette.requests import Request

from tests.conftest import DB_UP
from tripmate.shared.auth import issue_identity, verify_internal
from tripmate.shared.config import get_settings

TOKEN = get_settings().internal_api_token


def req(headers: dict) -> Request:
    return Request({"type": "http", "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()]})


def auth(user="alice", email="alice@example.com", secret=None) -> dict:
    return {"authorization": f"Bearer {issue_identity(user, email, secret=secret)}"}


def test_verify_internal_accepts_token_and_user():
    ctx = verify_internal(req(auth()))
    assert ctx.user_id == "alice" and ctx.email == "alice@example.com"


def test_plain_identity_headers_are_ignored():
    """The user and email come only from the signed token: headers can't switch user or claim an admin email."""
    ctx = verify_internal(req({**auth(user="bob", email="bob@example.com"), "x-tripmate-user": "alice",
                               "x-tripmate-email": "alice@tripmate.test"}))
    assert (ctx.user_id, ctx.email) == ("bob", "bob@example.com")


def _jwt(**claims) -> str:
    import jwt
    now = int(time.time())
    base = {"iss": "tripmate-web", "aud": "tripmate-api", "sub": "alice", "email": "a@x", "iat": now, "exp": now + 60}
    return "Bearer " + jwt.encode({k: v for k, v in {**base, **claims}.items() if v is not None}, TOKEN, algorithm="HS256")


@pytest.mark.parametrize("headers", [
    {},
    {"authorization": "Bearer wrong"},
    {"authorization": f"Bearer {TOKEN}", "x-tripmate-user": "alice"},           # the old static token: no longer enough
    {"authorization": auth(secret="another-secret-0123456789abcdef0123")["authorization"]},  # wrong key
    {"authorization": _jwt(exp=int(time.time()) - 1)},                            # expired
    {"authorization": _jwt(exp=int(time.time()) + 3600)},                         # signed, but lives too long
    {"authorization": _jwt(aud="tripmate-agent")},                                 # other audience
    {"authorization": _jwt(iss="someone-else")},                                   # other issuer
    {"authorization": _jwt(sub=None)},                                             # no user
    {"authorization": _jwt(sub="")},                                               # empty user
])
def test_verify_internal_rejects(headers):
    with pytest.raises(HTTPException) as e:
        verify_internal(req(headers))
    assert e.value.status_code == 401


def run_input(thread_id: str) -> dict:
    return {"threadId": thread_id, "runId": str(uuid.uuid4()), "state": {}, "tools": [], "context": [],
            "forwardedProps": {}, "messages": []}


@pytest.fixture
def client():
    if not DB_UP:
        pytest.skip("Postgres not running (make up)")
    from tripmate.orchestrator import api
    with TestClient(api.app) as c:
        yield c, api



@pytest.mark.db
def test_agent_requires_internal_auth(client):
    c, _ = client
    assert c.post("/agent", json=run_input(str(uuid.uuid4()))).status_code == 401


@pytest.mark.db
def test_other_users_thread_is_forbidden_and_untouched(client):
    c, api = client
    thread = str(uuid.uuid4())
    cfg = {"configurable": {"thread_id": thread}}
    c.portal.call(api.state["graph"].aupdate_state, cfg, {"owner_id": "alice"}, "clarify")
    before = c.portal.call(api.state["graph"].aget_state, cfg)

    r = c.post("/agent", json=run_input(thread), headers=auth(user="bob", email="bob@example.com"))
    assert r.status_code == 403
    after = c.portal.call(api.state["graph"].aget_state, cfg)
    assert after.config["configurable"]["checkpoint_id"] == before.config["configurable"]["checkpoint_id"]


@pytest.mark.db
def test_chat_history_is_restored_for_the_owner_only(client):
    """After a web restart the chat comes back from the checkpoint, in order; another user gets nothing."""
    from langchain_core.messages import AIMessage, HumanMessage
    c, api = client
    thread = str(uuid.uuid4())
    cfg = {"configurable": {"thread_id": thread}}
    msgs = [HumanMessage("show my trips", id="u1"), AIMessage("Your bookings: …", id="a1")]
    c.portal.call(api.state["graph"].aupdate_state, cfg, {"owner_id": "alice", "messages": msgs}, "clarify")
    path = f"/threads/{thread}/messages"
    assert c.get(path, headers=auth()).json() == [{"id": "u1", "role": "user", "content": "show my trips"},
                                                   {"id": "a1", "role": "assistant", "content": "Your bookings: …"}]
    assert c.get(path, headers=auth(user="bob", email="bob@example.com")).json() == []
    assert c.get(path).status_code == 401
    assert c.get("/threads/x;drop/messages", headers=auth()).status_code == 422


@pytest.mark.db
def test_demo_switch_and_checkout_need_auth(client):
    c, _ = client
    assert c.post("/admin/scenarios/hotel_fail", json={"action": "arm"}).status_code == 401
    assert c.post("/sandbox-pay/checkout", json={"order_id": "x", "method": "upi", "outcome": "success"}).status_code == 401


@pytest.mark.db
def test_checkout_only_for_own_order(client):
    c, api = client
    from tripmate.agents.booking_agent import payments
    from tripmate.shared.schemas import Money
    order = c.portal.call(payments.create_order, api.state["pool"], Money.from_rupees(100), uuid.uuid4().hex * 2,
                          "alice")
    body = {"order_id": order["order_id"], "method": "upi", "outcome": "success"}
    assert c.post("/sandbox-pay/checkout", json=body, headers=auth(user="bob")).status_code == 404
    assert c.post("/sandbox-pay/checkout", json=body, headers=auth(user="alice")).json()["signature"]


@pytest.mark.db
def test_webhook_stays_signature_authenticated(client):
    c, _ = client
    r = c.post("/webhooks/payments", content=b"{}", headers={"x-webhook-signature": "bad", "x-webhook-event-id": "e"})
    assert r.status_code == 400


@pytest.mark.db
def test_health_is_public(client):
    c, _ = client
    assert c.get("/health").json()["status"] == "ok"


@pytest.mark.db
def test_trips_and_notifications_need_auth(client):
    c, _ = client
    assert c.get("/trips").status_code == 401
    assert c.get("/notifications").status_code == 401
    assert c.post("/notifications/read").status_code == 401


@pytest.mark.db
def test_trips_and_notifications_are_per_user(client):
    c, api = client
    from tests.test_hotel_agent import HOTELS
    from tripmate.agents.booking_agent import sandbox
    from tripmate.agents.notification_agent import notifier
    alice, bob = f"alice-{uuid.uuid4()}", f"bob-{uuid.uuid4()}"
    pool = api.state["pool"]
    ref = c.portal.call(sandbox.confirm, pool, HOTELS[0], alice, f"k-{uuid.uuid4()}")
    c.portal.call(notifier.handle_event, pool, {"event_id": str(uuid.uuid4()), "type": "booking_confirmed",
                                                "user_id": alice, "payload": {
                                                    "booking_ref": ref, "kind": "hotel", "amount_minor": 280500,
                                                    "currency": "INR", "item": {"name": "Centaur"}}})
    trips = c.get("/trips", headers=auth(user=alice)).json()
    assert [t["booking_ref"] for t in trips] == [ref]
    assert trips[0]["city"] == "Delhi" and trips[0]["passengers"] is None  # My Trips shows the city
    assert c.get("/trips", headers=auth(user=bob)).json() == []
    n = c.get("/notifications", headers=auth(user=alice)).json()
    assert n["unread"] == 1 and ref in n["items"][0]["title"]
    assert c.get("/notifications", headers=auth(user=bob)).json() == {"items": [], "unread": 0}
    assert c.post("/notifications/read", headers=auth(user=alice)).status_code == 200
    assert c.get("/notifications", headers=auth(user=alice)).json()["unread"] == 0


@pytest.mark.db
def test_memories_are_per_user(client):
    c, api = client
    from tripmate.agents.preference_agent import memory
    from tripmate.shared.schemas import Preference
    alice, bob = f"alice-{uuid.uuid4()}", f"bob-{uuid.uuid4()}"
    c.portal.call(memory.save_preferences, api.state["pool"], alice, [Preference(text="Window seat")])
    assert c.get("/memories").status_code == 401
    [m] = c.get("/memories", headers=auth(user=alice)).json()
    assert m["content"] == "Window seat" and c.get("/memories", headers=auth(user=bob)).json() == []
    assert c.delete(f"/memories/{m['id']}", headers=auth(user=bob)).status_code == 404
    assert c.delete(f"/memories/{m['id']}", headers=auth(user=alice)).status_code == 200
    assert c.get("/memories", headers=auth(user=alice)).json() == []


@pytest.mark.db
def test_per_user_run_limit_returns_429_with_retry_after(client, monkeypatch):
    c, api = client
    monkeypatch.setattr(api.settings, "user_runs_per_min", 0)  # every run is over the limit
    r = c.post("/agent", json=run_input(str(uuid.uuid4())), headers=auth(user=f"limit-{uuid.uuid4()}"))
    assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1


@pytest.mark.db
def test_user_routes_are_rate_limited_per_user(client, monkeypatch):
    c, api = client
    monkeypatch.setattr(api.settings, "user_api_per_min", 2)
    me, other = f"limit-{uuid.uuid4()}", f"limit-{uuid.uuid4()}"
    assert [c.get("/memories", headers=auth(user=me)).status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/trips", headers=auth(user=me)).status_code == 429          # one budget across the routes
    assert c.get("/memories", headers=auth(user=other)).status_code == 200   # per user, not global
