"""Orchestrator graph wiring.

router -> clarify | unsupported | remember | context (preferences, "like my X trip") -> [Send: search_item per item] -> rank -> relax (bounded) | no_results
       | show_results | approval (interrupt) -> reprice -> payment (interrupt) -> book
       -> partial_failure (interrupt) -> compensate
       | trips (status / list)
       | find_booking -> choose (interrupt) -> cancel_booking (interrupt) | search_item (flight date change, then the
         same rank -> approval -> reprice -> payment -> book path; book applies the change)
"""

from langgraph.graph import END, START, StateGraph
from psycopg_pool import AsyncConnectionPool

from tripmate.orchestrator.nodes import approve, context, info, intake, manage, search
from tripmate.orchestrator.nodes.book import make_book, make_compensate, partial_failure
from tripmate.orchestrator.nodes.pay import make_payment
from tripmate.orchestrator.state import TripState


def _after_router(state: TripState):
    return intake.after_route(state)


def build_graph(checkpointer, pool: AsyncConnectionPool):
    g = StateGraph(TripState)
    g.add_node("router", intake.route)
    g.add_node("clarify", intake.clarify)
    g.add_node("unsupported", intake.unsupported)
    g.add_node("context", context.make_context(pool), destinations=("search_item", END))
    g.add_node("remember", info.make_remember(pool))
    g.add_node("policy_answer", info.make_policy_answer(pool))
    g.add_node("search_item", search.search_item)
    g.add_node("rank", search.make_rank(pool))
    g.add_node("relax", search.relax)
    g.add_node("no_results", search.no_results)
    g.add_node("show_results", search.show_results)
    g.add_node("approval", approve.approval, destinations=("reprice", "approval", END))
    g.add_node("reprice", approve.reprice, destinations=("payment", "approval"))
    g.add_node("payment", make_payment(pool), destinations=("book", "payment", END))
    g.add_node("book", make_book(pool), destinations=("partial_failure", END))
    g.add_node("partial_failure", partial_failure, destinations=("compensate",))
    g.add_node("compensate", make_compensate(pool))
    g.add_node("trips", manage.make_trips(pool))
    g.add_node("find_booking", manage.make_find_booking(pool), destinations=("cancel_booking", "context", END))
    g.add_node("cancel_booking", manage.make_cancel_booking(pool))

    g.add_edge(START, "router")
    g.add_conditional_edges("router", _after_router, ["clarify", "unsupported", "context", "trips", "find_booking",
                                                      "remember", "policy_answer"])
    g.add_edge("search_item", "rank")
    g.add_conditional_edges("rank", search.after_rank, ["relax", "no_results", "show_results", "approval"])
    g.add_edge("relax", "rank")
    for n in ("clarify", "unsupported", "no_results", "show_results", "compensate", "trips", "cancel_booking", "remember", "policy_answer"):
        g.add_edge(n, END)
    return g.compile(checkpointer=checkpointer)
