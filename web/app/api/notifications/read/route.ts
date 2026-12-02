import { forward } from "@/lib/agent-api";

export const POST = (request: Request) => forward(request, "/notifications/read", "POST");
