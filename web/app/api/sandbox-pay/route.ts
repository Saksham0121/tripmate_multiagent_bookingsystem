// Forwards the demo checkout to the simulated gateway. In a real deployment the browser talks to the
// payment gateway (Razorpay Checkout) directly and this route does not exist.
const API = (process.env.TRIPMATE_AGENT_URL ?? "http://localhost:8765/agent").replace(/\/agent$/, "");

export async function POST(request: Request) {
  const { order_id, method, outcome } = await request.json();
  const res = await fetch(`${API}/sandbox-pay/checkout`, {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify({ order_id, method, outcome }),
  });
  return new Response(await res.text(), { status: res.status, headers: { "content-type": "application/json" } });
}
