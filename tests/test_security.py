"""P4.7 security review checks: every route has a known guard, no API docs, webhook replays and bad agent tokens."""

import hashlib
import hmac
import json
import re
import time
import uuid
from pathlib import Path

import jwt
import pytest
from fastapi.routing import APIRoute

from tests.test_a2a import asgi, booking_app, rpc_body
from tripmate.agents.booking_agent import payments
from tripmate.orchestrator import api
from tripmate.shared.a2a_server import SKILL_HEADER
from tripmate.shared.config import get_settings

WEB_API = Path(__file__).parents[1] / "web/app/api"

# Every route and the guard it must have. A new route without an entry here fails the test.
PYTHON_ROUTES = {
    ("GET", "/health"): "public",
    ("POST", "/agent"): "verify_internal",
    ("GET", "/trips"): "limited_user",
    ("GET", "/threads/{thread_id}/messages"): "limited_user",  # + owner check in the handler
    ("GET", "/notifications"): "limited_user",
    ("POST", "/notifications/read"): "limited_user",
    ("GET", "/memories"): "limited_user",
    ("DELETE", "/memories/{memory_id}"): "limited_user",
    ("POST", "/sandbox-pay/checkout"): "limited_user",
    ("POST", "/webhooks/payments"): "signature",  # HMAC over the raw body, checked in payments.handle_webhook
    ("GET", "/admin/scenarios"): "require_admin",
    ("POST", "/admin/scenarios/{scenario_id}"): "require_admin",
    ("GET", "/admin/audit"): "require_admin",
    ("GET", "/admin/metrics"): "require_admin",
}
WEB_ROUTES = {  # route file -> what guards it
    "auth/[...all]/route.ts": "toNextJsHandler(auth)",  # Better Auth itself (sign-in/up, origin-checked)
    "admin/[...path]/route.ts": "forwardAdmin(",
    "copilotkit/[[...path]]/route.ts": "auth.api.getSession(",
    "sandbox-pay/route.ts": "auth.api.getSession(",
    "trips/route.ts": "forward(",
    "threads/[id]/route.ts": "forward(",
    "notifications/route.ts": "forward(",
    "notifications/read/route.ts": "forward(",
    "memories/route.ts": "forward(",
    "memories/[id]/route.ts": "forward(",
}


def test_every_python_route_has_its_guard():
    found = {}
    for r in api.app.routes:
        if isinstance(r, APIRoute):
            # a guard that wraps verify_internal (limited_user) counts as both
            deps = {d.call.__name__ for d in r.dependant.dependencies} | \
                   {sub.call.__name__ for d in r.dependant.dependencies for sub in d.dependencies}
            for m in r.methods:
                found[(m, r.path)] = deps
    assert set(found) == set(PYTHON_ROUTES), "route added/removed: update PYTHON_ROUTES with its guard"
    for route, guard in PYTHON_ROUTES.items():
        if guard in ("verify_internal", "require_admin", "limited_user"):
            assert guard in found[route], route
            if guard == "limited_user":
                assert "verify_internal" in found[route], route
        else:
            assert not found[route], route  # public/signature routes must not pretend to have a user


def test_every_web_api_route_has_its_guard():
    files = {str(p.relative_to(WEB_API)): p.read_text() for p in WEB_API.rglob("route.ts")}
    assert set(files) == set(WEB_ROUTES), "web API route added/removed: update WEB_ROUTES with its guard"
    for name, guard in WEB_ROUTES.items():
        assert guard in files[name], name


def test_no_dangerous_html_in_the_web_app():
    root = WEB_API.parents[1]
    hits = [p for d in ("app", "components", "lib") for p in (root / d).rglob("*.tsx")
            if "dangerouslySetInnerHTML" in p.read_text()]
    assert hits == []


def test_web_sets_security_headers():
    cfg = (WEB_API.parents[1] / "next.config.ts").read_text()
    for header in ("Content-Security-Policy", "X-Frame-Options", "X-Content-Type-Options", "Referrer-Policy",
                   "frame-ancestors 'none'", "object-src 'none'", "poweredByHeader: false"):
        assert header in cfg, header


def test_api_docs_are_off():
    paths = {getattr(r, "path", "") for r in api.app.routes}
    assert not paths & {"/docs", "/redoc", "/openapi.json", "/docs/oauth2-redirect"}


# --- webhooks: signature + freshness ---

def signed(event: dict) -> tuple[bytes, str]:
    body = json.dumps(event).encode()
    return body, hmac.new(get_settings().payment_webhook_secret.encode(), body, hashlib.sha256).hexdigest()


@pytest.mark.db
@pytest.mark.parametrize("created_at", [int(time.time()) - 3600, int(time.time()) + 3600, None, "now"],
                         ids=["an-hour-old", "from-the-future", "undated", "string-date"])
async def test_stale_or_undated_webhook_is_rejected_even_when_signed(pool, created_at):
    event = {"event": "payment.captured", "payload": {"payment_id": "pay_x", "order_id": "order_x"}}
    if created_at is not None:
        event["created_at"] = created_at
    body, sig = signed(event)
    with pytest.raises(payments.InvalidSignature):
        await payments.handle_webhook(pool, body, sig, f"evt_{uuid.uuid4().hex}")


# --- agent tokens: alg=none, missing exp ---

def _claims(**drop_or_set):
    now = int(time.time())
    c = {"iss": "tripmate-orchestrator", "aud": "booking-agent", "scope": "bookings.read", "sub": "alice",
         "iat": now, "exp": now + 60}
    for k, v in drop_or_set.items():
        c.pop(k) if v is None else c.__setitem__(k, v)
    return c


@pytest.mark.parametrize("token", [
    jwt.encode(_claims(), key="", algorithm="none"),  # unsigned
    jwt.encode(_claims(exp=None), get_settings().agent_jwt_secret, algorithm="HS256"),  # never expires
    jwt.encode(_claims(iat=None), get_settings().agent_jwt_secret, algorithm="HS256"),
    jwt.encode(_claims(), get_settings().agent_jwt_secret, algorithm="HS512"),  # algorithm not on the allow-list
], ids=["alg-none", "no-exp", "no-iat", "hs512"])
async def test_agent_rejects_unsigned_or_unbounded_tokens(token, monkeypatch):
    from tripmate.agents.booking_agent import sandbox
    called = []

    async def list_bookings(pool, user_id):
        called.append(user_id)
        return []
    monkeypatch.setattr(sandbox, "list_bookings", list_bookings)
    async with asgi(booking_app()) as http:
        r = await http.post("/a2a", json=rpc_body("list_bookings", {}),
                            headers={"authorization": f"Bearer {token}", SKILL_HEADER: "list_bookings",
                                     "A2A-Version": "1.0"})
    assert r.status_code == 401 and called == []


def test_no_secrets_in_tracked_files():
    import subprocess
    files = subprocess.run(["git", "ls-files"], capture_output=True, text=True, check=True,
                           cwd=WEB_API.parents[2]).stdout.split()
    assert not [f for f in files if re.search(r"(^|/)\.env($|\.local$|\.production$)", f)]
    key = re.compile(r"gsk_[A-Za-z0-9]{20,}|AIza[0-9A-Za-z_-]{30,}|sk-lf-[0-9a-f-]{20,}|re_[A-Za-z0-9]{24,}")
    root = WEB_API.parents[2]
    leaks = [f for f in files if (root / f).is_file() and (root / f).stat().st_size < 2_000_000
             and key.search((root / f).read_text(errors="ignore"))]
    assert leaks == []
