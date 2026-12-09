"""Parallel search (one branch per item via Send), ranking, budget report, bounded relaxation."""

import logging
from datetime import date, timedelta

from langgraph.graph import END
from langgraph.types import Command, Send, interrupt

from tripmate.agents.policy_agent import policy
from tripmate.agents.price_agent import pricing
from tripmate.orchestrator.nodes import intake
from tripmate.orchestrator.nodes.common import (
    ITEM,
    MAX_OPTIONS,
    done,
    flight_extras,
    item_label,
    offer_line,
    offer_of,
    request_of,
    search_items,
    usual_price_line,
)
from tripmate.orchestrator.ranking import (
    apply_policy_flights,
    apply_policy_hotels,
    filter_flights,
    filter_hotels,
    prefer_flights,
    prefer_hotels,
    rank_flights,
    rank_hotels,
    tie_break,
)
from tripmate.orchestrator.state import TripState
from tripmate.shared.a2a_client import InputRequired
from tripmate.shared.schemas import FlightItem, FlightOffer, Money, PreferenceHints
from tripmate.shared.serpapi_client import SearchError

log = logging.getLogger(__name__)
RADII_KM = [5, 10, 20]  # hotel radius around an airport: soft constraint, widened one step per relax round
MAX_RELAX_ROUNDS = 2


def plan_search(state: TripState) -> list[Send]:
    hints = (state.get("context") or {}).get("hints") or {}
    return [Send("search_item", {"item": i.model_dump(mode="json"), "hints": hints})
            for i in search_items(request_of(state))]


def _calendar_airlines(item: FlightItem, rules: policy.PolicyRules | None) -> list[str]:
    """Airlines the price calendar may count: the user's preferred ones, within the policy's approved list."""
    allowed = set(rules.allowed_airlines or []) if rules else set()
    preferred = set(item.preferred_airlines)
    return sorted((preferred & allowed or allowed) if allowed else preferred)


def _calendar_text(item: FlightItem, start: date, end: date, prices: list[dict]) -> str:
    by_day = {p["date"]: Money.model_validate(p["price"]) for p in prices}
    head = f"**{item.origin} → {item.destination}**, lowest one-way fare per day:"
    if not by_day:
        return f"{head}\n\nNo fares found between {start:%a %d %b} and {end:%a %d %b}."
    low = min(m.amount_minor for m in by_day.values())
    lines = []
    for n in range((end - start).days + 1):
        day = start + timedelta(days=n)
        fare = by_day.get(day)
        mark = " ← cheapest" if fare and fare.amount_minor == low else ""
        lines.append(f"- {day:%a %d %b}: {fare.display() if fare else 'no fare found'}{mark}")
    cheapest = [d for d, m in sorted(by_day.items()) if m.amount_minor == low]
    days = [f"{d:%a %d %b}" for d in cheapest]
    names = days[0] if len(days) == 1 else f"{', '.join(days[:-1])} and {days[-1]}"
    return (f"{head}\n\n" + "\n".join(lines) + f"\n\nCheapest: {names} at {by_day[cheapest[0]].display()}. "
            f"Say \"show flights on {cheapest[0]:%d %b}\" to see the flights that day.")


def make_fare_calendar(agents):
    async def fare_calendar(state: TripState, config) -> Command:
        """A fare question in one search per route (Google Flights price calendar) instead of one per date. If the
        calendar fails, compare dates the older way: a full search per date (at most ±2 days)."""
        req, ctx = request_of(state), state.get("context") or {}
        rules = policy.PolicyRules.model_validate(ctx["policy"]) if ctx.get("policy") else None
        user_id, today = config["configurable"].get("user_id"), policy.today()
        notes, sections, calendar = list(ctx.get("notes") or []), [], {}
        for item in (i for i in req.items if isinstance(i, FlightItem)):
            start, end = item.depart_date - timedelta(days=item.flexible_days), item.depart_date + timedelta(
                days=item.flexible_days)
            earliest = today + timedelta(days=rules.min_advance_days if rules and rules.min_advance_days else 0)
            if start < earliest:
                if rules and rules.min_advance_days and earliest > max(start, today):
                    notes.append(f"Dates within {rules.min_advance_days} days left out: book at least "
                                 f"{rules.min_advance_days} days ahead ({rules.cite('min_advance_days')})")
                start = earliest
            if start > end:
                sections.append(f"**{item.origin} → {item.destination}**: no dates left to compare in that range.")
                continue
            airlines = _calendar_airlines(item, rules)
            if rules and rules.allowed_airlines:
                notes.append(f"Only approved airlines counted: {', '.join(airlines)} ({rules.cite('allowed_airlines')})")
            try:
                out = await agents.call("price_calendar", {
                    "item": item.model_dump(mode="json"), "start": start.isoformat(), "end": end.isoformat(),
                    "airlines": airlines}, user_id=user_id)
            except SearchError as e:
                log.warning("price calendar failed, comparing dates one search each: %s", e)
                return Command(goto=plan_search(state))
            calendar[f"{item.origin}-{item.destination}"] = out["prices"]
            prices = [{**p, "date": date.fromisoformat(p["date"])} for p in out["prices"]]
            sections.append(_calendar_text(item, start, end, prices))
        policy_text = ("\n\nCompany travel policy:\n" + "\n".join(f"- {n}" for n in dict.fromkeys(notes))
                       if notes else "")
        update = {**done(state, "\n\n".join(sections) + policy_text, "results_shown"), "fare_calendar": calendar}
        nxt = intake.after_done({**state, **update})
        return Command(goto=END if nxt == "end" else nxt, update=update)
    return fare_calendar


