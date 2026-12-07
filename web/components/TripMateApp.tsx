"use client";

import {
  CopilotChat,
  CopilotChatConfigurationProvider,
  CopilotChatView,
  CopilotKit,
  useAgent,
  useCopilotChatConfiguration,
  useCopilotKit,
  useInterrupt,
} from "@copilotkit/react-core/v2";
import "@copilotkit/react-core/v2/styles.css";
import Link from "next/link";
import {
  BedDouble,
  FlaskConical,
  LogOut,
  Luggage,
  MessagesSquare,
  Plane,
  SquarePen,
  ShieldCheck,
  SlidersHorizontal,
  Ticket,
} from "lucide-react";
import { useRouter } from "next/navigation";
import { useEffect, useState, useSyncExternalStore } from "react";
import { authClient } from "@/lib/auth-client";
import { ApprovalCard, type ApprovalPayload, CLAUDE_PICKS } from "@/components/ApprovalCard";
import {
  AgentQuestionCard,
  type AgentQuestionPayload,
  CancelCard,
  ChooseBookingCard,
  type CancelPayload,
  type ChooseBookingPayload,
} from "@/components/ManageCards";
import { MyTrips } from "@/components/MyTrips";
import { NotificationBell } from "@/components/NotificationBell";
import { Preferences } from "@/components/Preferences";
import { PartialFailureCard, type PartialFailurePayload } from "@/components/PartialFailureCard";
import { PaymentStep, type PaymentPayload } from "@/components/PaymentStep";
import { ReceiptAwareMarkdown } from "@/components/ReceiptCard";

const noop = () => () => {};

function ApprovalInterrupt() {
  useInterrupt({
    render: ({ interrupt, resolve, cancel }) => {
      // The LangGraph interrupt payload travels in metadata.langgraph.raw (ag-ui-langgraph mapping).
      type Payload =
        | ApprovalPayload
        | PaymentPayload
        | PartialFailurePayload
        | CancelPayload
        | ChooseBookingPayload
        | AgentQuestionPayload;
      const payload = (interrupt?.metadata as { langgraph?: { raw?: Payload } } | undefined)?.langgraph?.raw;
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
      if (payload?.type === "approve_cancel") {
        return <CancelCard key={interrupt?.id} payload={payload} onChoose={(action) => resolve({ action })} />;
      }
      if (payload?.type === "agent_question") {
        return (
          <AgentQuestionCard
            key={interrupt?.id}
            payload={payload}
            onAnswer={(answer) => resolve({ answer })}
            onDismiss={() => resolve({ answer: null })}
          />
        );
      }
      if (payload?.type === "choose_booking") {
        return (
          <ChooseBookingCard key={interrupt?.id} payload={payload} onChoose={(ref) => resolve({ booking_ref: ref })} />
        );
      }
      return <></>;
    },
  });
  return null;
}

// Sends a chat message as if the user typed it (used by My Trips' Cancel/Change buttons).
function useAsk() {
  const { agent } = useAgent();
  const { copilotkit } = useCopilotKit();
  return async (text: string) => {
    agent.addMessage({ id: crypto.randomUUID(), role: "user", content: text });
    await copilotkit.runAgent({ agent });
  };
}

// A plan started from Claude (TripMate's MCP server) links here with ?ask=<the request>. Nothing is sent until the
// user presses Send, so a crafted link can only pre-fill text; approval and payment then run as usual.
function ContinueFromClaude() {
  const ask = useAsk();
  const [text, setText] = useState(() => new URLSearchParams(window.location.search).get("ask")?.trim().slice(0, 500) ?? "");
  // Options picked in Claude: offer ids only (validated), pre-selected later by the approval card.
  const [picks] = useState(() =>
    (new URLSearchParams(window.location.search).get("pick") ?? "")
      .split(",")
      .filter((id) => /^s(rp|ht)_[0-9a-f]{16}$/.test(id))
      .slice(0, 5),
  );
  if (!text) return null;
  const close = () => {
    window.history.replaceState(null, "", window.location.pathname);
    setText("");
  };
  return (
    <section aria-label="Request from Claude" className="mt-4 rounded-xl border border-line bg-raised px-4 py-3">
      <p className="text-sm text-muted">Continue this request from Claude?</p>
      <p className="mt-1 text-[0.9375rem] text-ink">{text}</p>
      {picks.length > 0 && <p className="mt-1 text-sm text-muted">Your choice from Claude will be pre-selected.</p>}
      <div className="mt-3 flex gap-2">
        <button
          type="button"
          onClick={() => {
            if (picks.length) sessionStorage.setItem(CLAUDE_PICKS, picks.join(","));
            close();
            void ask(text);
          }}
          className="rounded-lg bg-accent px-4 py-2 text-sm font-medium text-white hover:opacity-90 dark:text-[oklch(17%_0.006_260)]"
        >
          Send
        </button>
        <button
          type="button"
          onClick={close}
          className="rounded-lg border border-line px-4 py-2 text-sm text-muted hover:bg-sunken hover:text-ink"
        >
          Dismiss
        </button>
      </div>
    </section>
  );
}

