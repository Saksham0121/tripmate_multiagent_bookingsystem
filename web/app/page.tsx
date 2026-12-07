import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { TripMateApp } from "@/components/TripMateApp";
import { isAdmin } from "@/lib/agent-api";
import { auth } from "@/lib/auth";

// The session decides what renders (chat or redirect to /login), so this route renders per request.
export const instant = false;

export default async function Home({
  searchParams,
}: {
  searchParams: Promise<{ ask?: string | string[]; pick?: string | string[] }>;
}) {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) {
    // Keep a request handed over from Claude (MCP server) through sign-in: its text and picks, never a URL.
    const { ask, pick } = await searchParams;
    const keep = new URLSearchParams();
    if (typeof ask === "string" && ask) keep.set("ask", ask.slice(0, 500));
    if (typeof pick === "string" && pick) keep.set("pick", pick.slice(0, 200));
    redirect(keep.size ? `/login?${keep}` : "/login");
  }
  return (
    <TripMateApp
      userId={session.user.id}
      userName={session.user.name || session.user.email}
      admin={isAdmin(session.user.email)}
    />
  );
}
