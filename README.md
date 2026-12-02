# TripMate: multi-agent travel booking assistant

Chat to search and book flights. **Demo mode:** real flight data, no real tickets, no real money.

Design: [ARCHITECTURE.md](ARCHITECTURE.md) · [COMPONENTS.md](COMPONENTS.md) · Plan: [DEVELOPMENT_PLAN.md](DEVELOPMENT_PLAN.md) · Rules: [RULES.md](RULES.md) · Status: [PROGRESS.md](PROGRESS.md)

## Run locally

Needs Docker, [uv](https://docs.astral.sh/uv/) and Node 20+.

```bash
cp .env.example .env          # then fill in GROQ_API_KEY, GEMINI_API_KEY, SERPAPI_API_KEY
make up                       # Postgres (55432) + Redis (56379)
uv sync && (cd web && npm install)
make api                      # backend on http://localhost:8765
make web                      # UI on http://localhost:3007
```

Try: *"Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000. I prefer IndiGo or Air India and no layovers."*

## Tests

```bash
make test                     # offline: fixtures + mocked LLM (needs `make up` for DB tests)
uv run pytest -m live         # real Groq/Gemini calls
```
