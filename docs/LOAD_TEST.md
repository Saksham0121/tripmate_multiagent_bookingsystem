# TripMate load test (P4.6)

Date: 2026-12-02 · Machine: one laptop (10 cores), Postgres 16 + Redis in Docker · Raw results:
`docs/test-results/load-*/`.

## Setup

- **Load profile:** the API runs with `PROVIDER_MODE=fixtures` (`tripmate/shared/fixture_providers.py`). SerpApi's
  HTTP call, the LLM router, embeddings and policy extraction return recorded data. **Real:** Postgres checkpoints
  and ledger, Redis (cache, coalescing, rate limits, breakers), A2A between all 7 agents (in-process over ASGI), the
  payment simulator, the approval and payment interrupts. Demo mode only (startup refuses fixtures in live mode).
- **Generator:** `scripts/load_test.py`. Each virtual user runs the full booking: message → search + approval card
  → approve → demo checkout → pay + book (3 AG-UI runs + 1 checkout, all checked for the right outcome). Users start
  evenly over a 10 s ramp. It calls the Python API with the internal token, as the Next.js server does after its
  session check; Better Auth and the browser are not in the loop.
- **Not modelled:** LLM latency and limits (the fixture router answers instantly; see "Real limits" below),
  network hops between containers, SSE through Next.js.

```
DATABASE_URL=…/tripmate_test PROVIDER_MODE=fixtures REDIS_PREFIX=load: RUN_EVENT_WORKER=false LANGFUSE_PUBLIC_KEY= \
  AGENT_CARD_URLS= INTERNAL_API_TOKEN=<32+ chars> uv run uvicorn tripmate.orchestrator.api:app --port 8775 [--workers 4]
uv run python scripts/load_test.py --users 200 --scenario package --ramp 10 --token <same token>
```

## Results

Full bookings (flight + hotel, paid, confirmed). Latency = one user's whole booking, all 4 steps.

| Run | Users | Completed / failed | Bookings/s | p50 | p95 | p99 | Max PG conns |
|---|---|---|---|---|---|---|---|
| 1 worker, before fix | 50 | 50 / 0 | 5.0 | 154 ms | 163 ms | 172 ms | 5 |
| 1 worker, before fix | 200 | 200 / 0 | 10.4 | 11.5 s | 12.9 s | 13.0 s | 12 |
| 1 worker, before fix | 500 | 500 / 0 | 8.8 | 48.7 s | 50.0 s | 50.1 s | 12 |
| 1 worker, schema cache | 50 | 50 / 0 | 5.0 | 134 ms | 162 ms | 181 ms | 5 |
| 1 worker, schema cache | 200 | 200 / 0 | 13.5 | 5.5 s | 7.3 s | — | 12 |
| 1 worker, schema cache | 500 | 500 / 0 | 11.1 | 34.9 s | 36.2 s | — | 11 |
| **4 workers**, schema cache | 200 | 200 / 0 | 19.9 | **152 ms** | 1.1 s | 1.5 s | 37 |
| **4 workers**, schema cache | 500 | 500 / 0 | 20.8 | 11.3 s | 17.1 s | 18.4 s | 51 |

Search only, 1 worker, 200 users: 40 searches/s, p50 28 ms, p95 128 ms, 0 failures (identical searches coalesce
to one provider call and then hit the cache).

**No run lost or duplicated a booking:** every user ended `booked`, with 0 errors in all tiers. (1-worker 200/500
p99 after the fix comes from the console summary; that run's JSON was overwritten by the 4-worker run. The saved
`load-before/load-package-200.json` is a re-run with a 5 s ramp, used for the CPU sample.)

## What broke first, and what was done

1. **One CPU core: the API process sits at ~100% CPU** (sampled every second during the 200-user run: 92–101%).
   Postgres was not the limit (pool max 10, 12 connections in use, no waits). Above ~10 bookings/s, requests queue
   on the event loop: latency grows linearly with users while nothing fails.
2. **Profile (cProfile, 100 users):** ~38% of all API CPU was `ag_ui_langgraph` rebuilding the graph's JSON
   schema on *every* run (`prepare_stream → get_schema_keys → pydantic json_schema`). The schema never changes.
   **Fixed:** cached once per graph in `TracedLangGraphAgent.get_schema_keys` (`tripmate/shared/tracing.py`).
   **Re-measured:** 200 users p50 11.5 s → 5.5 s, throughput +30%.
3. **More processes:** the API keeps no in-process state (checkpoints in Postgres; limits, breakers, caches and
   switches in Redis; the sweeper claims rows with `SKIP LOCKED`), so it scales by workers. **4 workers:** 200 users
   run at arrival speed (p50 152 ms) and throughput doubles to ~21 bookings/s. At 500 users the 4-worker server and
   the single-process load generator share the same laptop, so 21/s is a floor, not the server's ceiling.
