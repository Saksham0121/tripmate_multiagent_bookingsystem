"use client";

import { Bell } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

type Note = { id: number; title: string; body: string; read_at: string | null; created_at: string };

const ago = new Intl.RelativeTimeFormat("en", { numeric: "auto" });
function timeAgo(iso: string): string {
  const s = (Date.parse(iso) - Date.now()) / 1000; // negative: in the past
  for (const [unit, size] of [["day", 86400], ["hour", 3600], ["minute", 60]] as const)
    if (Math.abs(s) >= size) return ago.format(Math.round(s / size), unit);
  return "just now";
}

// shortcut: polling every 10 s; switch to SSE if notifications need to be instant
export function NotificationBell() {
  const [notes, setNotes] = useState<{ items: Note[]; unread: number }>({ items: [], unread: 0 });
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!open) return;
    const outside = (e: MouseEvent) => !box.current?.contains(e.target as Node) && setOpen(false);
    const esc = (e: KeyboardEvent) => e.key === "Escape" && setOpen(false);
    document.addEventListener("mousedown", outside);
    document.addEventListener("keydown", esc);
    return () => {
      document.removeEventListener("mousedown", outside);
      document.removeEventListener("keydown", esc);
    };
  }, [open]);

  const load = useCallback(async () => {
    const r = await fetch("/api/notifications", { cache: "no-store" }).catch(() => null);
    if (r?.ok) setNotes(await r.json());
  }, []);

  useEffect(() => {
    const first = setTimeout(load, 0);
    const timer = setInterval(load, 10_000);
    return () => {
      clearTimeout(first);
      clearInterval(timer);
    };
  }, [load]);

  const toggle = async () => {
    setOpen((o) => !o);
    if (!open && notes.unread) {
      await fetch("/api/notifications/read", { method: "POST" });
      setNotes((n) => ({ ...n, unread: 0 }));
    }
  };

  return (
    <div className="relative" ref={box}>
      <button
        type="button"
        onClick={toggle}
        aria-label={`Notifications${notes.unread ? `, ${notes.unread} unread` : ""}`}
        aria-expanded={open}
        className="relative grid size-9 place-items-center rounded-lg text-muted transition-colors hover:bg-sunken hover:text-ink"
      >
        <Bell aria-hidden className="size-4" strokeWidth={1.75} />
        {notes.unread > 0 && (
          <span className="absolute top-1 right-1 grid h-4 min-w-4 place-items-center rounded-full bg-red-600 px-1 text-[0.625rem] font-semibold text-white tabular-nums">
            {notes.unread}
          </span>
        )}
      </button>
      {open && (
        <div className="fixed inset-x-4 top-14 z-10 rounded-xl sm:absolute sm:inset-x-auto sm:top-auto sm:right-0 sm:mt-2 sm:w-80 border border-line bg-raised p-2 text-sm text-ink shadow-[0_12px_32px_-8px_oklch(0%_0_0/0.25)]">
          <p className="px-2 pt-1 pb-2 text-xs font-medium tracking-wide text-muted uppercase">Notifications</p>
          {notes.items.length === 0 ? (
            <p className="p-2 text-zinc-600 dark:text-zinc-400">No notifications yet.</p>
          ) : (
            <ul className="max-h-96 space-y-1 overflow-y-auto">
              {notes.items.map((n) => (
                <li key={n.id} className={`rounded p-2 ${n.read_at ? "" : "bg-blue-50 dark:bg-blue-950"}`}>
                  <span className="flex items-baseline justify-between gap-2">
                    <span className="font-medium">{n.title}</span>
                    <time dateTime={n.created_at} className="shrink-0 text-xs text-muted" title={n.created_at}>
                      {timeAgo(n.created_at)}
                    </time>
                  </span>
                  <span className="block text-zinc-600 dark:text-zinc-400">{n.body}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