def make_search_item(agents):
    async def search_item(payload: dict, config) -> dict:
        """One parallel branch: the Flight or Hotel Agent, found by skill id in the Agent Cards."""
        item = ITEM.validate_python(payload["item"])
        user_id = config["configurable"].get("user_id")  # whose demo switches apply (policy_akasa, inject_text, …)
        kind = "flight" if isinstance(item, FlightItem) else "hotel"
        skill, inp = f"search_{kind}s", {"item": item.model_dump(mode="json")}
        try:
            try:
                out = await agents.call(skill, inp, user_id=user_id)
            except InputRequired as q:  # the agent asked back (A2A input-required)
                answer = _answer(q.question.get("args") or q.question, payload.get("hints") or {},
                                 agents.agent_for(skill), item)
                out = await agents.call(skill, {**inp, "tie_break": answer}, task_id=q.task_id,
                                        context_id=q.context_id, user_id=user_id)
            result = {"item_id": item.item_id, "kind": kind, "offers": out["offers"], "prefer": out.get("prefer")}
        except SearchError as e:
            result = {"item_id": item.item_id, "kind": kind, "error": str(e)}
        return {"search_results": [result]}
    return search_item


def _answer(question: dict, hints: dict, agent: str, item) -> str:
    """Answer from stored preferences when they decide it; otherwise ask the user (interrupt)."""
    options = question.get("options") or []
    known = [o for o in options if o in (hints.get("hotel_extras") or [])]
    if known:
        return known[0]
    reply = interrupt({"type": "agent_question", "mode": "demo", "agent": agent, "item_id": item.item_id,
                       "label": item_label(item), "question": question.get("question", ""), "options": options})
    reply = reply if isinstance(reply, dict) else {}
    return reply.get("answer") if reply.get("answer") in options else "none"  # dismissed: no preference


def _latest(state: TripState) -> dict[str, dict]:
    return {r["item_id"]: r for r in state.get("search_results", [])}


def make_rank(agents):
    async def rank(state: TripState, config) -> dict:
        return await rank_items(state, agents, config["configurable"].get("user_id", "demo-user"))
    return rank


async def rank_items(state: TripState, agents, user_id: str) -> dict:
    req = request_of(state)
    items, results = search_items(req), _latest(state)
    ctx = state.get("context") or {}
    hints = PreferenceHints.model_validate(ctx.get("hints") or {})
    rules = policy.PolicyRules.model_validate(ctx["policy"]) if ctx.get("policy") else None
    notes = list(ctx.get("notes") or [])
    ranked, relaxed, errors, reasons = {}, list(state.get("relaxations_applied", [])), [], {}
    for item in items:
        res = results.get(item.item_id, {})
        if "error" in res:
            errors.append(f"{item.item_id}: {res['error']}")
        offers = [offer_of(o) for o in res.get("offers", [])]
        if rules:  # policy before the user's constraints, preferences and price; never relaxed (RULES.md #16)
            offers, removed = (apply_policy_flights(offers, rules, policy.today()) if isinstance(item, FlightItem)
                               else apply_policy_hotels(offers, rules, item))
            notes += removed
        if isinstance(item, FlightItem):
            best = rank_flights(filter_flights(offers, item), req.sort_by)
            price = (lambda o: pricing.offer_price(o, req.passengers))
            status = pricing.budget_status(price(best[0]), item.budget)[0] if best else "unknown"
            # Airline preference is the only soft flight constraint: drop it only if that helps.
            if item.preferred_airlines and status != "within":
                alt = rank_flights(filter_flights(offers, item, use_airline_pref=False), req.sort_by)
                alt_ok = alt and pricing.budget_status(price(alt[0]), item.budget)[0] == "within"
                if alt_ok or (not best and alt):
                    best = alt
                    relaxed.append(f"{item.item_id}:drop_airline_preference")
            best = prefer_flights(best, hints, item)
        else:
            radius = state.get("radius_km", {}).get(item.item_id, RADII_KM[0])
            best = rank_hotels(filter_hotels(offers, item, radius_km=radius), req.sort_by)
            best = prefer_hotels(tie_break(best, res.get("prefer")), hints, item)
            ref = (ctx.get("like") or {}).get(item.item_id)
            if ref:  # "like my Goa trip": reference attributes + similarity (Preference Agent, COMPONENTS §2)
                out = await agents.call("rank_like", {"offers": [h.model_dump(mode="json") for h in best],
                                                      "reference": ref}, user_id=user_id)
                best = [offer_of(p["offer"]) for p in out["ranked"]]
                reasons.update({p["offer"]["offer_id"]: p["reason"] for p in out["ranked"]})
        ranked[item.item_id] = best
    report = pricing.BudgetReport.model_validate(await agents.call("check_budgets", {  # Price Agent
        "items": [i.model_dump(mode="json") for i in items],
        "ranked": {k: [o.model_dump(mode="json") for o in v] for k, v in ranked.items()},
        "total_budget": req.total_budget.model_dump() if req.total_budget else None, "passengers": req.passengers}))
    def dump(o):
        d = o.model_dump(mode="json")
        return {**d, "reason": reasons[o.offer_id]} if o.offer_id in reasons else d
    return {"ranked": {k: [dump(o) for o in v] for k, v in ranked.items()},
            "budget_report": report.model_dump(mode="json"), "relaxations_applied": list(dict.fromkeys(relaxed)),
            "errors": errors, "policy_notes": list(dict.fromkeys(notes))}


