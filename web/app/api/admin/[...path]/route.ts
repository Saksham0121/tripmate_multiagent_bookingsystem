import { forwardAdmin } from "@/lib/agent-api";

type Ctx = { params: Promise<{ path: string[] }> };
const ALLOWED = /^(scenarios(\/[a-z_]+)?|audit|metrics)$/;

async function handle(request: Request, { params }: Ctx) {
  const path = (await params).path.join("/");
  if (!ALLOWED.test(path)) return Response.json({ error: "not found" }, { status: 404 });
  return forwardAdmin(request, path);
}

export const GET = handle;
export const POST = handle;
