import { headers } from "next/headers";
import { notFound, redirect } from "next/navigation";
import { AdminPanel } from "@/components/AdminPanel";
import { isAdmin } from "@/lib/agent-api";
import { auth } from "@/lib/auth";

export const instant = false;

export default async function AdminPage() {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) redirect("/login");
  if (!isAdmin(session.user.email)) notFound(); // non-admins don't learn the panel exists
  return <AdminPanel />;
}
