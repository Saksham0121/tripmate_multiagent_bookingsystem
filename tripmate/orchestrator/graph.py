"""Orchestrator graph wiring.

router -> clarify | unsupported | remember | policy_answer | trips
       | context (policy rules, preferences, "like my X trip") -> [Send: search_item per item] -> rank (policy first)
         -> relax (bounded) | no_results | show_results | approval (interrupt) -> reprice -> payment (interrupt)
         -> book -> partial_failure (interrupt) -> swap (next ranked option) -> book | compensate
       | find_booking -> choose (interrupt) -> cancel_booking (interrupt) | context (flight date change, then the same
         search -> approval -> payment -> book path; book applies the change)
Every finished reply -> next_request -> router while a multi-intent message has sub-requests left (max 3).
"""

from langgraph.graph import END, START, StateGraph
from psycopg_pool import AsyncConnectionPool

from tripmate.orchestrator.agents import directory
from tripmate.orchestrator.nodes import approve, context, info, intake, manage, search
from tripmate.orchestrator.nodes.book import make_book, make_compensate, make_swap, partial_failure
from tripmate.orchestrator.nodes.pay import make_payment
from tripmate.orchestrator.state import TripState


def _after_router(state: TripState):
    return intake.after_route(state)


def build_graph(checkpointer, pool: AsyncConnectionPool | None, agents=None):
    """Every agent is reached over A2A through `agents` (an AgentDirectory). Without a database (pool=None, unit tests)
    the context step skips policy and memory, as before Phase 3."""
    agents = agents or directory(pool)
    g = StateGraph(TripState)
    g.add_node("router", intake.route)
    g.add_node("clarify", intake.clarify)
    g.add_node("unsupported", intake.unsupported)
    g.add_node("context", context.make_context(agents, enabled=pool is not None),
               destinations=("search_item", "fare_calendar", END))
    g.add_node("fare_calendar", search.make_fare_calendar(agents), destinations=("search_item", "next_request", END))
    g.add_node("remember", info.make_remember(agents))
    g.add_node("policy_answer", info.make_policy_answer(agents))
    g.add_node("search_item", search.make_search_item(agents))
    g.add_node("rank", search.make_rank(agents))
    g.add_node("relax", search.relax)
    g.add_node("no_results", search.no_results)
    g.add_node("show_results", search.show_results)
    g.add_node("approval", approve.approval, destinations=("reprice", "approval", END))
    g.add_node("reprice", approve.make_reprice(agents), destinations=("payment", "approval"))
    g.add_node("payment", make_payment(agents), destinations=("book", "payment", END))
    g.add_node("book", make_book(agents, remember=pool is not None), destinations=("partial_failure", "next_request", END))
    g.add_node("next_request", intake.next_request)
    g.add_node("partial_failure", partial_failure, destinations=("compensate", "swap"))
    g.add_node("swap", make_swap(agents))
    g.add_node("compensate", make_compensate(agents))
    g.add_node("trips", manage.make_trips(agents))
    g.add_node("find_booking", manage.make_find_booking(agents), destinations=("cancel_booking", "context", END))
    g.add_node("cancel_booking", manage.make_cancel_booking(agents),
               destinations=("cancel_booking", "next_request", END))

    g.add_edge(START, "router")
    g.add_conditional_edges("router", _after_router, {n: n for n in (
        "clarify", "unsupported", "context", "trips", "find_booking", "remember", "policy_answer")} | {"end": END})
    g.add_edge("search_item", "rank")
    g.add_conditional_edges("rank", search.after_rank, ["relax", "no_results", "show_results", "approval"])
    g.add_edge("relax", "rank")
    g.add_edge("clarify", END)
    g.add_edge("next_request", "router")
    g.add_edge("swap", "book")
    for n in ("unsupported", "no_results", "show_results", "compensate", "trips", "remember",
              "policy_answer"):
        g.add_conditional_edges(n, intake.after_done, {"next_request": "next_request", "end": END})
    return g.compile(checkpointer=checkpointer)
