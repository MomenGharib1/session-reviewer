# Frontend

Next.js (App Router) + Tailwind. Two pages:

- `/` — paste a recording URL + pick a language, submit.
- `/sessions/[id]` — polls the backend every 4s, shows a progress stepper while processing, then renders the full QA report.

## Design system

Signature element is the **score waveform** (`components/ScoreWaveform.tsx`) — each rubric score renders as an audio-waveform-style bar instead of a generic progress bar, since the product's whole job is turning speech into structured signal. Colors shift by tier (teal ≥8, amber 5-7, brick-red <5) so a QA manager can scan a report for weak spots at a glance.

| Token | Value | Use |
|---|---|---|
| `paper` | `#F5F6F4` | page background |
| `ink` | `#14171C` | text, dark sections |
| `signal` | `#2F6F5E` | primary accent, high scores |
| `warn` | `#C97A2B` | mid scores |
| `alert` | `#B44B3F` | low scores, errors |

Type: `Space Grotesk` (display/headings), `Inter` (body), `JetBrains Mono` (timestamps, transcript quotes, scores) — the mono face nods to the coding-academy audience and doubles as a "raw data" visual cue for anything sourced directly from the transcript.

## Setup

```bash
cd frontend
npm install
cp .env.local.example .env.local
# point NEXT_PUBLIC_API_URL at your backend if not localhost:8000
npm run dev
```

Open http://localhost:3000. Backend must be running (see `../backend/README.md`) for the form to actually submit anything.

### Low-memory machines: run production, not `npm run dev`

`next dev` recompiles pages on demand in worker threads and is memory-hungry. On a
constrained box (e.g. ~8GB RAM already running the Celery worker + torch + a
browser), those compile workers get starved and killed, and the dev server dies
with:

```
Error: Jest worker encountered N child process exceptions, exceeding retry limit
```

The page then 500s. This is a RAM problem, not a code bug. Run a production build
instead — it has no per-request compile workers and uses a fraction of the memory
(~60MB vs a crashing dev server), and it's what you want anyway when *using* the
app rather than editing it:

```bash
npm run build     # once, and again after any frontend change
npm run start     # serves the prebuilt app on :3000
```

## Notes

- This couldn't be run/screenshotted in the environment it was built in (no network access for `npm install`) — worth a once-over in your browser to catch anything that doesn't render as intended, especially the waveform bar alignment at small screen widths.
- No auth on the frontend, matching the backend's current MVP state — anyone with the URL can submit sessions.
- The `/sessions/[id]` page polls on a plain `setInterval`; fine at this scale, swap for a WebSocket or SSE stream if you want live progress-within-a-stage later instead of just stage-level status.
