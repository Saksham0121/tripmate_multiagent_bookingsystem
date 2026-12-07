"use client";

import { CalendarClock, History } from "lucide-react";
import { useEffect, useState } from "react";
import type { Booking } from "@/components/ManageCards";
import { TripRow, type TripItem } from "@/components/ReceiptCard";

// /api/trips adds these to each ledger row.
type TripBooking = Booking & { item: TripItem["offer"]; city: string | null; passengers: number | null };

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
  };
}

const ACTION =
  "rounded-lg border border-line px-3 py-1.5 text-sm transition-colors hover:bg-sunken focus-visible:outline-2 focus-visible:outline-offset-2";

// Bookings come from the ledger via /api/trips. Cancel/Change start a chat request, so the agent still quotes the
// refund or fare difference and asks for approval before any money moves.
export function MyTrips({ onAsk }: { onAsk: (text: string) => void }) {
  const [trips, setTrips] = useState<TripBooking[] | null>(null);
  const [error, setError] = useState(false);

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
  const upcoming = items.filter((i) => i.status === "CONFIRMED" && i.upcoming);
  upcoming.sort((a, b) => a.starts_on.localeCompare(b.starts_on)); // soonest first
  const rest = items.filter((i) => !upcoming.includes(i));
  rest.sort((a, b) => b.starts_on.localeCompare(a.starts_on)); // latest first
  const cities = new Set(upcoming.map((i) => i.city).filter(Boolean));

  const actions = (i: TripItem) => (
    <>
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

  return (
    <div className="space-y-8 overflow-y-auto pb-6">
      <section aria-label="Upcoming">
        <h2 className="mb-1 flex items-center gap-2 text-base font-semibold">
          <CalendarClock aria-hidden className="size-4 text-muted" strokeWidth={1.75} />
          Upcoming
        </h2>
        <p className="mb-3 text-sm text-muted">
          {upcoming.length === 0
            ? "Nothing coming up."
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
          <ul className="space-y-2">
            {rest.map((i) => (
              <li key={i.ref}>
                <TripRow item={i} open={false} showCity />
              </li>
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}
