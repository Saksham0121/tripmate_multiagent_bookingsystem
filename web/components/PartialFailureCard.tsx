"use client";

import { useState } from "react";
import { inr } from "@/components/ApprovalCard";

type Money = { amount_minor: number; currency: string };
export type PartialFailurePayload = {
  type: "partial_failure";
  booked: { item_id: string; label: string; booking_ref: string }[];
  failed: { item_id: string; label: string; reason: string };
  refund_if_keep: Money;
  refund_if_cancel_all: Money;
};

export function PartialFailureCard({
  payload,
  onChoose,
}: {
  payload: PartialFailurePayload;
  onChoose: (action: "keep_booked" | "cancel_all") => void;
}) {
  const [sent, setSent] = useState(false);
  const choose = (a: "keep_booked" | "cancel_all") => {
    setSent(true);
    onChoose(a);
  };
  return (
    <section
      role="alert"
      className="my-3 rounded-xl border border-amber-400 bg-white p-4 text-zinc-900 shadow-sm dark:bg-zinc-900 dark:text-zinc-100"
    >
      <h2 className="mb-2 text-base font-semibold">Part of your trip couldn&apos;t be booked</h2>
      <p className="mb-3 text-sm">
        <strong>{payload.failed.label}</strong> failed: {payload.failed.reason}.
      </p>
      <p className="mb-1 text-sm font-medium">Already booked (DEMO):</p>
      <ul className="mb-4 list-disc pl-5 text-sm">
        {payload.booked.map((b) => (
          <li key={b.item_id}>
            {b.label} · <strong>{b.booking_ref}</strong>
          </li>
        ))}
      </ul>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={sent}
          onClick={() => choose("keep_booked")}
          className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          Keep what&apos;s booked · refund {inr(payload.refund_if_keep)}
        </button>
        <button
          type="button"
          disabled={sent}
          onClick={() => choose("cancel_all")}
          className="rounded-lg border border-zinc-300 px-4 py-2 text-sm hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
        >
          Cancel everything · refund {inr(payload.refund_if_cancel_all)}
        </button>
      </div>
    </section>
  );
}
