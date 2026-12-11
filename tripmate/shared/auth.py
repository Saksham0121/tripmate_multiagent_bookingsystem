"""Who is calling. Only the Next.js server calls this API: it verifies the Better Auth session, then signs a short-lived
identity token (HS256 JWT, key INTERNAL_API_TOKEN) naming that user. Anything else is rejected (RULES.md #18, #19).

The user id and email live inside the signed token, never in plain headers: a caller holding a captured token can
act only as that one user, for at most IDENTITY_TTL_S, and can't change the email that decides who is an admin.
# shortcut: one shared HMAC key; production = RS256 key held only by the web server, public key here
"""

import time

import jwt
from fastapi import HTTPException, Request
from pydantic import BaseModel

from tripmate.shared.config import get_settings

ISSUER, AUDIENCE = "tripmate-web", "tripmate-api"
IDENTITY_TTL_S = 60  # signed per request; a streamed chat run only needs it to be valid when it starts


class UserContext(BaseModel):
    user_id: str
    email: str


def issue_identity(user_id: str, email: str, ttl: int = IDENTITY_TTL_S, secret: str | None = None) -> str:
    """What the Next.js server signs (web/lib/agent-api.ts); used here by tests and the load test."""
    now = int(time.time())
    return jwt.encode({"iss": ISSUER, "aud": AUDIENCE, "sub": user_id, "email": email, "iat": now, "exp": now + ttl},
                      secret or get_settings().internal_api_token, algorithm="HS256")


def verify_internal(request: Request) -> UserContext:
    secret = get_settings().internal_api_token
    sent = request.headers.get("authorization", "")
    if not secret or not sent.lower().startswith("bearer "):
        raise HTTPException(401, "unauthorised")
    try:
        claims = jwt.decode(sent[7:], secret, algorithms=["HS256"], audience=AUDIENCE, issuer=ISSUER,
                            options={"require": ["exp", "iat", "sub", "aud", "iss"]})
    except jwt.PyJWTError as e:
        raise HTTPException(401, "unauthorised") from e
    if not claims["sub"] or claims["exp"] - claims["iat"] > IDENTITY_TTL_S:  # no long-lived tokens, even if signed
        raise HTTPException(401, "unauthorised")
    return UserContext(user_id=claims["sub"], email=claims.get("email") or "")


def is_admin(email: str) -> bool:
    # shortcut: allow-list in config; move to Better Auth roles/organisations when there is more than one admin
    admins = {e.strip().lower() for e in get_settings().admin_emails.split(",") if e.strip()}
    return bool(email) and email.lower() in admins


def require_admin(request: Request) -> UserContext:
    """Internal auth first (401), then the verified email must be on ADMIN_EMAILS (403)."""
    user = verify_internal(request)
    if not is_admin(user.email):
        raise HTTPException(403, "admins only")
    return user
