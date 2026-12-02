"""Policy Agent as an A2A service: cited travel-policy rules and answers."""

from tripmate.agents.policy_agent import policy
from tripmate.shared.a2a_server import Skill, make_agent_app

NAME, SCOPE = "policy-agent", "policy.read"


def app(pool, url: str):
    async def get_rules(inp, ctx):
        return (await policy.get_rules(pool)).model_dump(mode="json")

    async def answer_policy_question(inp, ctx):
        text, cites = await policy.answer_question(pool, inp["question"])
        return {"text": text, "citations": cites}
    return make_agent_app(NAME, "Company travel policy as machine-checkable rules with citations.", url, [
        Skill("get_rules", "Rules of the current policy version.", SCOPE, get_rules),
        Skill("answer_policy_question", "Answer from the policy with section citations.", SCOPE,
              answer_policy_question, ["Can I book business class for a 2-hour flight?"]),
    ])
