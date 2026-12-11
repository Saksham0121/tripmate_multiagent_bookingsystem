"""P4.6 load generator: N concurrent virtual users drive real AG-UI runs against the Python API (load profile).

Start the API with PROVIDER_MODE=fixtures (see docs/LOAD_TEST.md), then:
    uv run python scripts/load_test.py --users 50 --scenario package
Each user: search = 1 run; package = search+approval card → approve → demo checkout → pay → booked (3 runs + 1
checkout). Records latency per step, errors by kind, throughput, and samples Postgres connections while running.
Writes docs/test-results/load-<scenario>-<users>.json. Calls the API directly with the internal token (what the
Next.js server does after its session check); Better Auth sign-up and the browser are not part of the run.
"""

import argparse
import asyncio
import json
import os
import statistics
import time
import uuid
from collections import Counter, defaultdict
from pathlib import Path

import httpx
import psycopg

from tripmate.shared.auth import issue_identity

ROOT = Path(__file__).resolve().parents[1]


def pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    xs = sorted(xs)
    return round(xs[min(len(xs) - 1, round(p / 100 * (len(xs) - 1)))], 1)


class User:
    def __init__(self, base: str, token: str, http: httpx.AsyncClient, stats):
        self.id, self.thread = f"load-{uuid.uuid4().hex[:10]}", f"load-{uuid.uuid4()}"
        self.base, self.http, self.stats = base, http, stats
        self.token = token

    @property
    def headers(self) -> dict:  # signed per request, like the web server does (tokens live 60 s)
        return {"authorization": f"Bearer {issue_identity(self.id, f'{self.id}@load.test', secret=self.token)}",
                "content-type": "application/json"}

    async def _timed(self, step: str, coro):
        t0 = time.perf_counter()
        try:
            out = await coro
            self.stats["lat"][step].append((time.perf_counter() - t0) * 1000)
            return out
        except Exception as e:  # a load test records failures, it does not stop on them
            self.stats["errors"][f"{step}:{type(e).__name__}:{str(e)[:60]}"] += 1
            raise

    async def run(self, messages=None, resume=None) -> dict:
        body = {"threadId": self.thread, "runId": str(uuid.uuid4()), "state": {}, "tools": [], "context": [],
                "forwardedProps": {"command": {"resume": resume}} if resume is not None else {},
                "messages": messages or []}
        r = await self.http.post(f"{self.base}/agent", json=body, headers=self.headers)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
        if any(e["type"] == "RUN_ERROR" for e in events):
            raise RuntimeError("RUN_ERROR")
        done = next(e for e in events if e["type"] == "RUN_FINISHED")
        state = next((e["snapshot"] for e in reversed(events) if e["type"] == "STATE_SNAPSHOT"), {})
        outcome = done.get("outcome") or {}
        card = outcome["interrupts"][0]["metadata"]["langgraph"]["raw"] if outcome.get("type") == "interrupt" else None
        return {"card": card, "status": state.get("status")}

    async def search(self):
        out = await self._timed("search", self.run([{"id": "m1", "role": "user", "content": "show flights"}]))
        if out["status"] != "results_shown":
            raise RuntimeError(f"search ended {out['status']}")

    async def package(self):
        out = await self._timed("search+card", self.run([{"id": "m1", "role": "user", "content": "book a trip"}]))
        card = out["card"]
        if not card or card["type"] != "approve_trip":
            raise RuntimeError(f"no approval card ({out['status']})")
        picks = {i["item_id"]: i["options"][0]["offer_id"] for i in card["items"]}
        pay = (await self._timed("approve", self.run(resume={"action": "approve", "selections": picks})))["card"]
        if not pay or pay["type"] != "payment":
            raise RuntimeError("no payment card")
        r = await self._timed("checkout", self.http.post(
            f"{self.base}/sandbox-pay/checkout", headers=self.headers,
            json={"order_id": pay["order_id"], "method": "upi", "outcome": "success"}))
        if r.status_code != 200:
            raise RuntimeError(f"checkout HTTP {r.status_code}")
        out = await self._timed("pay+book", self.run(resume=r.json()))
        if out["status"] != "booked":
            raise RuntimeError(f"booking ended {out['status']}")


async def sample_db(dsn: str, stop: asyncio.Event, into: list[int]) -> None:
    async with await psycopg.AsyncConnection.connect(dsn, autocommit=True) as conn:
        while not stop.is_set():
            row = await (await conn.execute(
                "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()")).fetchone()
            into.append(row[0])
            await asyncio.sleep(0.5)


async def main(args) -> None:
    stats = {"lat": defaultdict(list), "errors": Counter()}
    ok, pg = Counter(), []
    stop = asyncio.Event()
    sampler = asyncio.create_task(sample_db(args.dsn, stop, pg))
    limits = httpx.Limits(max_connections=args.users, max_keepalive_connections=args.users)
    async with httpx.AsyncClient(timeout=args.timeout, limits=limits) as http:
        users = [User(args.base, args.token, http, stats) for _ in range(args.users)]

        async def one(u: User, delay: float):
            await asyncio.sleep(delay)
            t0 = time.perf_counter()
            try:
                await getattr(u, args.scenario)()
                ok["done"] += 1
                stats["lat"]["scenario_total"].append((time.perf_counter() - t0) * 1000)
            except Exception:  # noqa: BLE001 - already counted
                ok["failed"] += 1
        t0 = time.perf_counter()
        await asyncio.gather(*(one(u, i * args.ramp / args.users) for i, u in enumerate(users)))
        wall = time.perf_counter() - t0
    stop.set()
    await sampler
    report = {
        "scenario": args.scenario, "users": args.users, "ramp_s": args.ramp, "wall_s": round(wall, 1),
        "completed": ok["done"], "failed": ok["failed"],
        "scenarios_per_s": round(ok["done"] / wall, 2) if wall else None,
        "latency_ms": {step: {"n": len(xs), "p50": pct(xs, 50), "p95": pct(xs, 95), "p99": pct(xs, 99),
                              "max": round(max(xs), 1), "mean": round(statistics.fmean(xs), 1)}
                       for step, xs in stats["lat"].items()},
        "errors": dict(stats["errors"].most_common(10)),
        "postgres_connections": {"max": max(pg, default=None), "samples": len(pg)},
    }
    out = ROOT / f"docs/test-results/load-{args.scenario}-{args.users}.json"
    out.write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://localhost:8775")
    ap.add_argument("--users", type=int, default=50)
    ap.add_argument("--ramp", type=float, default=5.0, help="seconds over which users start")
    ap.add_argument("--scenario", choices=["search", "package"], default="package")
    ap.add_argument("--timeout", type=float, default=120)
    ap.add_argument("--token", default=os.environ.get("LOAD_TOKEN", "load-internal-token-0123456789abcdef0123"))
    ap.add_argument("--dsn", default="postgresql://tripmate:tripmate@localhost:55432/tripmate_test")
    asyncio.run(main(ap.parse_args()))
