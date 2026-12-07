"""Preference / Memory Agent as an A2A service. Every skill works on the token's user only (RULES.md #18)."""

from tripmate.agents.preference_agent import memory
from tripmate.shared.a2a_server import Skill, SkillContext, make_agent_app
from tripmate.shared.schemas import HotelOffer, Preference

NAME = "preference-agent"


def _user(ctx: SkillContext) -> str:
    if not ctx.user_id:
        raise PermissionError("memory skills need a user (token sub)")
    return ctx.user_id


def app(pool, url: str):
    async def recall_hints(inp, ctx):
        return memory.merge_hints(await memory.recall(pool, _user(ctx), inp["query"])).model_dump()

    async def find_reference(inp, ctx):
        ref = await memory.find_reference(pool, _user(ctx), inp["text"])
        return {"memory": ref.model_dump(mode="json") if ref else None}

    async def rank_like(inp, ctx):
        pairs = await memory.rank_like(pool, [HotelOffer.model_validate(o) for o in inp["offers"]],
                                       memory.Memory.model_validate(inp["reference"]))
        return {"ranked": [{"offer": h.model_dump(mode="json"), "reason": r} for h, r in pairs]}

    async def save_hotel_stay(inp, ctx):
        await memory.save_hotel_stay(pool, _user(ctx), inp["booking_ref"], HotelOffer.model_validate(inp["offer"]),
                                     inp.get("near"))
        return {}

    async def forget_stay(inp, ctx):
        return {"forgotten": await memory.forget_stay(pool, _user(ctx), inp["booking_ref"])}

    async def save_preferences(inp, ctx):
        saved = await memory.save_preferences(pool, _user(ctx), [Preference.model_validate(p) for p in inp["preferences"]])
        return {"saved": saved}

    async def list_memories(inp, ctx):
        return {"memories": [m.model_dump(mode="json") for m in await memory.list_memories(pool, _user(ctx))]}

    async def delete_memory(inp, ctx):
        return {"deleted": await memory.delete_memory(pool, _user(ctx), int(inp["id"]))}
    return make_agent_app(NAME, "Remembers preferences and past stays (pgvector); finds 'like my Goa trip'.", url, [
        Skill("recall_hints", "Soft preference hints relevant to a request.", "memory.read", recall_hints),
        Skill("find_reference", "Resolve 'my Goa trip' to a stored stay.", "memory.read", find_reference),
        Skill("rank_like", "Rank hotels by similarity to a stored stay, with reasons.", "memory.read", rank_like),
        Skill("save_hotel_stay", "Remember a booked stay (once per booking).", "memory.write", save_hotel_stay),
        Skill("forget_stay", "Forget the stay of a cancelled booking.", "memory.write", forget_stay),
        Skill("save_preferences", "Remember the user's preferences.", "memory.write", save_preferences),
        Skill("list_memories", "Everything remembered about the user.", "memory.read", list_memories),
        Skill("delete_memory", "Forget one memory.", "memory.write", delete_memory),
    ])
