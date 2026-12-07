import { forward } from "@/lib/agent-api";

// The chat's history from the Python checkpoint (owner only), for when this server's in-memory copy is gone.
export async function GET(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^[A-Za-z0-9_-]{8,64}$/.test(id)) return Response.json({ error: "bad id" }, { status: 400 });
  return forward(request, `/threads/${id}/messages`);
}
