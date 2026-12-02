"""Agent-to-agent auth: short-lived, scoped JWTs (COMPONENTS §6, RULES.md #19).

The orchestrator signs one token per call: aud = the agent it calls, scope = that skill's scope, sub = the user it
acts for. Every agent verifies issuer, audience, expiry and scope before doing any work.
# shortcut: one shared HS256 secret from .env; production = OAuth2 client-credentials server, RS256 keys per agent, mTLS
"""

import time

import jwt

from tripmate.shared.config import UnsafeConfigError, get_settings

ISSUER = "tripmate-orchestrator"
TTL_S = 300


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _secret() -> str:
    secret = get_settings().agent_jwt_secret
    if len(secret) < 32:
        raise UnsafeConfigError("AGENT_JWT_SECRET must be set (32+ chars)")
    return secret


def issue_token(aud: str, scopes: list[str], sub: str | None = None, ttl: int = TTL_S) -> str:
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": aud, "scope": " ".join(scopes), "iat": now, "exp": now + ttl}
    if sub:
        claims["sub"] = sub
    return jwt.encode(claims, _secret(), algorithm="HS256")


def verify(authorization: str | None, aud: str, scope: str) -> dict:
    """Claims of a valid token for this agent and scope; AuthError(401) bad/expired/other audience, (403) no scope."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthError(401, "missing bearer token")
    try:
        claims = jwt.decode(authorization[7:], _secret(), algorithms=["HS256"], audience=aud, issuer=ISSUER,
                            options={"require": ["exp", "iat", "aud", "iss"]})
    except jwt.PyJWTError as e:
        raise AuthError(401, f"invalid token: {e}") from e
    if scope not in claims.get("scope", "").split():
        raise AuthError(403, f"token lacks scope {scope}")
    return claims
