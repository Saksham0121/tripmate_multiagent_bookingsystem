import { createHmac } from "node:crypto";
import { auth, type Session } from "@/lib/auth";

// Server-only: calls to the Python API carry a short-lived identity token for the verified user. Never sent to the
// browser.
export const AGENT_URL = process.env.TRIPMATE_AGENT_URL ?? "http://localhost:8765/agent";
export const API_BASE = AGENT_URL.replace(/\/agent$/, "");
const IDENTITY_TTL_S = 60; // must not exceed IDENTITY_TTL_S in tripmate/shared/auth.py

const b64url = (data: string | Buffer) => Buffer.from(data).toString("base64url");

// HS256 JWT naming the signed-in user, keyed with INTERNAL_API_TOKEN (checked by tripmate/shared/auth.py). The user
// and email travel inside the signature, so a leaked token works for one user for a minute, not for everyone.
export function identityToken(session: Session, now = Math.floor(Date.now() / 1000)): string {
  const secret = process.env.INTERNAL_API_TOKEN;
  if (!secret || secret.length < 32) throw new Error("INTERNAL_API_TOKEN must be set (32+ chars)");
  const header = b64url(JSON.stringify({ alg: "HS256", typ: "JWT" }));
  const claims = b64url(JSON.stringify({
    iss: "tripmate-web", aud: "tripmate-api", sub: session.user.id, email: session.user.email,
    iat: now, exp: now + IDENTITY_TTL_S,
  }));
  const signature = createHmac("sha256", secret).update(`${header}.${claims}`).digest("base64url");
  return `${header}.${claims}.${signature}`;
}

export function internalHeaders(session: Session): Record<string, string> {
  return { authorization: `Bearer ${identityToken(session)}` };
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
