import { API_BASE, internalHeaders } from "@/lib/agent-api";
import { auth } from "@/lib/auth";

// Forwards the demo checkout to the simulated gateway for the signed-in user's own order. In a real deployment the
// browser talks to the payment gateway (Razorpay Checkout) directly and this route does not exist.
export async function POST(request: Request) {
  const session = await auth.api.getSession({ headers: request.headers });
  if (!session) return Response.json({ error: "sign in required" }, { status: 401 });
  const { order_id, method, outcome } = await request.json();
  const res = await fetch(`${API_BASE}/sandbox-pay/checkout`, {
    method: "POST",
    headers: { "content-type": "application/json", ...internalHeaders(session) },
    body: JSON.stringify({ order_id, method, outcome }),
  });
  return new Response(await res.text(), { status: res.status, headers: { "content-type": "application/json" } });
}
