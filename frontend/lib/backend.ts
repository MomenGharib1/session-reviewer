/**
 * Server-only helper for talking to the FastAPI backend.
 *
 * Why this exists: the backend now requires an X-API-Key header, and the
 * pages that call it are client components. Anything the browser needs is
 * necessarily public — a NEXT_PUBLIC_ API key would ship in the JS bundle
 * for anyone to read. So the browser talks to Next's own /api routes, and
 * only this module (which runs on the server) holds the real key.
 *
 * Importing this from a client component is a build error, by design.
 */
import "server-only";

const BACKEND_URL = process.env.BACKEND_API_URL || "http://localhost:8000";
const API_KEY = process.env.SESSION_REVIEWER_API_KEY;

export async function backendFetch(path: string, init?: RequestInit): Promise<Response> {
  if (!API_KEY) {
    throw new Error(
      "SESSION_REVIEWER_API_KEY is not set. Mint one with `python -m backend.cli create-key --name frontend` and add it to frontend/.env.local"
    );
  }

  return fetch(`${BACKEND_URL}${path}`, {
    ...init,
    headers: {
      ...init?.headers,
      "X-API-Key": API_KEY,
    },
    cache: "no-store",
  });
}

/**
 * Forward a backend response to the browser as-is, minus the body-shape
 * guessing. Backend error details are passed through so the existing UI
 * error states keep working.
 */
export async function forward(res: Response): Promise<Response> {
  const body = await res.text();
  return new Response(body, {
    status: res.status,
    headers: { "Content-Type": res.headers.get("Content-Type") || "application/json" },
  });
}
