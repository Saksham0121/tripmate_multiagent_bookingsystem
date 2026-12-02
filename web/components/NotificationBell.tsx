"use client";

import { useCallback, useEffect, useRef, useState } from "react";

type Note = { id: number; title: string; body: string; read_at: string | null; created_at: string };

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
        className="relative rounded-lg border border-zinc-300 px-3 py-1.5 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
      >
        <span aria-hidden>🔔</span>
        {notes.unread > 0 && (
          <span className="absolute -right-1.5 -top-1.5 rounded-full bg-red-600 px-1.5 text-xs font-semibold text-white">
            {notes.unread}
          </span>
        )}
      </button>
      {open && (
        <div className="absolute right-0 z-10 mt-2 w-80 rounded-lg border border-zinc-200 bg-white p-2 text-sm shadow-lg dark:border-zinc-700 dark:bg-zinc-900">
          {notes.items.length === 0 ? (
            <p className="p-2 text-zinc-600 dark:text-zinc-400">No notifications yet.</p>
          ) : (
            <ul className="max-h-96 space-y-1 overflow-y-auto">
              {notes.items.map((n) => (
                <li key={n.id} className={`rounded p-2 ${n.read_at ? "" : "bg-blue-50 dark:bg-blue-950"}`}>
                  <span className="block font-medium">{n.title}</span>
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
