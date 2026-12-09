"use client";

import { useEffect, useState } from "react";

type Money = { amount_minor: number; currency: string };
type FlightOffer = {
  offer_id: string;
  airline: string;
  flight_numbers: string[];
  departs_at: string;
  arrives_at: string;
  stops: number;
  duration_min: number;
  price: Money;
  // Google Flights extras (absent in options saved before they were added)
  legroom?: string | null;
  often_delayed?: boolean;
  co2_kg?: number | null;
  co2_vs_typical_pct?: number | null;
  typical_low?: Money | null;
  typical_high?: Money | null;
};
type HotelOffer = {
  offer_id: string;
  name: string;
  stars: number | null;
  rating: number | null;
  distance_km: number | null;
  price_per_night: Money;
  total: Money;
  amenities: string[];
  description: string;
  reason?: string; // e.g. "4★ with Pool, like your Goa stay" (computed server-side from memory)
};
type ChangeQuote = { change_fee: Money; fare_difference: Money; to_pay: Money; to_refund: Money };
type ItemBudget = { status: "within" | "over" | "unknown"; gap: Money | null; cheapest: Money | null } | null;
type CardItem = {
  item_id: string;
  kind: "flight" | "hotel";
  label: string;
  options: (FlightOffer | HotelOffer)[];
  budget: ItemBudget;
  item_budget: Money | null;
};
export type ApprovalPayload = {
  type: "approve_trip";
  mode: string;
  items: CardItem[];
  passengers: number;
  total_budget: Money | null;
  total_status: "within" | "over" | "unknown";
  total_gap: Money | null;
  error: string | null;
  policy_notes?: string[]; // what company policy removed or changed, with the section it comes from
  // Present when this card changes an existing flight: what each option costs or refunds (computed server-side).
  change: { booking: { booking_ref: string; title: string; starts_on: string }; quotes: Record<string, ChangeQuote> } | null;
};

// Display only: every money decision is made server-side in integer paise.
export const inr = (m: Money) =>
  new Intl.NumberFormat("en-IN", { style: "currency", currency: m.currency, maximumFractionDigits: 0 }).format(
    m.amount_minor / 100,
  );
const hhmm = (iso: string) => iso.slice(11, 16);
const dur = (min: number) => `${Math.floor(min / 60)}h ${min % 60}m`;
const isFlight = (o: FlightOffer | HotelOffer): o is FlightOffer => "flight_numbers" in o;
// Per-person fare against the route's usual range (Google price insights).
const priceLevel = (o: FlightOffer) =>
  !o.typical_low || !o.typical_high
    ? null
    : o.price.amount_minor < o.typical_low.amount_minor
      ? "low"
      : o.price.amount_minor > o.typical_high.amount_minor
        ? "high"
        : "typical";
const LEVEL = {
  low: { text: "Low price", tone: "text-emerald-700 dark:text-emerald-400" },
  typical: { text: "Typical price", tone: "text-zinc-600 dark:text-zinc-400" },
  high: { text: "High price", tone: "text-amber-700 dark:text-amber-400" },
} as const;
const usualRange = (options: (FlightOffer | HotelOffer)[]) => {
  const o = options.find((x): x is FlightOffer => isFlight(x) && !!x.typical_low && !!x.typical_high);
  return o ? `Usual price for this route and date: ${inr(o.typical_low!)}–${inr(o.typical_high!)} per person` : null;
};
const priceOf = (o: FlightOffer | HotelOffer, pax: number) =>
  isFlight(o) ? o.price.amount_minor * pax : o.total.amount_minor;

function FlightExtras({ o }: { o: FlightOffer }) {
  const pct = o.co2_vs_typical_pct;
  const parts = [
    o.legroom ? `${o.legroom} legroom` : null,
    o.co2_kg != null
      ? `${o.co2_kg} kg CO₂${pct ? ` (${Math.abs(pct)}% ${pct < 0 ? "below" : "above"} typical)` : ""}`
      : null,
  ].filter(Boolean);
  if (!o.often_delayed && parts.length === 0) return null;
  return (
    <span className="block text-xs text-zinc-500">
      {o.often_delayed && <span className="text-amber-700 dark:text-amber-400">Often delayed 30+ min</span>}
      {o.often_delayed && parts.length > 0 && " · "}
      {parts.join(" · ")}
    </span>
  );
}

