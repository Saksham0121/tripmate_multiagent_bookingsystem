"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

type Scenario = { id: string; title: string; part3: string; you_will_see: string; shots: number; armed: number };
type Hist = { count: number; p50: number; p95: number };
type Metrics = { counters: Record<string, number>; histograms: Record<string, Hist>; breakers: Record<string, string> };
type Audit = { user_hash: string; scenario: string; action: string; at: string };

async function get<T>(path: string): Promise<T> {
  const res = await fetch(`/api/admin/${path}`, { cache: "no-store" });
  if (!res.ok) throw new Error(`${path}: ${res.status}`);
  return res.json();
}

export function AdminPanel() {
  const [scenarios, setScenarios] = useState<Scenario[]>([]);
  const [metrics, setMetrics] = useState<Metrics | null>(null);
  const [audit, setAudit] = useState<Audit[]>([]);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    try {
      const [s, m, a] = await Promise.all([
        get<{ scenarios: Scenario[] }>("scenarios"),
        get<Metrics>("metrics"),
        get<Audit[]>("audit"),
      ]);
      setScenarios(s.scenarios);
      setMetrics(m);
      setAudit(a);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "could not load");
    }
  }, []);

  useEffect(() => {
    // Fetch on mount, then poll; the promise resolves outside the effect body, so no cascading render.
    const first = setTimeout(refresh, 0);
    const timer = setInterval(refresh, 5000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [refresh]);

  async function toggle(s: Scenario) {
    await fetch(`/api/admin/scenarios/${s.id}`, {
      method: "POST",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ action: s.armed ? "disarm" : "arm" }),
    });
    refresh();
  }

  const card = "rounded-xl border border-zinc-200 bg-white p-4 dark:border-zinc-800 dark:bg-zinc-900";
  return (
    <main className="min-h-dvh bg-zinc-50 px-4 py-6 text-zinc-900 dark:bg-zinc-950 dark:text-zinc-100">
      <div className="mx-auto max-w-5xl space-y-6">
        <header className="flex flex-wrap items-baseline justify-between gap-2">
          <div>
            <h1 className="text-xl font-semibold">TripMate demo panel</h1>
            <p className="text-sm text-zinc-600 dark:text-zinc-400">
              Arm a scenario, then do the action in the chat. Switches affect only your own account, fire once and
              expire after 10 minutes. Demo mode only.
            </p>
          </div>
          <Link href="/" className="text-sm text-blue-700 hover:underline dark:text-blue-400">
            ← Back to chat
          </Link>
        </header>
        {error && (
          <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-800">
            {error}
          </p>
        )}

        <section aria-labelledby="sc" className="grid gap-3 sm:grid-cols-2">
          <h2 id="sc" className="sr-only">
            Scenarios
          </h2>
          {scenarios.map((s) => (
            <article key={s.id} className={card}>
              <p className="text-xs font-medium uppercase tracking-wide text-zinc-500">{s.part3}</p>
              <h3 className="mt-1 font-semibold">{s.title}</h3>
              <p className="mt-1 text-sm text-zinc-600 dark:text-zinc-400">{s.you_will_see}</p>
              <div className="mt-3 flex items-center justify-between">
                <span className="text-sm">{s.armed ? `Armed · ${s.armed} left` : "Off"}</span>
                <button
                  type="button"
                  onClick={() => toggle(s)}
                  aria-pressed={s.armed > 0}
                  className={`rounded-lg px-3 py-1.5 text-sm font-medium ${
                    s.armed
                      ? "border border-zinc-300 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
                      : "bg-blue-600 text-white hover:bg-blue-700"
                  }`}
                >
                  {s.armed ? "Disarm" : "Arm"}
                </button>
              </div>
            </article>
          ))}
        </section>

        <section aria-labelledby="mt" className={card}>
          <h2 id="mt" className="mb-3 font-semibold">
            Live metrics
          </h2>
          {metrics && (
            <div className="grid gap-4 text-sm sm:grid-cols-3">
              <div>
                <h3 className="mb-1 font-medium">Circuit breakers</h3>
                <ul>
                  {Object.entries(metrics.breakers).map(([n, s]) => (
                    <li key={n}>
                      {n}: <strong className={s === "closed" ? "text-green-700" : "text-red-700"}>{s}</strong>
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h3 className="mb-1 font-medium">Counters</h3>
                <ul className="font-mono text-xs">
                  {Object.entries(metrics.counters).map(([n, v]) => (
                    <li key={n}>
                      {n} = {v}
                    </li>
                  ))}
                </ul>
              </div>
              <div>
                <h3 className="mb-1 font-medium">Latency (ms, bucketed)</h3>
                <ul className="font-mono text-xs">
                  {Object.entries(metrics.histograms).map(([n, h]) => (
                    <li key={n}>
                      {n}: n={h.count} p50≤{h.p50} p95≤{h.p95}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
        </section>

        <section aria-labelledby="au" className={card}>
          <h2 id="au" className="mb-2 font-semibold">
            Recent switch changes (audit)
          </h2>
          <ul className="text-sm">
            {audit.map((a) => (
              <li key={`${a.at}-${a.scenario}`}>
                {new Date(a.at).toLocaleTimeString()} · {a.action} {a.scenario} · user {a.user_hash}
              </li>
            ))}
          </ul>
        </section>
      </div>
    </main>
  );
}
