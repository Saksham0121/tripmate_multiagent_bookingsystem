"use client";

import { CopilotChat, CopilotKit, useInterrupt } from "@copilotkit/react-core/v2";
import "@copilotkit/react-core/v2/styles.css";
import { useRouter } from "next/navigation";
import { useSyncExternalStore } from "react";
import { authClient } from "@/lib/auth-client";
import { ApprovalCard, type ApprovalPayload } from "@/components/ApprovalCard";
import { PartialFailureCard, type PartialFailurePayload } from "@/components/PartialFailureCard";
import { PaymentStep, type PaymentPayload } from "@/components/PaymentStep";

const noop = () => () => {};

function ApprovalInterrupt() {
  useInterrupt({
    render: ({ interrupt, resolve, cancel }) => {
      // The LangGraph interrupt payload travels in metadata.langgraph.raw (ag-ui-langgraph mapping).
      const payload = (interrupt?.metadata as { langgraph?: { raw?: ApprovalPayload | PaymentPayload | PartialFailurePayload } } | undefined)
        ?.langgraph?.raw;
      if (payload?.type === "approve_trip") {
        return (
          <ApprovalCard
            key={interrupt?.id}
            payload={payload}
            onApprove={(selections) => resolve({ action: "approve", selections })}
            onCancel={() => cancel()}
          />
        );
      }
      if (payload?.type === "payment") {
        return <PaymentStep key={interrupt?.id} payload={payload} onResult={(r) => resolve(r)} onCancel={() => cancel()} />;
      }
      if (payload?.type === "partial_failure") {
        return <PartialFailureCard key={interrupt?.id} payload={payload} onChoose={(action) => resolve({ action })} />;
      }
      return <></>;
    },
  });
  return null;
}

export function TripMateApp({ userName }: { userName: string }) {
  const router = useRouter();
  // CopilotKit makes random ids on render: mount client-side only so nothing random is prerendered.
  const mounted = useSyncExternalStore(noop, () => true, () => false);
  if (!mounted) return <p className="p-4 text-sm">Loading TripMate…</p>;
  return (
    <CopilotKit runtimeUrl="/api/copilotkit">
      <div className="flex h-dvh flex-col bg-zinc-50 dark:bg-zinc-950">
        <div role="status" className="bg-amber-400 px-4 py-1.5 text-center text-sm font-medium text-amber-950">
          DEMO MODE: no real tickets, no real money
        </div>
        <header className="border-b border-zinc-200 bg-white px-4 py-3 dark:border-zinc-800 dark:bg-zinc-900">
          <div className="flex items-center justify-between gap-3">
            <div>
              <h1 className="text-lg font-semibold text-zinc-900 dark:text-zinc-100">TripMate</h1>
              <p className="text-sm text-zinc-600 dark:text-zinc-400">Search and book flights and hotels by chatting.</p>
            </div>
            <div className="flex items-center gap-3 text-sm text-zinc-700 dark:text-zinc-300">
              <span>{userName}</span>
              <button
                type="button"
                onClick={async () => {
                  await authClient.signOut();
                  router.replace("/login");
                }}
                className="rounded-lg border border-zinc-300 px-3 py-1.5 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
              >
                Sign out
              </button>
            </div>
          </div>
        </header>
        <main className="mx-auto flex w-full max-w-3xl min-h-0 flex-1 flex-col px-4">
          <ApprovalInterrupt />
          <CopilotChat
            className="min-h-0 flex-1"
            labels={{
              chatInputPlaceholder:
                "e.g. Book the cheapest morning flight from Mumbai to Delhi on 15 December under ₹6,000",
            }}
          />
        </main>
      </div>
    </CopilotKit>
  );
}
