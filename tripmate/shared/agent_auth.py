"""Agent-to-agent auth: short-lived, scoped JWTs (COMPONENTS §6, RULES.md #19).

The orchestrator signs one token per call: aud = the agent it calls, scope = that skill's scope, sub = the user it
acts for. Every agent verifies issuer, audience, expiry and scope before doing any work.

A second issuer, the MCP server (Phase 5), signs with its own secret and may only hold MCP_SCOPES: an outside LLM
client can search and plan through it, never book, pay, cancel or refund (RULES.md #13, #19).
# shortcut: one shared HS256 secret from .env; production = OAuth2 client-credentials server, RS256 keys per agent, mTLS
"""

import time

import jwt

from tripmate.shared.config import UnsafeConfigError, get_settings

ISSUER = "tripmate-orchestrator"
MCP_ISSUER = "tripmate-mcp"
MCP_SCOPES = frozenset({"flights.search", "hotels.search", "policy.read", "prices.quote", "bookings.read",
                        "memory.read", "memory.write", "notifications.read"})
TTL_S = 300


class AuthError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(detail)
        self.status, self.detail = status, detail


def _secret(issuer: str = ISSUER) -> str:
    s = get_settings()
    name, secret = ("MCP_AGENT_JWT_SECRET", s.mcp_agent_jwt_secret) if issuer == MCP_ISSUER else \
        ("AGENT_JWT_SECRET", s.agent_jwt_secret)
    if len(secret) < 32:
        raise UnsafeConfigError(f"{name} must be set (32+ chars)")
    if issuer == MCP_ISSUER and secret == s.agent_jwt_secret:
        raise UnsafeConfigError("MCP_AGENT_JWT_SECRET must differ from AGENT_JWT_SECRET")
    return secret


def issue_token(aud: str, scopes: list[str], sub: str | None = None, ttl: int = TTL_S, issuer: str = ISSUER) -> str:
    if issuer == MCP_ISSUER and not set(scopes) <= MCP_SCOPES:
        raise AuthError(403, f"{MCP_ISSUER} may not hold {sorted(set(scopes) - MCP_SCOPES)}")
    now = int(time.time())
    claims = {"iss": issuer, "aud": aud, "scope": " ".join(scopes), "iat": now, "exp": now + ttl}
    if sub:
        claims["sub"] = sub
    return jwt.encode(claims, _secret(issuer), algorithm="HS256")


def verify(authorization: str | None, aud: str, scope: str) -> dict:
    """Claims of a valid token for this agent and scope; AuthError(401) bad/expired/other audience, (403) no scope."""
    if not authorization or not authorization.lower().startswith("bearer "):
        raise AuthError(401, "missing bearer token")
    token = authorization[7:]
    try:
        # The issuer only picks which secret to check against; the full check below verifies it again.
        issuer = MCP_ISSUER if jwt.decode(token, options={"verify_signature": False}).get("iss") == MCP_ISSUER \
            else ISSUER
        claims = jwt.decode(token, _secret(issuer), algorithms=["HS256"], audience=aud, issuer=issuer,
                            options={"require": ["exp", "iat", "aud", "iss"]})
    except UnsafeConfigError as e:  # MCP issuer not configured on this agent: its tokens are simply not accepted
        raise AuthError(401, f"invalid token: {e}") from e
    except jwt.PyJWTError as e:
        raise AuthError(401, f"invalid token: {e}") from e
    if issuer == MCP_ISSUER and scope not in MCP_SCOPES:
        raise AuthError(403, f"{MCP_ISSUER} may not use scope {scope}")
    if scope not in claims.get("scope", "").split():
        raise AuthError(403, f"token lacks scope {scope}")
    return claims