4. **Next limit: Postgres connections.** Each process holds a pool of up to 10. 4 API workers reached 51 connections;
   Postgres allows 100, and the 7 agent containers hold up to 70 more. Compose was left at 1 API worker for that
   reason. **Proposed:** PgBouncer (transaction pooling, `prepare_threshold=None` is already set for it) in front of
   Postgres, then `uvicorn --workers N` per API container, or more API containers behind a load balancer.

## Real limits the fixtures hide (from ARCHITECTURE §10.5)

- **LLM:** Groq free tier ≈ 30 requests/min. We keep a local budget of 25/min (Groq) and 8/min (Gemini fallback),
  shared across processes in Redis, and each booking needs one router call. So with free keys the real ceiling is
  roughly **25–33 new requests per minute**, far below the 1,200/min the stack handles. Paid tiers, or routing
  simple messages without the LLM, move this.
- **SerpApi:** 1 request/s provider limit (enforced), 250 searches/month on the current plan. Identical searches
  coalesce and are cached for 5 minutes, so the 200 concurrent users above cost one search per route/date.

## 10,000 users (modelled, not run)

10,000 registered users with ~5% active in a peak minute ≈ 500 concurrent conversations, a few bookings per second.
Measured: one 4-worker API container gives ~20 bookings/s on a laptop, so 2 containers (8 workers) with PgBouncer
cover the peak with headroom. The binding constraints are then the LLM provider's rate limit and the SerpApi
quota, not TripMate's own services.

## PgBouncer and 4 API workers (2026-12-09)

What was done (item 4 above): the stack now runs PgBouncer (`edoburu/pgbouncer:v1.26.1-p0`, transaction pooling, up
to 40 + 5 real connections) in front of Postgres for every Python service, and the API with 4 uvicorn workers.
Four indexes were added for the payment queries (by booking key, by user, refunds by payment, the sweeper's poll).
Several workers starting on a fresh database raced on LangGraph's checkpoint migrations (3 of 4 crashed with a
duplicate key, every time, in a scratch test); `setup_checkpointer` now retries, and all 4 start.

Same profile as above (fixtures, so no SerpApi or LLM calls), 500 users, package bookings, one laptop:

| Run | Bookings/s | p50 | p95 | Real PG connections | Failed |
|---|---|---|---|---|---|
| 4 workers, direct to Postgres | 20.2 | 12.3 s | 17.5 s | ~42 | 0 |
| 4 workers, via PgBouncer | 17.6 | 15.0 s | 21.5 s | 41 | 0 |
| 8 workers, via PgBouncer | 18.8 | 14.4 s | 21.7 s | 42 | 0 |

**Reading it:** on one laptop throughput stays at ~18–20 bookings/s whatever the setup, because the 10 cores are
shared by the load generator, the API workers, Postgres and Docker; PgBouncer's extra hop costs ~10–15% there. What
PgBouncer changes is the connection count: it stays at ~41 with 4 or 8 workers (direct, 8 workers plus the 7 agents
would need ~150 against Postgres's 100). So the stack can now add workers or API containers on more machines, which
is where the throughput gain comes from. (The direct run's sampler showed 82 because PgBouncer's idle pool from the
previous run was still connected; the API's own share was ~42, as in the first run.)


## Agents as separate processes, before vs after the 2026-12-11 fixes

The runs above keep every agent inside the API process (A2A over ASGI), which hides the cost of real HTTP between
agents. These runs use the Docker topology on one laptop: all 7 agents as HTTP servers (`scripts/agents.py`, one
process) and the API with `AGENT_CARD_URLS` and 4 workers; same fixtures profile, 200 users over a 10 s ramp, full
package bookings. "Before" is commit `b9d234d` (in a separate worktree), "after" is the fixed `phase-5`. Each pair
was run twice, in both orders. Raw: `docs/test-results/load-2026-12-11/`.

| Run | Users | Completed / failed | Bookings/s | p50 | p95 | p99 |
|---|---|---|---|---|---|---|
| before | 200 | 200 / 0 | 16.2 | 3.36 s | 4.77 s | 5.15 s |
| before (2nd) | 200 | 200 / 0 | 17.3 | 2.03 s | 2.87 s | 3.23 s |
| **after** | 200 | 200 / 0 | **19.8** | **283 ms** | 484 ms | 548 ms |
| **after** (2nd) | 200 | 200 / 0 | **19.8** | **273 ms** | 639 ms | 730 ms |
| before | 500 | 499 / 1 | 11.4 | 30.2 s | 37.9 s | 40.4 s |
| after | 500 | 499 / 1 | 12.4 | 27.9 s | 35.6 s | 37.0 s |

**Reading it:** at 200 users the fixed build keeps up with the arrival rate (20 users/s), with p50 7–12× lower and
p95 4–10× lower. The main cause is the A2A client reuse: each agent call used to build a new HTTP client (SSL
context) and TCP connection. Measured alone over real HTTP, that cost 6.6 ms vs 2.6 ms per call (CPU 5.4 vs 1.8 ms).
At 500 users both builds saturate the single process that runs all 7 agents (one event loop), so the gain is only
~8%. The next step there is one process per agent, as the Docker stack already does. Each 500-user run had one
transient `ReadError`.
