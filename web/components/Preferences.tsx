"use client";

import { useEffect, useState } from "react";

type Memory = { id: number; kind: "preference" | "hotel_stay" | "trip"; content: string; created_at: string };
const KIND: Record<Memory["kind"], string> = { preference: "Preference", hotel_stay: "Past stay", trip: "Past trip" };

// What TripMate remembers (pgvector rows). Text is rendered as plain text; the user can delete any item.
export function Preferences() {
  const [items, setItems] = useState<Memory[] | null>(null);
  const [error, setError] = useState(false);

  useEffect(() => {
    fetch("/api/memories", { cache: "no-store" })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then(setItems)
      .catch(() => setError(true));
  }, []);

  const forget = async (id: number) => {
    const r = await fetch(`/api/memories/${id}`, { method: "DELETE" });
    if (r.ok) setItems((xs) => xs?.filter((m) => m.id !== id) ?? null);
  };

  if (error) return <p className="p-4 text-sm text-red-800">Couldn&apos;t load your preferences.</p>;
  if (!items) return <p className="p-4 text-sm">Loading…</p>;
  if (items.length === 0)
    return (
      <p className="p-4 text-sm">
        Nothing remembered yet. Tell me in the chat, e.g. &quot;From now on I prefer IndiGo and no red-eye flights&quot;.
      </p>
    );
  return (
    <ul className="space-y-2 overflow-y-auto py-4">
      {items.map((m) => (
        <li
          key={m.id}
          className="flex items-center gap-3 rounded-lg border border-zinc-200 bg-white p-3 text-sm text-zinc-900 dark:border-zinc-700 dark:bg-zinc-900 dark:text-zinc-100"
        >
          <span className="min-w-0 flex-1">
            <span className="block text-xs font-medium text-zinc-500">{KIND[m.kind]}</span>
            <span className="block">{m.content}</span>
          </span>
          <button
            type="button"
            onClick={() => forget(m.id)}
            className="rounded-lg border border-zinc-300 px-3 py-1.5 hover:bg-zinc-50 dark:border-zinc-700 dark:hover:bg-zinc-800"
          >
            Delete
          </button>
        </li>
      ))}
    </ul>
  );
}
