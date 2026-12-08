"use client";

import { useState } from "react";
import { inr } from "@/components/ApprovalCard";

type Money = { amount_minor: number; currency: string };
export type Booking = {
  booking_ref: string;
  kind: "flight" | "hotel";
  status: "CONFIRMED" | "CANCELLED" | "CHANGED" | "FAILED" | "PENDING";
  title: string;
  starts_on: string;
  price: Money;
  refund: Money | null;
};
export type CancelPayload = {
  type: "approve_cancel";
  booking: Booking;
  refund: Money;
  linked_to?: string; // set when offering the hotel of a flight just cancelled
  reason?: string;
};
export type ChooseBookingPayload = { type: "choose_booking"; options: Booking[] };

const day = (iso: string) =>
  new Date(`${iso}T00:00:00`).toLocaleDateString("en-IN", { weekday: "short", day: "numeric", month: "short" });
export const bookingLine = (b: Booking) => `${b.title} · ${day(b.starts_on)} · ${inr(b.price)}`;

const card =
  "my-3 rounded-2xl border border-line bg-raised p-4 text-ink sm:p-5";
const primary =
  "rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50";
const secondary =
  "rounded-lg border border-zinc-300 px-4 py-2 text-sm hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800";

export function CancelCard({
  payload,
  onChoose,
}: {
  payload: CancelPayload;
  onChoose: (action: "approve" | "cancel") => void;
}) {
  const [sent, setSent] = useState(false);
  const b = payload.booking;
  const choose = (a: "approve" | "cancel") => {
    setSent(true);
    onChoose(a);
  };
  return (
    <section className={card}>
      <h2 className="mb-2 text-base font-semibold">
        {payload.linked_to ? "Cancel the hotel too?" : `Cancel ${b.booking_ref}?`}
      </h2>
      {payload.reason && <p className="mb-2 text-sm text-zinc-600 dark:text-zinc-400">{payload.reason}</p>}
      <p className="mb-1 text-sm">
        {payload.linked_to && <strong>{b.booking_ref} · </strong>}
        {bookingLine(b)}
      </p>
      <p className="mb-4 text-sm">
        Refund under the fare rules: <strong className="tabular-nums">{inr(payload.refund)}</strong>
        {payload.refund.amount_minor < b.price.amount_minor && (
          <span className="text-zinc-600 dark:text-zinc-400"> (of {inr(b.price)} paid)</span>
        )}
        .
      </p>
      <div className="flex flex-wrap gap-2">
        <button type="button" disabled={sent} onClick={() => choose("approve")} className={primary}>
          Cancel booking · refund {inr(payload.refund)}
        </button>
        <button type="button" disabled={sent} onClick={() => choose("cancel")} className={secondary}>
          {payload.linked_to ? "Keep the hotel" : "Keep it"}
        </button>
      </div>
    </section>
  );
}

export function ChooseBookingCard({
  payload,
  onChoose,
}: {
  payload: ChooseBookingPayload;
  onChoose: (bookingRef: string | null) => void;
}) {
  const [sent, setSent] = useState(false);
  const choose = (ref: string | null) => {
    setSent(true);
    onChoose(ref);
  };
  return (
    <section className={card}>
      <h2 className="mb-3 text-base font-semibold">Which booking do you mean?</h2>
      <div className="mb-3 space-y-2">
        {payload.options.map((b) => (
          <button
            key={b.booking_ref}
            type="button"
            disabled={sent}
            onClick={() => choose(b.booking_ref)}
            className="block w-full rounded-lg border border-zinc-200 p-3 text-left text-sm hover:border-blue-600 disabled:opacity-50 dark:border-zinc-700"
          >
            <strong>{b.booking_ref}</strong> · {bookingLine(b)}
          </button>
        ))}
      </div>
      <button type="button" disabled={sent} onClick={() => choose(null)} className={secondary}>
        None of these
      </button>
    </section>
  );
}

// Another agent asked back (A2A input-required), e.g. the Hotel Agent's tie-break question.
export type AgentQuestionPayload = { type: "agent_question"; agent: string; label: string; question: string; options: string[] };
const OPTION_LABEL: Record<string, string> = { breakfast: "Free breakfast", rating: "Higher rating" };

export function AgentQuestionCard({
  payload,
  onAnswer,
  onDismiss,
}: {
  payload: AgentQuestionPayload;
  onAnswer: (answer: string) => void;
  onDismiss: () => void;
}) {
  const [sent, setSent] = useState(false);
  return (
    <section className={card}>
      <p className="mb-1 text-xs font-medium text-zinc-500">
        {payload.agent} · {payload.label}
      </p>
      <h2 className="mb-3 text-sm font-semibold">{payload.question}</h2>
      <div className="flex flex-wrap gap-2">
        {payload.options.map((o) => (
          <button
            key={o}
            type="button"
            disabled={sent}
            onClick={() => {
              setSent(true);
              onAnswer(o);
            }}
            className={primary}
          >
            {OPTION_LABEL[o] ?? o}
          </button>
        ))}
        <button
          type="button"
          disabled={sent}
          onClick={() => {
            setSent(true);
            onDismiss();
          }}
          className={secondary}
        >
          No preference
        </button>
      </div>
    </section>
  );
}
