import { HttpAgent } from "@ag-ui/client";
import { CopilotRuntime, createCopilotRuntimeHandler } from "@copilotkit/runtime/v2";

// The browser only talks to this route; the Python agent URL and its secrets stay server-side.
const runtime = new CopilotRuntime({
  agents: {
    default: new HttpAgent({ url: process.env.TRIPMATE_AGENT_URL ?? "http://localhost:8765/agent" }),
  },
});

const handler = createCopilotRuntimeHandler({ runtime, basePath: "/api/copilotkit" });

export async function GET(request: Request) {
  return handler(request);
}

export async function POST(request: Request) {
  return handler(request);
}
