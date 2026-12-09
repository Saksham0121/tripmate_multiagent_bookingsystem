"use client";

import { CalendarClock, CalendarPlus, History } from "lucide-react";
import { useEffect, useState } from "react";
import type { Booking } from "@/components/ManageCards";
import { TripRow, type TripItem } from "@/components/ReceiptCard";
import { downloadCalendar } from "@/lib/ics";

// /api/trips adds these to each ledger row.
type TripBooking = Booking & {
  item: TripItem["offer"];
  city: string | null;
  passengers: number | null;
  partial?: boolean;
};

function toItem(b: TripBooking, today: string): TripItem {
  return {
    ref: b.booking_ref,
    status: b.status,
    amount: b.price,
    offer: b.item,
    kind: b.kind,
    title: b.title,
    city: b.city,
    starts_on: b.starts_on,
    upcoming: b.starts_on >= today,
    refund: b.refund,
    passengers: b.passengers,
    partial: b.partial,
  };
}

// Filters for both sections, shown at the top of My Trips.
const KINDS = { all: "Flights and hotels", flight: "Flights", hotel: "Hotels" } as const;
const STATUSES = {
  all: "Any status",
  confirmed: "Confirmed",
  cancelled: "Cancelled",
  changed: "Changed",
  partial: "Partly booked",
} as const;
const SORTS = {
  natural: "Travel date",
  newest: "Travel date, newest first",
  oldest: "Travel date, oldest first",
  priceHigh: "Price, high to low",
  priceLow: "Price, low to high",
} as const;
type Filters = { kind: keyof typeof KINDS; status: keyof typeof STATUSES; city: string; sort: keyof typeof SORTS };
const NO_FILTERS: Filters = { kind: "all", status: "all", city: "all", sort: "natural" };

const matchesStatus: Record<Filters["status"], (i: TripItem) => boolean> = {
  all: () => true,
  confirmed: (i) => i.status === "CONFIRMED",
  cancelled: (i) => i.status === "CANCELLED",
  changed: (i) => i.status === "CHANGED",
  partial: (i) => !!i.partial,
};
const byOrder: Record<Exclude<Filters["sort"], "natural">, (a: TripItem, b: TripItem) => number> = {
  newest: (a, b) => b.starts_on.localeCompare(a.starts_on),
  oldest: (a, b) => a.starts_on.localeCompare(b.starts_on),
  priceHigh: (a, b) => b.amount.amount_minor - a.amount.amount_minor,
  priceLow: (a, b) => a.amount.amount_minor - b.amount.amount_minor,
};

// "natural": upcoming soonest first, past and cancelled latest first.
function applyFilters(list: TripItem[], f: Filters, natural: "newest" | "oldest"): TripItem[] {
  return list
    .filter((i) => (f.kind === "all" || i.kind === f.kind) && matchesStatus[f.status](i))
    .filter((i) => f.city === "all" || i.city === f.city)
    .sort(byOrder[f.sort === "natural" ? natural : f.sort]);
}

const SELECT =
  "rounded-lg border border-line bg-raised px-2 py-1.5 text-sm focus-visible:outline-2 focus-visible:outline-offset-2";

function Picker<T extends string>({
  label,
  value,
  options,
  onChange,
}: {
  label: string;
  value: T;
  options: Record<T, string>;
  onChange: (v: T) => void;
}) {
  return (
    <label className="flex flex-col gap-1 text-xs text-muted">
      {label}
      <select value={value} onChange={(e) => onChange(e.target.value as T)} className={SELECT}>
        {(Object.entries(options) as [T, string][]).map(([v, text]) => (
          <option key={v} value={v}>
            {text}
          </option>
        ))}
      </select>
    </label>
  );
}

const ACTION =
  "rounded-lg border border-line px-3 py-1.5 text-sm transition-colors hover:bg-sunken focus-visible:outline-2 focus-visible:outline-offset-2";

