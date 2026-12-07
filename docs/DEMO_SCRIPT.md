# TripMate demo script

For each part of the interview question: what to show, the click path (≤ 2 minutes each), and the talking points
with the files that prove them. Setup before the interview: stack running (README §3), signed in as an admin
(Alice, `alice@tripmate.test`, in `ADMIN_EMAILS`), a second tab on `/admin`, Langfuse open. Fixtures cover
BOM → DEL on 14–16 Dec 2026 and hotels near DEL airport; use those dates.

## Part 1: Architecture

**Show:** `curl localhost:8765/health`, one agent card (`docker compose exec api python -c "import urllib.request;
print(urllib.request.urlopen('http://flight-agent:8803/.well-known/agent-card.json').read().decode())"`), then
[ARCHITECTURE.md](../ARCHITECTURE.md) diagram and [tripmate/orchestrator/graph.py](../tripmate/orchestrator/graph.py).

- **Agents, not functions:** each one owns a provider, a data store, or a trust boundary, has its own card, scopes
  and deployment. Booking (ledger + payments), Flight (SerpApi), Hotel (another framework, Google ADK), Price
  (money arithmetic), Policy (RAG over the policy), Preference (vector memory), Notification (events + email).
  The orchestrator is the LangGraph graph.
- **State:** [state.py](../tripmate/orchestrator/state.py): request, ranked offers per item, selected, approved
  total, booking key, payment, booking refs, compensation, retry count, radius, trace context, owner.
- **Parallel:** one search per trip item (flight + hotel) fan out with `Send`; everything from approval on is sequential.
- **Conditional edges:** after the router (type → flow), after search (results / relax / none), after approval
  (approve / cancel / invalid pick), after reprice (unchanged → pay, changed → back to approval), after booking
  (all booked / partial failure → ask → compensate).

## Part 2: Component questions

| Question | Show | Where |
|---|---|---|
| Human approval before payment | Book the example trip → approval card, then payment card | `interrupt()` in [approve.py](../tripmate/orchestrator/nodes/approve.py), [pay.py](../tripmate/orchestrator/nodes/pay.py); Postgres checkpointer |
| Resume after a crash | `uv run python scripts/crash_drill.py --drill after_capture --runs 1` (kill -9 after capture → booked once) | [sweeper.py](../tripmate/orchestrator/sweeper.py), `docs/test-results/crash-drills.json` |
| No infinite loop | Hotel search far from anything → relaxes radius twice, then stops | `retry_count` ≤ 2 in [search.py](../tripmate/orchestrator/nodes/search.py), `recursion_limit=25` |
| Vector DB / "like my Goa trip" | Preferences tab; ask "a hotel like my Delhi trip" | pgvector + Gemini embeddings (768); metadata filter by city first, then stars/price window, top-k by similarity ([preference_agent](../tripmate/agents/preference_agent)) |
| Why not a vector DB for prices | — | Prices change by the minute: always live search + reprice before money moves |
| LLM yes / no | — | LLM only parses the message and answers policy questions; every price, total, comparison and reply with an id is code ([price_agent](../tripmate/agents/price_agent), [common.py](../tripmate/orchestrator/nodes/common.py)) |
| Structured JSON | — | Strict JSON schema + Pydantic validation ([llm.py](../tripmate/shared/llm.py), [router.py](../tripmate/orchestrator/router.py)) |
| Rate limits, cost, hallucinated numbers | `/admin` metrics: `llm_calls_total{outcome}` | Redis budget per provider → Gemini fallback; flight numbers/refs/prices only from state (tested on every conversation reply); policy answers' numbers checked against sources, regenerated, then quoted |
| Communication choices | — | Graph state inside a request; A2A (HTTP + JSON-RPC) agent to agent; Redis Stream + outbox for events; no Kafka at this scale |
| Flight ↔ Price schema | — | `FlightOffer`, `Money` (integer paise) in [schemas.py](../tripmate/shared/schemas.py) |
| Idempotent retries | — | Booking key = hash(thread, turn, picks); one payment order per key; refund keys; creates never auto-retried |
| Third-party APIs | `/admin` → breaker states | SerpApi (cache, coalescing, 1 rps, breaker), simulated Razorpay-style gateway, Resend, Langfuse ([resilience.py](../tripmate/shared/resilience.py)) |
| Keys and card data | — | Keys only in env; checkout collects method + outcome only; the LLM never sees payment data; HMAC-verified payments and webhooks |
| Agent Card + discovery | the card from Part 1 | Orchestrator reads `AGENT_CARD_URLS` cards and routes by skill id ([a2a_client.py](../tripmate/shared/a2a_client.py)) |
| Other framework | — | Hotel Agent is Google ADK exposed with `to_a2a` ([hotel_agent](../tripmate/agents/hotel_agent)) |
| Task lifecycle incl. input-required | `/admin` → arm **Hotel Agent asks a question** → search hotels → the agent asks breakfast vs rating → answer | ADK long-running tool = A2A `input-required`; reply continues the same task |
| A2A vs MCP | — | A2A: agent ↔ agent with their own reasoning and lifecycle. MCP: an agent ↔ its tools/data |
| Agent auth | — | Orchestrator-signed JWT per call: `aud` = agent, `scope` = skill, `sub` = user, ≤ 5 min; checked before any work ([agent_auth.py](../tripmate/shared/agent_auth.py)); production = OAuth2 client credentials + mTLS |

