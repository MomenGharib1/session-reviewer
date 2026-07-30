import { NextRequest } from "next/server";

import { backendFetch, forward } from "@/lib/backend";

// Proxy for GET /api/sessions (the list).
//
// This lives at /api/sessions/list rather than /api/sessions because the
// latter's directory already owns POST, and its [id] child would swallow a
// bare GET. Keeping the list on its own path avoids that collision.
export async function GET(request: NextRequest) {
  const limit = request.nextUrl.searchParams.get("limit") ?? "50";

  // Clamp rather than forward whatever arrives: this is a user-controlled
  // value that becomes a query against every session row.
  const n = Number(limit);
  const safeLimit = Number.isFinite(n) ? Math.min(Math.max(Math.trunc(n), 1), 100) : 50;

  try {
    const res = await backendFetch(`/api/sessions?limit=${safeLimit}`);
    return forward(res);
  } catch (err) {
    console.error("GET /api/sessions list proxy failed:", err);
    return Response.json({ detail: "Could not reach the review service." }, { status: 502 });
  }
}
