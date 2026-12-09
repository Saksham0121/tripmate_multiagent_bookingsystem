# TripMate runbook

## Services and ports

| Service | Port | Health / card |
|---|---|---|
| web (Next.js + Better Auth + CopilotKit) | 3007 | `GET /login` |
| api (orchestrator, LangGraph over AG-UI) | 8765 | `GET /health` → `{"status":"ok","mode":"demo"}` |
| preference-agent | 8801 | `GET /.well-known/agent-card.json` |
| policy-agent | 8802 | 〃 |
| flight-agent | 8803 | 〃 |
| hotel-agent (Google ADK) | 8804 | 〃 |
| price-agent | 8805 | 〃 |
| booking-agent (bookings + payments ledger) | 8806 | 〃 |
| notification-agent (outbox relay + email consumer) | 8807 | 〃 |
| Postgres 16 + pgvector | 55432 | `pg_isready` |
| Redis 7 | 56379 | `redis-cli ping` |

`docker compose --profile stack ps` shows health; every service has a healthcheck and the API waits for all agents.

## Logs, metrics, traces

- **Logs** are JSON lines with `trace_id`, `thread_id`, `user_hash` (sha256 prefix, never the user id), `agent`.
  Emails, phone numbers, payment ids and signatures are redacted before they're written.
  `docker compose --profile stack logs -f api booking-agent`
- **Metrics:** `GET /admin/metrics` (admins; also on the demo panel): counters and latency histograms (p50/p95)
  shared across all processes through Redis, plus every circuit breaker's state. Key series: `bookings_total{kind,status}`,
  `compensations_total`, `reprice_increase_total`, `llm_calls_total{provider,outcome}`,
  `provider_latency_ms{provider}` / `provider_errors_total`, `a2a_call_ms{skill}`, `breaker_open_total`,
  `injection_flagged_total`, `llm_answer_rejected_total`, `notifications_failed_total`, `sweeper_total{outcome}`.
- **Traces:** Langfuse (`LANGFUSE_*`). One trace per request across the approval/payment pauses; agent spans are
  `agent.<name>.<skill>`. Prompts are masked for PII before they're sent.

## Recovery: the sweeper

Runs every 60 s inside the API (`RUN_SWEEPER=true`). It looks at payments that are **CAPTURED, older than 2 minutes,
and whose conversation hasn't finished**:
- stopped at payment / book / compensate → resumed (each step is idempotent: same booking keys, same refund keys);
- waiting for the user (approval card, "keep the flight or cancel all?") → left alone;
- 3 failed resumes → `sweeper: giving up on thread … needs a human` (ERROR log; `sweeper_total{outcome="gave_up"}`).

To fix a given-up thread: read the error, fix the cause, then `UPDATE payments SET sweep_attempts=0 WHERE thread_id='…'`;
the next pass retries. Drills proving this: `uv run python scripts/crash_drill.py --runs 2`
(results in `docs/test-results/crash-drills.json`: 8/8, zero duplicate bookings, charges or refunds).

**Ledger checks** (run against the `tripmate` DB any time):
```sql
SELECT booking_key, count(*) FROM payments GROUP BY 1 HAVING count(*) > 1;            -- must be empty
SELECT * FROM payments WHERE refunded_minor > amount_minor;                             -- must be empty
SELECT payment_id FROM refunds GROUP BY 1
  HAVING sum(amount_minor) <> (SELECT refunded_minor FROM payments p WHERE p.payment_id = refunds.payment_id);  -- empty
SELECT event_id, count(*) FROM notifications GROUP BY 1 HAVING count(*) > 1;           -- must be empty
```

## When a provider is down or out of quota

- **SerpApi:** after 5 failures in 60 s the breaker opens for 30 s and users get "search is down" immediately; one
  probe then closes it. Quota: 250/month, check serpapi.com. Searches are cached 5 min and coalesced.
- **Groq:** local budget 25 requests/min per key → the second key (`GROQ_API_KEY_2`, if set) → then Gemini (8/min). All down → the run ends with an error in the chat;
  nothing is searched or booked. Policy rules unreadable → "I can't check the travel policy right now, so I won't
  search yet" (fail closed).
- **Gemini embeddings:** preferences and "like my X trip" degrade (searches still work).
- **Resend:** the breaker opens; events stay unacked in the Redis stream and are retried every 30 s. In-app
  notifications are unaffected.
- Bookings and payments **never** sit behind a breaker; their failures go through the saga (ask, then compensate).

## Routine tasks

- **Rotate keys:** edit `.env` / `web/.env.local`, then `docker compose --profile stack up -d` (recreates containers).
  Rotating `AGENT_JWT_SECRET` invalidates in-flight agent tokens (≤ 5 min lifetime, harmless).
  `BETTER_AUTH_SECRET` signs out every user. Rotate the keys that were pasted into chat before any public demo.
- **Re-record fixtures** (tests and the load profile use 14–16 Dec 2026; tests start failing after ~12 Dec 2026):
  `uv run python scripts/record_fixtures.py` (about 4 SerpApi searches), then `make test`.
- **Admins:** `ADMIN_EMAILS` in both `.env` and `web/.env.local`, comma-separated; restart api and web.
- **Demo switches** are per admin, one-shot, expire after 10 minutes, and are audited (`GET /admin/audit`).
  Disarm from the panel or wait. They don't exist in live mode.
- **Scaling the API:** it keeps no in-process state, so add uvicorn workers (`--workers` in docker-compose.yml, 4 by
  default) or API containers. Every Python service reaches Postgres through the `pgbouncer` service (transaction
  pooling, host port 56432), so real Postgres connections stay at most 45 however many processes connect. Keep it
  that way: no session-level `SET`, `LISTEN` or `pg_advisory_lock` in the code. See docs/LOAD_TEST.md.
