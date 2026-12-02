import type { Session } from "@/lib/auth";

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
