# TripMate: Non-Negotiable Rules

These apply to **every task, every phase, every coding session**. If a rule blocks something, stop and raise it. Don't work around it. A rule changes only when the project owner explicitly agrees, and the change is recorded in PROGRESS.md under *Decisions*.

---

## A. Scope and process

1. **The question file is the spec.** Everything in `TripMate_Interview_Question.md` must be covered, and all six mandatory components (LangGraph, Vector DB, LLM API, Communication, Third-party APIs, A2A) must be really used, not stubbed.
2. **Design first.** A change to architecture, stack or agent responsibilities goes into ARCHITECTURE.md / COMPONENTS.md **before** the code.
3. **Follow the phase plan.** Work on the current phase only. No features from later phases or outside the plan without agreement.
4. **Update PROGRESS.md at the end of every coding session**: what was done, tests run and results, decisions, blockers, next steps.
5. **A task is done only when its tests pass. A phase is done only when all of its exit criteria pass.** Never mark something done that wasn't run and verified.

## B. Money and booking safety

6. **Demo mode only, for now.** No real booking, no real money. Test keys only (`rzp_test_`, `duffel_test_`). The app must refuse to start in demo mode if a live-looking key is present. Every booking reference starts with `DEMO-`. (The UI's DEMO banner and "(demo)" labels were removed at the owner's request on 2026-12-02; the backend's demo-only guards are unchanged.)
7. **Money is integer paise (`amount_minor: int`) everywhere.** No floats for money, ever. Currency is always stored next to the amount.
8. **No money moves without explicit user approval** through the approval step (`interrupt()`), and **every price is re-checked (`reprice`) right before payment**. A higher price or an over-budget total goes back to the user. It is never accepted automatically.
9. **Every side effect is idempotent.** Payments, bookings, changes, cancellations and refunds use a deterministic idempotency key and a ledger row written **before** the provider call. Never blind-retry a create call after a timeout: look it up first.
10. **Card data never touches our servers, logs or the LLM.** Payments happen only in Razorpay Checkout. The backend verifies the payment signature and the webhook signature, and dedupes webhooks by event id.

## C. LLM usage

11. **The LLM never does arithmetic, comparisons, sorting or budget checks.** Code does.
12. **The LLM never creates identifiers** (flight numbers, PNRs, offer ids, prices). It may only reference ids that exist in state, and code checks every one.
13. **The LLM has no authority to book, pay, cancel or refund.** Only deterministic nodes in the Booking Agent can, and only for user-approved items.
14. **All LLM output that code uses is schema-enforced JSON validated with Pydantic.** No parsing of free text.
15. **Third-party text is untrusted data.** Hotel descriptions, reviews and other provider text are delimited, sanitized, never put in a system prompt, and rendered in the UI as plain text only.

## D. Decision precedence

16. **Company policy > user's explicit constraints > user preferences > price.** This order is enforced in code (`filter_and_rank`), never decided by an LLM or by agents voting.

## E. Security and data

17. **No secrets in code, git, prompts, state, logs or traces.** Use `.env` locally (git-ignored, with `.env.example` committed) and a secret manager in production.
18. **Every read and write of user data is filtered by `user_id`.** One user can never see another user's memories, trips or bookings.
19. **Least privilege per agent.** Only the Booking Agent holds payment and booking credentials. Agents authenticate to each other with short-lived, scoped tokens.
20. **PII is redacted in traces and logs.**

## F. Engineering

21. **Every external provider sits behind an adapter** that returns our Pydantic schemas. Agents and the LLM never see raw provider responses.
22. **Every external call has a timeout.** Retries only for safe, idempotent calls, with exponential backoff, jitter and `Retry-After`.
23. **Tests first for logic** (ranking, budget, money, idempotency, routing, saga). Tests never call real external APIs: use recorded fixtures. This also protects the 250 free SerpApi searches a month.
24. **Pin dependency versions.** No new dependency when the standard library or an existing one can do the job in a few lines.
25. **Loops are bounded.** Every retry or relaxation loop has a counter in state and a progress check, and the graph has a `recursion_limit`.
26. **Git hygiene.** Small commits with clear messages, one branch per phase (`phase-1`, …), never commit `.env` or keys.
27. **Keep it simple.** No abstraction, option or "for later" code nobody asked for. A shortcut with a known limit gets a comment: `shortcut: <limit>, <when to upgrade>`.
