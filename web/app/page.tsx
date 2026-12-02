import { headers } from "next/headers";
import { redirect } from "next/navigation";
import { TripMateApp } from "@/components/TripMateApp";
import { auth } from "@/lib/auth";

export default async function Home() {
  const session = await auth.api.getSession({ headers: await headers() });
  if (!session) redirect("/login");
  return <TripMateApp userName={session.user.name || session.user.email} />;
}
