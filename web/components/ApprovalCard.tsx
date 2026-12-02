"use client";

import { useState } from "react";

type Money = { amount_minor: number; currency: string };
export type FlightOffer = {
  offer_id: string;
  airline: string;
  airline_iata: string;
  flight_numbers: string[];
  departs_at: string;
  arrives_at: string;
  stops: number;
  duration_min: number;
  price: Money;
};
export type ApprovalPayload = {
  type: "approve_flight";
  mode: string;
  options: FlightOffer[];
  budget: Money | null;
  budget_status: "within" | "over" | "unknown";
  budget_gap: Money | null;
  relaxations_applied: string[];
  error: string | null;
};

// Display only: all money decisions are made server-side in integer paise.
export const inr = (m: Money) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: m.currency, maximumFractionDigits: 0 }).format(
    m.amount_minor / 100,
  );
const hhmm = (iso: string) => iso.slice(11, 16);
const dur = (min: number) => `${Math.floor(min / 60)}h ${min % 60}m`;

export function ApprovalCard({
  payload,
  onApprove,
  onCancel,
}: {
  payload: ApprovalPayload;
  onApprove: (offerId: string) => void;
  onCancel: () => void;
}) {
  const [picked, setPicked] = useState(payload.options[0]?.offer_id);
  const [sent, setSent] = useState(false);
  const over = (o: FlightOffer) => payload.budget && o.price.amount_minor > payload.budget.amount_minor;

  return (
    <section className="my-3 rounded-xl border border-zinc-300 bg-white p-4 text-zinc-900 shadow-sm dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100">
      <header className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">Approve your flight</h2>
        <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">DEMO · no real ticket</span>
      </header>

      {payload.error && (
        <p role="alert" className="mb-3 rounded bg-red-50 p-2 text-sm text-red-800">
          {payload.error}
        </p>
      )}
      {payload.budget_status === "over" && payload.budget_gap && payload.budget && (
        <p className="mb-3 rounded bg-amber-50 p-2 text-sm text-amber-900">
          Every matching flight is over your {inr(payload.budget)} budget. The cheapest is {inr(payload.budget_gap)}{" "}
          over. Approve only if that is OK.
        </p>
      )}

      <fieldset className="space-y-2" disabled={sent}>
        <legend className="sr-only">Flight options</legend>
        {payload.options.map((o) => (
          <label
            key={o.offer_id}
            className={`flex cursor-pointer items-center gap-3 rounded-lg border p-3 text-sm ${
              picked === o.offer_id ? "border-blue-600 ring-1 ring-blue-600" : "border-zinc-200 dark:border-zinc-700"
            }`}
          >
            <input
              type="radio"
              name="offer"
              value={o.offer_id}
              checked={picked === o.offer_id}
              onChange={() => setPicked(o.offer_id)}
            />
            <span className="min-w-0 flex-1">
              <span className="block font-medium">
                {o.airline} · {o.flight_numbers.join(", ")}
              </span>
              <span className="block text-zinc-600 dark:text-zinc-400">
                {hhmm(o.departs_at)} → {hhmm(o.arrives_at)} · {dur(o.duration_min)} ·{" "}
                {o.stops === 0 ? "non-stop" : `${o.stops} stop${o.stops > 1 ? "s" : ""}`}
              </span>
            </span>
            <span className="text-right">
              <span className="block font-semibold tabular-nums">{inr(o.price)}</span>
              {over(o) && <span className="block text-xs text-amber-700">over budget</span>}
            </span>
          </label>
        ))}
      </fieldset>

      <div className="mt-4 flex gap-2">
        <button
          type="button"
          disabled={!picked || sent}
          onClick={() => {
            setSent(true);
            onApprove(picked!);
          }}
          className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          Approve &amp; book (demo)
        </button>
        <button
          type="button"
          disabled={sent}
          onClick={() => {
            setSent(true);
            onCancel();
          }}
          className="rounded-lg border border-zinc-300 px-4 py-2 text-sm hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
        >
          Cancel
        </button>
      </div>
    </section>
  );
}