function OptionBody({ o }: { o: FlightOffer | HotelOffer }) {
  if (isFlight(o)) {
    return (
      <>
        <span className="block font-medium">
          {o.airline} · {o.flight_numbers.join(", ")}
        </span>
        <span className="block text-zinc-600 dark:text-zinc-400">
          {hhmm(o.departs_at)} → {hhmm(o.arrives_at)} · {dur(o.duration_min)} ·{" "}
          {o.stops === 0 ? "non-stop" : `${o.stops} stop${o.stops > 1 ? "s" : ""}`}
        </span>
        <FlightExtras o={o} />
      </>
    );
  }
  return (
    <>
      <span className="block font-medium">
        {o.name}
        {o.stars ? ` · ${o.stars}★` : ""}
      </span>
      <span className="block text-zinc-600 dark:text-zinc-400">
        {o.rating ? `Rated ${o.rating} · ` : ""}
        {o.distance_km !== null ? `${o.distance_km.toFixed(1)} km away · ` : ""}
        {inr(o.price_per_night)}/night
      </span>
      {o.amenities.length > 0 && (
        <span className="block text-xs text-zinc-500">{o.amenities.slice(0, 4).join(" · ")}</span>
      )}
      {o.reason && <span className="block text-xs font-medium text-emerald-700 dark:text-emerald-400">{o.reason}</span>}
    </>
  );
}

// Options chosen in Claude (MCP choose_options), handed over by the "Continue from Claude" banner. Used once.
export const CLAUDE_PICKS = "tripmate-claude-picks";

