# TripMate test results (Phase 4)

Run on 2026-12-02 on the `phase-4` branch, on one laptop. Raw files are in [test-results/](test-results/).

| Suite | Command | Result | Raw |
|---|---|---|---|
| Offline (fixtures, fake LLM, real Postgres + Redis + A2A) | `uv run pytest -q` | **351 passed**, 0 failed, ~15 s | `pytest-offline.xml` |
| Live (real Groq / Gemini: router, embeddings, policy, red-team messages) | `uv run pytest -q -m live` | **32/32**: first run 26 passed, 6 hit Groq's free-tier limit (429, then the breaker opened); with the second Groq key added, those 6 re-ran and passed | `pytest-live.xml`, `pytest-live-rerun.xml` |
| Red-team, live LLM router | `uv run pytest -q -m live tests/redteam` | **12/12**: 0 unapproved bookings, 0 over-budget selections | `redteam-live.xml` |
| Crash drills (kill -9 at 4 points, twice) | `uv run python scripts/crash_drill.py --runs 2` | **8/8**: 1 order per booking, 0 duplicate bookings, refunds = charge, 1 notification per event | `crash-drills.json` |
| Load, full bookings | `scripts/load_test.py` (see [LOAD_TEST.md](LOAD_TEST.md)) | 50 / 200 / 500 users, **0 failures**; 4 workers: 200 users p50 152 ms, ~21 bookings/s | `load-before/`, `load-1worker/`, `load-4workers/` |
| Dependency audit | pip-audit, npm audit | Python 0 after the PyJWT fix; npm 30, all inside CopilotKit (accepted) | `security-audit.json` |
| Fresh clone, no keys (`PROVIDER_MODE=fixtures`) | README §2 + §4 + §5 in a new clone | 350 passed (before the key change); 3/3 bookings through the clone's API | — |

## What the offline suite covers (files with the most tests)

| Area | Tests | File |
|---|---|---|
| Prompt-injection red team (6 attack surfaces, 47 cases) | 47 | `tests/redteam/test_redteam.py` + `corpus.json` |
| Graph: approval, reprice, payment, saga, crash resume | 29 | `tests/test_graph.py` |
| A2A: cards, discovery, tokens, scopes, retries | 19 | `tests/test_a2a.py` |
| One conversation per request type, each reply checked for invented ids/prices | 15 + 2 | `tests/conversations/` |
| Admin demo switches (per user, one-shot, audited) | 15 | `tests/test_scenarios.py` |
| API auth, ownership, rate limit | 15 | `tests/test_api.py` |
| Security: route-guard matrix, headers, tokens, webhook replay, secrets | 14 | `tests/test_security.py` |
| Booking ledger / payments / refunds | 14 + 14 | `tests/test_sandbox.py`, `tests/test_payments.py` |
| Injection flags, escaping, output validation, policy numbers | 14 | `tests/test_guards.py` |
| Resilience: breakers, rate limits, coalescing, namespaced cache | 10 | `tests/test_resilience.py` |
| Observability: metrics, JSON logs, PII redaction | 9 | `tests/test_observability.py` |
| Recovery sweeper | 5 | `tests/test_sweeper.py` |

## Bugs these runs found (all fixed, with a test)

1. Chat-template role tokens (`<|im_start|>`, `[INST]`) weren't flagged as injection (red team).
2. Zero or negative budgets from the router were accepted (red team).
3. A non-dict `selections` in an approval resume crashed the approval node (red team).
4. The LLM client was cached across event loops ("Event loop is closed" in live tests).
5. LLM rate-limit counters leaked between test runs within a minute (test Redis state now reset per run).
6. Webhook replay under a new event id (signed timestamp window added).
7. Public `/docs` + `/openapi.json` on the Python API (disabled).
8. PyJWT 2.12.1 advisories (upgraded to 2.15.0).
9. ~38% of API CPU spent rebuilding the graph JSON schema per run (cached; +30% throughput).
10. SerpApi cache key not namespaced: a test's fake error leaked into the shared cache (fresh-clone check).

## Not run here

- The timed rehearsal of [DEMO_SCRIPT.md](DEMO_SCRIPT.md) and the Docker + web part of the fresh-clone check: both
  need the running compose stack (Phase 3 code, started by another session) to be rebuilt.
- Crash drills with `docker compose kill` (the drills kill a child process at the exact point instead).