// Bookings come from the ledger via /api/trips. Cancel/Change start a chat request, so the agent still quotes the
// refund or fare difference and asks for approval before any money moves.
export function MyTrips({ onAsk }: { onAsk: (text: string) => void }) {
  const [trips, setTrips] = useState<TripBooking[] | null>(null);
  const [error, setError] = useState(false);
  const [filters, setFilters] = useState<Filters>(NO_FILTERS);
  const set = (change: Partial<Filters>) => setFilters((f) => ({ ...f, ...change }));

  useEffect(() => {
    fetch("/api/trips", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setTrips)
      .catch(() => setError(true));
  }, []);

  if (error) return <p className="p-4 text-sm text-red-800">Couldn&apos;t load your trips. Try again in a moment.</p>;
  if (!trips) return <p className="p-4 text-sm text-muted">Loading your trips…</p>;
  if (trips.length === 0) return <p className="p-4 text-sm text-muted">No bookings yet. Book something in the chat.</p>;

  const today = new Date().toISOString().slice(0, 10);
  const items = trips.map((b) => toItem(b, today));
  const isUpcoming = (i: TripItem) => i.status === "CONFIRMED" && i.upcoming;
  const upcoming = applyFilters(items.filter(isUpcoming), filters, "oldest");
  const rest = items.filter((i) => !isUpcoming(i));
  const past = applyFilters(rest, filters, "newest");
  const cities = new Set(upcoming.map((i) => i.city).filter(Boolean));
  const cityOptions = Object.fromEntries([
    ["all", "All cities"],
    ...[...new Set(items.map((i) => i.city).filter((c): c is string => !!c))].sort().map((c) => [c, c]),
  ]) as Record<string, string>;
  const filtered = JSON.stringify(filters) !== JSON.stringify(NO_FILTERS);
  const shown = upcoming.length + past.length;

  const actions = (i: TripItem) => (
    <>
      <button
        type="button"
        onClick={() => downloadCalendar([{ ref: i.ref!, offer: i.offer }], `tripmate-${i.ref}`)}
        className={ACTION}
      >
        Add to calendar
      </button>
      {i.kind === "flight" && (
        <button type="button" onClick={() => onAsk(`Change booking ${i.ref}`)} className={ACTION}>
          Change date
        </button>
      )}
      <button type="button" onClick={() => onAsk(`Cancel booking ${i.ref}`)} className={ACTION}>
        Cancel booking
      </button>
    </>
  );

  // px-1.5/pt-1.5 (offset by -mx-1.5/-mt-1.5) keep focus rings of edge controls inside the scroll box, which clips them
  return (
    <div className="-mx-1.5 -mt-1.5 space-y-8 overflow-y-auto px-1.5 pt-1.5 pb-6">
      <div role="group" aria-label="Filter and sort bookings">
        <div className="mb-2 flex flex-wrap items-end gap-3">
          <Picker label="Type" value={filters.kind} options={KINDS} onChange={(kind) => set({ kind })} />
          <Picker label="Status" value={filters.status} options={STATUSES} onChange={(status) => set({ status })} />
          <Picker label="City" value={filters.city} options={cityOptions} onChange={(city) => set({ city })} />
          <Picker label="Sort by" value={filters.sort} options={SORTS} onChange={(sort) => set({ sort })} />
          {filtered && (
            <button type="button" onClick={() => setFilters(NO_FILTERS)} className={ACTION}>
              Clear filters
            </button>
          )}
        </div>
        <p className="text-sm text-muted" aria-live="polite">
          {filtered
            ? `Showing ${shown} of ${items.length} bookings`
            : `${items.length} booking${items.length === 1 ? "" : "s"}`}
        </p>
      </div>
      <section aria-label="Upcoming">
        <div className="mb-1 flex flex-wrap items-center justify-between gap-2">
          <h2 className="flex items-center gap-2 text-base font-semibold">
            <CalendarClock aria-hidden className="size-4 text-muted" strokeWidth={1.75} />
            Upcoming
          </h2>
          {upcoming.length > 1 && (
            <button
              type="button"
              onClick={() =>
                downloadCalendar(
                  upcoming.map((i) => ({ ref: i.ref!, offer: i.offer })),
                  "tripmate-upcoming-trips",
                )
              }
              className={`${ACTION} flex items-center gap-1.5`}
            >
              <CalendarPlus aria-hidden className="size-4" strokeWidth={1.75} />
              Add all {upcoming.length} to calendar
            </button>
          )}
        </div>
        <p className="mb-3 text-sm text-muted">
          {upcoming.length === 0
            ? filtered
              ? "No upcoming bookings match these filters."
              : "Nothing coming up."
            : `${upcoming.length} booking${upcoming.length === 1 ? "" : "s"}${
                cities.size ? ` in ${[...cities].join(", ")}` : ""
              }. Select one to see its details, change or cancel it.`}
        </p>
        <ul className="space-y-2">
          {upcoming.map((i) => (
            <li key={i.ref}>
              <TripRow item={i} open={false} actions={actions(i)} showCity />
            </li>
          ))}
        </ul>
      </section>
      {rest.length > 0 && (
        <section aria-label="Past and cancelled">
          <h2 className="mb-3 flex items-center gap-2 text-base font-semibold">
            <History aria-hidden className="size-4 text-muted" strokeWidth={1.75} />
            Past and cancelled
          </h2>
          {past.length === 0 ? (
            <p className="text-sm text-muted">No past or cancelled bookings match these filters.</p>
          ) : (
            <ul className="space-y-2">
              {past.map((i) => (
                <li key={i.ref}>
                  <TripRow item={i} open={false} showCity />
                </li>
              ))}
            </ul>
          )}
        </section>
      )}
    </div>
  );
}
