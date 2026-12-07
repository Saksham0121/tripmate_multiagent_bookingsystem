import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { TripMateApp } from "@/components/TripMateApp";
import { isAdmin } from "@/lib/agent-api";
import { auth } from "@/lib/auth";

// The session decides what renders (chat or redirect to /login), so this route renders per request.
export const instant = false;

export default async function Home({ searchParams }: { searchParams: Promise<{ ask?: string | string[] }> }) {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) {
    // Keep a request handed over from Claude (MCP server) through sign-in: only its text, never a URL.
    const { ask } = await searchParams;
    redirect(typeof ask === "string" && ask ? `/login?ask=${encodeURIComponent(ask.slice(0, 500))}` : "/login");
  }
  return <TripMateApp userName={session.user.name || session.user.email} admin={isAdmin(session.user.email)} />;
}
