"""Who is calling. Only the Next.js server calls this API: it verifies the Better Auth session and forwards the user
id together with a shared internal token. Anything else is rejected (RULES.md #18, #19)."""

import hmac

from fastapi import HTTPException, Request
from pydantic import BaseModel

from tripmate.shared.config import get_settings


class UserContext(BaseModel):
    user_id: str
    email: str


def verify_internal(request: Request) -> UserContext:
    token = get_settings().internal_api_token
    sent = request.headers.get("authorization", "")
    user_id = request.headers.get("x-tripmate-user", "")
    if not token or not hmac.compare_digest(sent.encode(), f"Bearer {token}".encode()) or not user_id:
        raise HTTPException(401, "unauthorised")
    return UserContext(user_id=user_id, email=request.headers.get("x-tripmate-email", ""))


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
