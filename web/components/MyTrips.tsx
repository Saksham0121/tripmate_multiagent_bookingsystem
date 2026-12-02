"use client";

import { useEffect, useState } from "react";
import { inr } from "@/components/ApprovalCard";
import { bookingLine, type Booking } from "@/components/ManageCards";

const STATUS_STYLE: Record<Booking["status"], string> = {
  CONFIRMED: "bg-green-100 text-green-900",
  CHANGED: "bg-zinc-200 text-zinc-800",
  CANCELLED: "bg-zinc-200 text-zinc-800",
  FAILED: "bg-red-100 text-red-900",
  PENDING: "bg-amber-100 text-amber-900",
};

// Bookings come from the ledger via /api/trips. Cancel/Change start a chat request, so the agent still quotes the
// refund or fare difference and asks for approval before any money moves.
export function MyTrips({ onAsk }: { onAsk: (text: string) => void }) {
  const [trips, setTrips] = useState<Booking[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    fetch("/api/trips", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setTrips)
      .catch(() => setError(true));
  }, []);

  if (error) return <p className="p-4 text-sm text-red-800">Couldn&apos;t load your trips. Try again in a moment.</p>;
  if (!trips) return <p className="p-4 text-sm">Loading your trips…</p>;
  if (trips.length === 0) return <p className="p-4 text-sm">No bookings yet. Book something in the chat.</p>;
  const today = new Date().toISOString().slice(0, 10);
  return (
    <ul className="space-y-2 overflow-y-auto py-4">
      {trips.map((b) => {
        const active = b.status === "CONFIRMED" && b.starts_on >= today;
        return (
          <li
            key={b.booking_ref}
            className="flex flex-wrap items-center gap-3 rounded-lg border border-zinc-200 bg-white p-3 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
          >
            <span className="min-w-0 flex-1">
              <span className="block font-semibold">
                {b.booking_ref} · {b.kind === "flight" ? "Flight" : "Hotel"}
              </span>
              <span className="block text-zinc-600 dark:text-zinc-400">
                {bookingLine(b)}
                {b.refund && ` · refunded ${inr(b.refund)}`}
              </span>
            </span>
            <span className={`rounded px-2 py-0.5 text-xs font-medium ${STATUS_STYLE[b.status]}`}>{b.status}</span>
            {active && (
              <span className="flex gap-2">
                {b.kind === "flight" && (
                  <button
                    type="button"
                    onClick={() => onAsk(`Change booking ${b.booking_ref}`)}
                    className="rounded-lg border border-zinc-300 px-3 py-1.5 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
                  >
                    Change date
                  </button>
                )}
                <button
                  type="button"
                  onClick={() => onAsk(`Cancel booking ${b.booking_ref}`)}
                  className="rounded-lg border border-zinc-300 px-3 py-1.5 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
                >
                  Cancel
                </button>
              </span>
            )}
          </li>
        );
      })}
    </ul>
  );
}
