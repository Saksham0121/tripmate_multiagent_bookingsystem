"""Notification Agent as an A2A service. Delivery itself is event-driven (Redis Stream consumer, P2.9)."""

from tripmate.agents.notification_agent import notifier
from tripmate.shared.a2a_server import Skill, SkillContext, make_agent_app

NAME = "notification-agent"


def _user(ctx: SkillContext) -> str:
    if not ctx.user_id:
        raise PermissionError("notification skills need a user (token sub)")
    return ctx.user_id


def app(pool, url: str):
    async def list_notifications(inp, ctx):
        return await notifier.list_notifications(pool, _user(ctx))

    async def mark_read(inp, ctx):
        await notifier.mark_read(pool, _user(ctx))
        return {}
    return make_agent_app(NAME, "In-app notifications and [DEMO] emails for trip events.", url, [
        Skill("list_notifications", "Latest notifications and unread count.", "notifications.read", list_notifications),
        Skill("mark_notifications_read", "Mark all notifications read.", "notifications.write", mark_read),
    ])
