import { forward } from "@/lib/agent-api";

export async function DELETE(request: Request, { params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  if (!/^\d+$/.test(id)) return Response.json({ error: "bad id" }, { status: 400 });
  return forward(request, `/memories/${id}`, "DELETE");
}