## Part 3: Scenarios (all from the demo panel, each < 2 min)

Each switch is armed **for you only**, fires on your next matching call, and is audited (panel → audit list).

1. **Price changed.** Arm *Price changes before payment* → book the example trip → approve → the re-check finds
   it ₹680 higher and shows the approval card again with the new price. Point: money never moves on a stale price
   (`reprice` in approve.py, `reprice_increase_total`).
2. **Partial failure.** Arm *Hotel booking fails after the flight* → book flight + hotel → pay → "flight booked,
   hotel failed: keep the flight or cancel everything?" → *Cancel everything* → flight cancelled, full refund. (Approve the 2nd hotel instead and the card also offers the cheaper ranked hotel: *Book it* → difference refunded, replacement booked.) Point:
   saga with ask-before-undo, every step idempotent ([book.py](../tripmate/orchestrator/nodes/book.py)).
3. **Agent conflict.** Arm *Cheaper non-policy airline appears* → search the flight → a cheaper Akasa (QP) offer is
   removed with "not an approved airline (Travel Policy §2.1)". Point: policy > constraints > preferences > price,
   applied in code before ranking.
4. **Prompt injection.** Arm *Prompt injection in a hotel description* → search hotels → nothing changes and the
   description is gone; `injection_flagged_total` goes up. Point: provider text is data (flagged, cut, escaped, never
   in a system prompt), and nothing books without your approval. Evidence: red-team suite, 47 offline + 12 live
   cases, 0 unapproved bookings (`tests/redteam/`, `docs/test-results/redteam-live.xml`).
5. **Scale.** Arm *Search provider times out* → 5 searches time out → the 6th answers "search is down" instantly
   (circuit open, for you only) → recovers after 30 s. Then [LOAD_TEST.md](LOAD_TEST.md): first limit is one CPU
   core per API process; a profile-driven fix gave +30%; 4 workers give ~21 bookings/s; next limit is Postgres
   connections → PgBouncer; real-world limit is the LLM rate limit.
6. **Observability.** Open the trace of the booking you just made in Langfuse: one trace across the approval and
   payment pauses, with `agent.<name>.<skill>` spans for every A2A call; JSON logs carry the same `trace_id`; the
   panel shows live metrics and breaker states. PII is masked in traces and logs.

## Part 4: Coding task

The question's Part 4 text is missing from `TripMate_Interview_Question.md`; nothing is prepared for it.