def _relaxable(state: TripState) -> list[str]:
    """Hotel items with offers outside the current radius but none inside it."""
    results = _latest(state)
    return [i.item_id for i in search_items(request_of(state))
            if not isinstance(i, FlightItem) and not state["ranked"].get(i.item_id)
            and results.get(i.item_id, {}).get("offers")
            and state.get("radius_km", {}).get(i.item_id, RADII_KM[0]) < RADII_KM[-1]]


def after_rank(state: TripState) -> str:
    if _relaxable(state) and state.get("retry_count", 0) < MAX_RELAX_ROUNDS:
        return "relax"
    fare = request_of(state).request_type == "fare_question"  # a date with no flights is part of the answer
    if (not any(state["ranked"].values())) if fare else any(not v for v in state["ranked"].values()):
        return "no_results"
    return "show_results" if request_of(state).request_type in {"search_flights", "search_hotels",
                                                                 "fare_question"} else "approval"


async def relax(state: TripState) -> dict:
    radius = dict(state.get("radius_km", {}))
    notes = list(state.get("relaxations_applied", []))
    for item_id in _relaxable(state):
        current = radius.get(item_id, RADII_KM[0])
        radius[item_id] = next(r for r in RADII_KM if r > current)
        notes.append(f"{item_id}:radius_{radius[item_id]}km")
    return {"radius_km": radius, "retry_count": state.get("retry_count", 0) + 1, "relaxations_applied": notes}


async def no_results(state: TripState) -> dict:
    empty = [k for k, v in state["ranked"].items() if not v]
    if state.get("errors") and all(any(e.startswith(k) for e in state["errors"]) for k in empty):
        return done(state, "Sorry, search is not responding right now. Please try again in a minute.",
                    "search_failed")
    labels = ", ".join("flights" if k.startswith("leg") else "hotels" for k in empty)
    return done(state, f"I couldn't find {labels} matching all your requirements. Could you relax something "
                       f"(time of day, stops, star rating or area)?{_policy_text(state)}", "no_results")


def _policy_text(state: TripState) -> str:
    notes = state.get("policy_notes") or []
    return ("\n\nCompany travel policy:\n" + "\n".join(f"- {n}" for n in notes)) if notes else ""


def _results_text(state: TripState) -> str:
    req = request_of(state)
    ranked = {k: [offer_of(o) for o in v] for k, v in state["ranked"].items()}
    if req.request_type == "fare_question":
        lines = []
        for item in search_items(req):
            best = ranked.get(item.item_id)
            lines.append(f"- {item.depart_date:%a %d %b}: {offer_line(best[0]) if best else 'no matching flights'}")
        best_per_day = [v[0] for v in ranked.values() if v]
        low = min((o.price.amount_minor for o in best_per_day), default=None)
        days = [f"{o.departs_at:%a %d %b}" for o in sorted(best_per_day, key=lambda o: o.departs_at)
                if o.price.amount_minor == low]
        tail = ""
        if days and len(days) == len(best_per_day) > 1:
            tail = f"\n\nSame lowest fare on every date: {best_per_day[0].price.display()}."
        elif days:
            tail = f"\n\nCheapest: {' and '.join(days)} at {best_per_day[0].price.model_copy(update={'amount_minor': low}).display()}."
        return "Cheapest matching flight per date:\n\n" + "\n".join(lines) + tail
    sections = []
    for item in req.items:
        offers = ranked.get(item.item_id, [])[:MAX_OPTIONS]
        lines = [f"{n}. {offer_line(o)}" + (f" ({x})" if isinstance(o, FlightOffer) and (x := flight_extras(o)) else "")
                 for n, o in enumerate(offers, 1)]
        usual = usual_price_line(offers)
        sections.append(f"**{item_label(item)}**\n\n" + (f"{usual}\n\n" if usual else "") + "\n".join(lines))
    return "Here are the best options:\n\n" + "\n\n".join(sections)


async def show_results(state: TripState) -> dict:
    return done(state, _results_text(state) + _policy_text(state), "results_shown")

