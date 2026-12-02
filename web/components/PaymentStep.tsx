"use client";

import { useState } from "react";
import { inr } from "@/components/ApprovalCard";

type Money = { amount_minor: number; currency: string };
export type PaymentPayload = {
  type: "payment";
  provider: string;
  order_id: string;
  amount: Money;
  description: string;
  error: string | null;
};
export type CheckoutResult = Record<string, unknown>;

// Demo checkout: stands in for Razorpay Checkout. It never asks for card or UPI details.
export function PaymentStep({
  payload,
  onResult,
  onCancel,
}: {
  payload: PaymentPayload;
  onResult: (result: CheckoutResult) => void;
  onCancel: () => void;
}) {
  const [method, setMethod] = useState<"upi" | "card">("upi");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function pay(outcome: "success" | "failure") {
    setBusy(true);
    setProblem(null);
    try {
      const res = await fetch("/api/sandbox-pay", {
        method: "POST",
        headers: { "content-type": "application/json" },
        body: JSON.stringify({ order_id: payload.order_id, method, outcome }),
      });
      if (!res.ok) throw new Error(`gateway error ${res.status}`);
      onResult(await res.json()); // payment_id, order_id, signature (or error); verified by the server
    } catch (e) {
      setProblem(e instanceof Error ? e.message : "Payment could not be started");
      setBusy(false);
    }
  }

  return (
    <section className="my-3 rounded-xl border border-zinc-300 bg-white p-4 text-zinc-900 shadow-sm dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100">
      <header className="mb-3 flex flex-wrap items-baseline justify-between gap-2">
        <h2 className="text-base font-semibold">Pay {inr(payload.amount)}</h2>
        <span className="rounded bg-amber-100 px-2 py-0.5 text-xs font-medium text-amber-900">
          DEMO checkout · no real money
        </span>
      </header>
      <p className="mb-3 text-sm text-zinc-600 dark:text-zinc-400">
        {payload.description} · order <code className="text-xs">{payload.order_id}</code>
      </p>
      {(payload.error || problem) && (
        <p role="alert" className="mb-3 rounded bg-red-50 p-2 text-sm text-red-800">
          {payload.error ?? problem}
        </p>
      )}
      <fieldset className="mb-4 flex gap-2" disabled={busy}>
        <legend className="sr-only">Payment method</legend>
        {(["upi", "card"] as const).map((m) => (
          <label
            key={m}
            className={`cursor-pointer rounded-lg border px-3 py-2 text-sm ${
              method === m ? "border-blue-600 ring-1 ring-blue-600" : "border-zinc-200 dark:border-zinc-700"
            }`}
          >
            <input type="radio" name="method" className="mr-2" checked={method === m} onChange={() => setMethod(m)} />
            {m === "upi" ? "UPI" : "Card"}
          </label>
        ))}
      </fieldset>
      <div className="flex flex-wrap gap-2">
        <button
          type="button"
          disabled={busy}
          onClick={() => pay("success")}
          className="rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          Pay {inr(payload.amount)} (demo)
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => pay("failure")}
          className="rounded-lg border border-zinc-300 px-4 py-2 text-sm hover:bg-zinc-50 disabled:opacity-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
        >
          Simulate failed payment
        </button>
        <button
          type="button"
          disabled={busy}
          onClick={() => {
            setBusy(true);
            onCancel();
          }}
          className="rounded-lg px-4 py-2 text-sm text-zinc-600 hover:underline disabled:opacity-50 dark:text-zinc-400"
        >
          Cancel
        </button>
      </div>
    </section>
  );
}