const EXAMPLES = [
  { icon: Plane, text: "Book the cheapest non-stop morning flight from Mumbai to Delhi on 15 December" },
  { icon: BedDouble, text: "A 4-star hotel near Delhi airport on 15 December for 1 night" },
  { icon: Luggage, text: "Flight and hotel to Delhi on 15 December, IndiGo or Air India, under ₹12,000" },
  { icon: ShieldCheck, text: "Can I book business class for a 2-hour flight to Delhi?" },
];

// Empty chat: what TripMate does, the input, and a few requests to start from.
// Two fixes around the saved thread id (a reload keeps the chat):
// - CopilotKit hides the welcome screen for any saved thread id; show it once the chat is known to be empty.
// - The replay lives in the web server's memory, so after a web restart a thread connects empty although Python still
//   has it: load it from the checkpoint once (owner-checked), and show "connecting" until that check is done.
function ChatView(props: React.ComponentProps<typeof CopilotChatView>) {
  const { agent } = useAgent();
  const { threadId } = useCopilotChatConfiguration() ?? {};
  const [checked, setChecked] = useState<string | null>(null);
  const empty = !props.isConnecting && (props.messages?.length ?? 0) === 0;
  useEffect(() => {
    if (!empty || !threadId || checked === threadId) return;
    let live = true;
    fetch(`/api/threads/${threadId}`)
      .then((r) => (r.ok ? r.json() : []))
      .then((history: { id: string; role: "user" | "assistant"; content: string }[]) => {
        if (live && Array.isArray(history) && history.length > 0 && agent.messages.length === 0)
          agent.setMessages(history);
      })
      .catch(() => {}) // no history is the same as a new chat
      .finally(() => live && setChecked(threadId));
    return () => {
      live = false;
    };
  }, [empty, threadId, checked, agent]);
  const pending = empty && !!threadId && checked !== threadId;
  return <CopilotChatView {...props} isConnecting={props.isConnecting || pending} hasExplicitThreadId={false} />;
}

function Welcome({ input }: { input: React.ReactElement }) {
  const ask = useAsk();
  return (
    <div className="mx-auto flex w-full max-w-2xl flex-1 flex-col justify-center px-1 pt-10 pb-16">
      <h2 className="text-[1.75rem] leading-tight font-semibold tracking-[-0.02em] text-balance text-ink">
        Where are you headed?
      </h2>
      <p className="mt-2 max-w-[60ch] text-[0.9375rem] leading-relaxed text-pretty text-muted">
        Describe the trip in your own words. TripMate searches live fares and hotels, applies your travel policy, and
        asks you before anything is booked or paid.
      </p>
      <div className="mt-6">{input}</div>
      <ul className="mt-4 grid gap-2 sm:grid-cols-2" aria-label="Example requests">
        {EXAMPLES.map(({ icon: Icon, text }) => (
          <li key={text}>
            <button
              type="button"
              onClick={() => void ask(text)}
              className="flex h-full w-full items-start gap-3 rounded-xl border border-line bg-raised px-3.5 py-3 text-left text-sm leading-snug text-ink transition-colors duration-150 ease-out hover:border-accent/50 hover:bg-accent-wash"
            >
              <Icon aria-hidden className="mt-0.5 size-4 shrink-0 text-accent" strokeWidth={1.75} />
              <span>{text}</span>
            </button>
          </li>
        ))}
      </ul>
    </div>
  );
}

const TABS = [
  { id: "chat", label: "Chat", icon: MessagesSquare },
  { id: "trips", label: "My Trips", icon: Ticket },
  { id: "prefs", label: "Preferences", icon: SlidersHorizontal },
] as const;
type Tab = (typeof TABS)[number]["id"];

function Tabs({ tab, onChange }: { tab: Tab; onChange: (t: Tab) => void }) {
  return (
    <div role="tablist" aria-label="Views" className="flex gap-0.5 rounded-lg bg-sunken p-0.5">
      {TABS.map(({ id, label, icon: Icon }) => (
        <button
          key={id}
          type="button"
          role="tab"
          aria-selected={tab === id}
          onClick={() => onChange(id)}
          className={`flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm transition-colors duration-150 ease-out ${
            tab === id
              ? "bg-raised font-medium text-ink shadow-[0_1px_2px_oklch(0%_0_0/0.08)]"
              : "text-muted hover:text-ink"
          }`}
        >
          <Icon aria-hidden className="size-4" strokeWidth={1.75} />
          {label}
        </button>
      ))}
    </div>
  );
}

function initials(name: string) {
  const parts = name.replace(/@.*/, "").match(/\p{L}+/gu) ?? [];  // letters only: "Alice (test)" -> "AT"
  return ((parts[0]?.[0] ?? "") + (parts[1]?.[0] ?? "")).toUpperCase() || "?";
}

