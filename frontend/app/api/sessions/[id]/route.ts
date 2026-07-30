import { NextRequest } from "next/server";

import { backendFetch, forward } from "@/lib/backend";

// Proxy for GET /api/sessions/{id} — the endpoint the session page polls.
export async function GET(
  _request: NextRequest,
  { params }: { params: { id: string } }
) {
  // The id lands in a URL path, so refuse anything that isn't the UUID the
  // backend hands out rather than passing traversal attempts upstream.
  if (!/^[0-9a-fA-F-]{36}$/.test(params.id)) {
    return Response.json({ detail: "Invalid session id." }, { status: 400 });
  }

  try {
    const res = await backendFetch(`/api/sessions/${params.id}`);
    return forward(res);
  } catch (err) {
    console.error(`GET /api/sessions/${params.id} proxy failed:`, err);
    return Response.json({ detail: "Could not reach the review service." }, { status: 502 });
  }
}