export function ApprovalCard({
  payload,
  onApprove,
  onCancel,
}: {
  payload: ApprovalPayload;
  onApprove: (selections: Record<string, string>) => void;
  onCancel: () => void;
}) {
  const [fromClaude] = useState(() => sessionStorage.getItem(CLAUDE_PICKS)?.split(",") ?? []);
  useEffect(() => sessionStorage.removeItem(CLAUDE_PICKS), []);
  const [picks, setPicks] = useState<Record<string, string>>(() =>
    Object.fromEntries(
      payload.items.map((i) => [
        i.item_id,
        (i.options.find((o) => fromClaude.includes(o.offer_id)) ?? i.options[0])?.offer_id,
      ]),
    ),
  );
  // Ids include the price, so a choice from Claude matches only while it is offered at the price you saw.
  const claudeMissed = fromClaude.some((id) => !payload.items.some((i) => i.options.some((o) => o.offer_id === id)));
  const [sent, setSent] = useState(false);
  const chosen = payload.items.map((i) => i.options.find((o) => o.offer_id === picks[i.item_id]));
  const estimate = chosen.every(Boolean)
    ? { amount_minor: chosen.reduce((s, o) => s + priceOf(o!, payload.passengers), 0), currency: "INR" }
    : null;
  const change = payload.change;
  const quote = change && chosen[0] ? change.quotes[chosen[0].offer_id] : null;

  return (
    <section className="my-3 rounded-2xl border border-line bg-raised p-4 text-ink sm:p-5">
      <header className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">
          {change ? `Change ${change.booking.booking_ref} (${change.booking.title})` : "Approve your trip"}
        </h2>
      </header>

      {payload.error && (
        <p role="alert" className="mb-3 rounded bg-red-50 p-2 text-sm text-red-800">
          {payload.error}
        </p>
      )}

      {fromClaude.length > 0 && (
        <p className="mb-3 rounded bg-sky-50 p-2 text-sm text-sky-900 dark:bg-sky-950 dark:text-sky-200">
          {claudeMissed
            ? "An option you chose in Claude isn't offered at that price any more, so the cheapest one is selected instead."
            : "Your choice from Claude is selected."}
        </p>
      )}

      {payload.policy_notes && payload.policy_notes.length > 0 && (
        <ul className="mb-3 list-disc rounded bg-sky-50 p-2 pl-6 text-sm text-sky-900 dark:bg-sky-950 dark:text-sky-200">
          {payload.policy_notes.map((n) => (
            <li key={n}>{n}</li>
          ))}
        </ul>
      )}

      {payload.items.map((item) => (
        <fieldset key={item.item_id} className="mb-4 space-y-2" disabled={sent}>
          <legend className="mb-1 text-sm font-semibold">{item.label}</legend>
          {usualRange(item.options) && <p className="text-xs text-zinc-500">{usualRange(item.options)}</p>}
          {item.budget?.status === "over" && item.budget.gap && item.item_budget && (
            <p className="rounded bg-amber-50 p-2 text-sm text-amber-900">
              Every option is over your {inr(item.item_budget)} budget; the cheapest is {inr(item.budget.gap)} over.
            </p>
          )}
          {item.options.map((o) => {
            const over = item.item_budget && priceOf(o, payload.passengers) > item.item_budget.amount_minor;
            return (
              <label
                key={o.offer_id}
                className={`flex cursor-pointer items-center gap-3 rounded-lg border p-3 text-sm ${
                  picks[item.item_id] === o.offer_id
                    ? "border-blue-600 ring-1 ring-blue-600"
                    : "border-zinc-200 dark:border-zinc-700"
                }`}
              >
                <input
                  type="radio"
                  name={item.item_id}
                  value={o.offer_id}
                  checked={picks[item.item_id] === o.offer_id}
                  onChange={() => setPicks((p) => ({ ...p, [item.item_id]: o.offer_id }))}
                />
                <span className="min-w-0 flex-1">
                  <OptionBody o={o} />
                </span>
                <span className="text-right">
                  <span className="block font-semibold tabular-nums">
                    {inr({ amount_minor: priceOf(o, payload.passengers), currency: "INR" })}
                  </span>
                  {isFlight(o) && priceLevel(o) && (
                    <span className={`block text-xs ${LEVEL[priceLevel(o)!].tone}`}>{LEVEL[priceLevel(o)!].text}</span>
                  )}
                  {over && <span className="block text-xs text-amber-700">over budget</span>}
                  {change?.quotes[o.offer_id] && (
                    <span className="block text-xs text-zinc-600 dark:text-zinc-400">
                      {change.quotes[o.offer_id].to_refund.amount_minor > 0
                        ? `refund ${inr(change.quotes[o.offer_id].to_refund)}`
                        : `pay ${inr(change.quotes[o.offer_id].to_pay)}`}
                    </span>
                  )}
                </span>
              </label>
            );
          })}
        </fieldset>
      ))}

      <div className="flex flex-wrap items-center justify-between gap-3 border-t border-zinc-200 pt-3 dark:border-zinc-700">
        {quote ? (
          <p className="text-sm">
            Fare difference <span className="tabular-nums">{inr(quote.fare_difference)}</span> + change fee{" "}
            <span className="tabular-nums">{inr(quote.change_fee)}</span> ·{" "}
            <strong className="tabular-nums">
              {quote.to_refund.amount_minor > 0 ? `you get ${inr(quote.to_refund)} back` : `you pay ${inr(quote.to_pay)}`}
            </strong>
          </p>
        ) : (
        <p className="text-sm">
          Estimated total <strong className="tabular-nums">{estimate ? inr(estimate) : "—"}</strong>
          {payload.total_budget && (
            <span className="text-zinc-600 dark:text-zinc-400"> · budget {inr(payload.total_budget)}</span>
          )}
        </p>
        )}
        <div className="flex gap-2">
          <button
            type="button"
            disabled={!estimate || sent}
            onClick={() => {
              setSent(true);
              onApprove(picks);
            }}
            className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
          >
            {change ? "Approve change" : "Approve & book"}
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
      </div>
    </section>
  );
}