function Shell({ userName, admin, onNewChat }: { userName: string; admin: boolean; onNewChat: () => void }) {
  const router = useRouter();
  const [tab, setTab] = useState<Tab>("chat");
  const ask = useAsk();
  return (
    <div className="flex h-dvh flex-col bg-surface text-ink">
      <header className="border-b border-line">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5">
          <Link href="/" className="flex items-center gap-2 rounded-md">
            <span className="grid size-8 place-items-center rounded-lg bg-accent text-white dark:text-[oklch(17%_0.006_260)]">
              <Plane aria-hidden className="size-4 -rotate-45" strokeWidth={2} />
            </span>
            <span className="text-[0.9375rem] font-semibold tracking-[-0.01em]">TripMate</span>
          </Link>
          <nav className="order-last w-full sm:order-none sm:ml-4 sm:w-auto" aria-label="Views">
            <Tabs tab={tab} onChange={setTab} />
          </nav>
          <div className="ml-auto flex items-center gap-1.5">
            <button
              type="button"
              title="New chat"
              aria-label="New chat"
              onClick={onNewChat}
              className="grid size-9 place-items-center rounded-lg text-muted transition-colors hover:bg-sunken hover:text-ink"
            >
              <SquarePen aria-hidden className="size-4" strokeWidth={1.75} />
            </button>
            <NotificationBell />
            {admin && (
              <a
                href="/admin"
                className="flex h-9 items-center gap-1.5 rounded-lg px-2.5 text-sm text-muted transition-colors hover:bg-sunken hover:text-ink"
              >
                <FlaskConical aria-hidden className="size-4" strokeWidth={1.75} />
                <span className="hidden md:inline">Scenarios</span>
              </a>
            )}
            <span className="mx-1 h-5 w-px bg-line" aria-hidden />
            <span className="flex items-center gap-2 pr-1 text-sm">
              <span
                aria-hidden
                className="grid size-7 place-items-center rounded-full bg-accent-wash text-xs font-semibold text-accent"
              >
                {initials(userName)}
              </span>
              <span className="hidden max-w-40 truncate md:inline">{userName}</span>
            </span>
            <button
              type="button"
              title="Sign out"
              aria-label="Sign out"
              onClick={async () => {
                await authClient.signOut();
                router.replace("/login");
              }}
              className="grid size-9 place-items-center rounded-lg text-muted transition-colors hover:bg-sunken hover:text-ink"
            >
              <LogOut aria-hidden className="size-4" strokeWidth={1.75} />
            </button>
          </div>
        </div>
      </header>
      <main className="mx-auto flex min-h-0 w-full max-w-3xl flex-1 flex-col px-4">
        <ApprovalInterrupt />
        <ContinueFromClaude />
        {/* The chat stays mounted so a conversation survives a look at My Trips. */}
        <div className={tab === "chat" ? "flex min-h-0 flex-1 flex-col" : "hidden"}>
          <CopilotChat
            className="min-h-0 flex-1"
            chatView={ChatView}
            welcomeScreen={Welcome}
            labels={{ chatInputPlaceholder: "Where to, and when?" }}
            messageView={{ assistantMessage: { markdownRenderer: ReceiptAwareMarkdown } }}
          />
        </div>
        {tab === "prefs" && <div className="py-6"><Preferences /></div>}
        {tab === "trips" && (
          <div className="py-6">
            <MyTrips
              onAsk={(text) => {
                setTab("chat");
                void ask(text);
              }}
            />
          </div>
        )}
      </main>
    </div>
  );
}

// The chat's thread id, per user in this browser, so a reload reopens the same conversation (the server checks that
// the thread is this user's). "New chat" starts a fresh one.
function threadKey(userId: string) {
  return `tripmate-thread:${userId}`;
}

function savedThread(userId: string) {
  const saved = localStorage.getItem(threadKey(userId));
  if (saved) return saved;
  const id = crypto.randomUUID();
  localStorage.setItem(threadKey(userId), id);
  return id;
}

export function TripMateApp({ userId, userName, admin = false }: { userId: string; userName: string; admin?: boolean }) {
  // CopilotKit makes random ids on render: mount client-side only so nothing random is prerendered.
  const mounted = useSyncExternalStore(noop, () => true, () => false);
  const [threadId, setThreadId] = useState<string | null>(null);
  if (!mounted) return <div className="h-dvh bg-surface" aria-busy="true" aria-label="Loading TripMate" />;
  const current = threadId ?? savedThread(userId);
  const newChat = () => {
    const id = crypto.randomUUID();
    localStorage.setItem(threadKey(userId), id);
    setThreadId(id);
  };
  return (
    <CopilotKit key={current} runtimeUrl="/api/copilotkit">
      <CopilotChatConfigurationProvider threadId={current} hasExplicitThreadId>
        <Shell userName={userName} admin={admin} onNewChat={newChat} />
      </CopilotChatConfigurationProvider>
    </CopilotKit>
  );
}
