import { NextRequest } from "next/server";

import { backendFetch, forward } from "@/lib/backend";

// Proxy for POST /api/sessions. The browser posts here; this handler adds the
// API key server-side and forwards to FastAPI.
export async function POST(request: NextRequest) {
  let payload: unknown;
  try {
    payload = await request.json();
  } catch {
    return Response.json({ detail: "Expected a JSON body." }, { status: 400 });
  }

  try {
    const res = await backendFetch("/api/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    return forward(res);
  } catch (err) {
    // A missing key or an unreachable backend — don't leak the message to the
    // browser, but make it findable in the server log.
    console.error("POST /api/sessions proxy failed:", err);
    return Response.json({ detail: "Could not reach the review service." }, { status: 502 });
  }
}
