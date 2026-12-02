import { forward } from "@/lib/agent-api";

export const GET = (request: Request) => forward(request, "/notifications");
