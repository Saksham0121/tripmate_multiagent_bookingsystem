import { auth, type Session } from "@/lib/auth";

// Server-only: calls to the Python API carry the internal token and the verified user. Never sent to the browser.
export const AGENT_URL = process.env.TRIPMATE_AGENT_URL ?? "http://localhost:8765/agent";
export const API_BASE = AGENT_URL.replace(/\/agent$/, "");

export function internalHeaders(session: Session): Record<string, string> {
  return {
    authorization: `Bearer ${process.env.INTERNAL_API_TOKEN}`,
    "x-tripmate-user": session.user.id,
    "x-tripmate-email": session.user.email,
  };
}

// Session-checked proxy to a Python endpoint for the signed-in user (the browser never calls Python directly).
export async function forward(request: Request, path: string, method: "GET" | "POST" | "DELETE" = "GET") {
  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return Response.json({ error: "sign in required" }, { status: 401 });
  const res = await fetch(`${API_BASE}${path}`, { method, headers: internalHeaders(session), cache: "no-store" });
  return new Response(await res.text(), { status: res.status, headers: { "content-type": "application/json" } });
}

export function isAdmin(email: string | undefined): boolean {
  // shortcut: allow-list in env; move to Better Auth roles when there is more than one admin
  const admins = (process.env.ADMIN_EMAILS ?? "").split(",").map((e) => e.trim().toLowerCase()).filter(Boolean);
  return !!email && admins.includes(email.toLowerCase());
}

// Admin-only proxy: the session must belong to an admin here AND Python re-checks the verified email.
export async function forwardAdmin(request: Request, path: string) {
  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return Response.json({ error: "sign in required" }, { status: 401 });
  if (!isAdmin(session.user.email)) return Response.json({ error: "admins only" }, { status: 403 });
  const init: RequestInit = { method: request.method, headers: internalHeaders(session), cache: "no-store" };
  if (request.method === "POST") {
    init.body = await request.text();
    (init.headers as Record<string, string>)["content-type"] = "application/json";
  }
  const res = await fetch(`${API_BASE}/admin/${path}`, init);
  return new Response(await res.text(), { status: res.status, headers: { "content-type": "application/json" } });
}
