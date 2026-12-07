"use client";

import { useState } from "react";
import { authClient } from "@/lib/auth-client";

export default function LoginPage() {
  const [mode, setMode] = useState<"signin" | "signup">("signin");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(form: FormData) {
    setBusy(true);
    setError(null);
    const email = String(form.get("email"));
    const password = String(form.get("password"));
    const res =
      mode === "signup"
        ? await authClient.signUp.email({ email, password, name: String(form.get("name") || email.split("@")[0]) })
        : await authClient.signIn.email({ email, password });
    if (res.error) {
      setError(res.error.message ?? "Something went wrong");
      setBusy(false);
      return;
    }
    // Always back to "/" (no redirect parameter, so no open redirect); only a request from Claude rides along.
    const from = new URLSearchParams(window.location.search);
    const keep = new URLSearchParams();
    if (from.get("ask")) keep.set("ask", from.get("ask")!.slice(0, 500));
    if (from.get("pick")) keep.set("pick", from.get("pick")!.slice(0, 200));
    // Full navigation: router.replace + refresh raced (refresh re-fetched /login and cancelled the move).
    window.location.replace(keep.size ? `/?${keep}` : "/");
  }

  const field =
    "w-full rounded-lg border border-line bg-surface px-3 py-2 text-sm text-ink";
  return (
    <main className="flex min-h-dvh items-center justify-center bg-surface px-4">
      <form action={submit} className="w-full max-w-sm space-y-4 rounded-2xl border border-line bg-raised p-6 text-ink">
        <div>
          <h1 className="text-lg font-semibold text-ink">TripMate</h1>
          <p className="text-sm text-muted">
            {mode === "signin" ? "Sign in to plan and book trips." : "Create an account."}
          </p>
        </div>
        {mode === "signup" && (
          <label className="block text-sm">
            Name
            <input name="name" autoComplete="name" className={`${field} mt-1`} />
          </label>
        )}
        <label className="block text-sm">
          Email
          <input name="email" type="email" required autoComplete="email" className={`${field} mt-1`} />
        </label>
        <label className="block text-sm">
          Password
          <input
            name="password"
            type="password"
            required
            minLength={8}
            autoComplete={mode === "signin" ? "current-password" : "new-password"}
            className={`${field} mt-1`}
          />
        </label>
        {error && (
          <p role="alert" className="rounded bg-red-50 p-2 text-sm text-red-800">
            {error}
          </p>
        )}
        <button
          type="submit"
          disabled={busy}
          className="w-full rounded-lg bg-blue-600 px-4 py-2 text-sm font-medium text-white hover:bg-blue-700 disabled:opacity-50"
        >
          {mode === "signin" ? "Sign in" : "Create account"}
        </button>
        <button
          type="button"
          onClick={() => setMode(mode === "signin" ? "signup" : "signin")}
          className="w-full text-sm text-blue-700 hover:underline dark:text-blue-400"
        >
          {mode === "signin" ? "New here? Create an account" : "Have an account? Sign in"}
        </button>
      </form>
    </main>
  );
}
