import { HttpAgent } from "@ag-ui/client";
import { CopilotRuntime, createCopilotRuntimeHandler } from "@copilotkit/runtime/v2";
import { AGENT_URL, internalHeaders } from "@/lib/agent-api";
import { auth } from "@/lib/auth";

// The browser only talks to this route. It checks the session, then calls the Python agent with the verified user
// id and the internal token (both stay server-side).
// Chat replay comes from the default InMemoryAgentRunner, which scopes threads to the identifyUser id.
// shortcut: history lives in the web server's memory; survives reloads, not web restarts; upgrade: persistent agent runner
const runtime = new CopilotRuntime({
  agents: async ({ request }) => {
    const session = await auth.api.getSession({ headers: request.headers });
    if (!session) throw new Error("unauthenticated"); // unreachable: checked in the handler below
    return { default: new HttpAgent({ url: AGENT_URL, headers: internalHeaders(session) }) };
  },
  identifyUser: async (request) => {
    const session = await auth.api.getSession({ headers: request.headers });
    if (!session) throw new Error("unauthenticated");
    return { id: session.user.id, name: session.user.name };
  },
});

const handler = createCopilotRuntimeHandler({ runtime, basePath: "/api/copilotkit" });

async function guarded(request: Request) {
  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return Response.json({ error: "sign in required" }, { status: 401 });
  return handler(request);
}

export const GET = guarded;
export const POST = guarded;
