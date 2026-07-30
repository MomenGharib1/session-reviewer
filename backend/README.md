# Backend

FastAPI + Celery + PostgreSQL + Redis. Two moving parts:

1. **API** (`main.py`) — accepts a session URL, creates a DB row, enqueues a job, and lets the frontend poll for status/results.
2. **Worker** (`services/jobs/tasks.py`) — actually does the work: download → transcribe/diarize (transcriber module) → LLM analysis (review_engine module) → save report.

The API never blocks on processing — a request to `POST /api/sessions` returns in milliseconds, the real work happens in the Celery worker process.

## Setup

```bash
cd backend
python3 -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate

pip install -r requirements.txt
pip install -r services/transcriber/requirements.txt

cp .env.example .env
# fill in LLM_API_KEY, HF_TOKEN, and adjust DATABASE_URL/REDIS_URL if not using defaults
```

`.env` is loaded by `config.py` at import time, so both the API and the worker
pick it up automatically. A real environment variable always wins over the file.

### If the transcriber install fails on `antlr4-python3-runtime`

```
Built wheel for antlr4-python3-runtime is invalid: Wheel has unexpected file name:
expected 'antlr4-python3-runtime', got 'unknown'
```

`whisperx` → `pyannote.audio` → `omegaconf` pins `antlr4-python3-runtime==4.9.3`,
whose `setup.py` doesn't declare its name in a way setuptools ≥66 understands, so
pip rejects the wheel it builds. Build that one package against an older
setuptools, then restore:

```bash
pip install "setuptools<66" wheel
pip install --no-build-isolation "antlr4-python3-runtime==4.9.3"
pip install "setuptools>=78"          # torch requires >=77.0.3
pip install -r services/transcriber/requirements.txt
```

You'll also need PostgreSQL and Redis running locally (or point `DATABASE_URL`/`REDIS_URL` at hosted instances — the free tiers at Neon and Upstash work and need no local install, which is handy if you can't run Docker):

```bash
# quickest way to get both for local dev, if you have Docker:
docker run -d --name pg -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=session_reviewer -p 5432:5432 postgres:16
docker run -d --name redis -p 6379:6379 redis:7
```

## Migrate

Schema is owned by Alembic (`backend/migrations/`). Run this once before first
boot, and after any pull that adds a migration:

```bash
alembic upgrade head          # from session-reviewer/, not backend/
```

The app does **not** create tables on startup — schema changes are a deliberate,
reviewable, reversible step. Useful commands:

```bash
alembic current                              # what revision is this DB on?
alembic revision --autogenerate -m "..."     # after editing models.py — always read the generated file
alembic downgrade -1                         # roll back one revision
alembic stamp head                           # existing DB from the old create_all path: adopt without re-creating
```

## Run

Two processes, both from the `session-reviewer/` directory (one level above `backend/`) so the `backend.*` import paths resolve:

```bash
# Terminal 1 — API
uvicorn backend.main:app --reload --port 8000

# Terminal 2 — worker
celery -A backend.services.jobs.celery_app worker --loglevel=info
```

**On Windows**, add `--pool=solo` to the worker command. Celery's default
prefork pool relies on `fork()` and does not work on Windows; without it the
worker either dies on startup or accepts tasks and never runs them.

### Hosted Redis (Upstash etc.) — `rediss://` URLs

A TLS Redis URL needs an explicit cert policy or Celery refuses to start:

```
ValueError: A rediss:// URL must have parameter ssl_cert_reqs ...
```

Append `?ssl_cert_reqs=required`:

```
REDIS_URL=rediss://default:<password>@<host>.upstash.io:6379?ssl_cert_reqs=required
```

Use the lowercase `required`, **not** `CERT_REQUIRED`. Celery accepts either,
but redis-py accepts only `required`/`optional`/`none` and fails with
"Invalid SSL Certificate Requirements Flag" on the `CERT_*` form — and both
libraries parse this same URL. Prefer `required` over `none`: hosted providers
serve valid public certs, and `none` disables the verification TLS exists for.

## Auth

Every `/api/sessions` route requires an `X-API-Key` header; `/health` is public.
Mint a key:

```bash
python -m backend.cli create-key --name frontend   # prints the key ONCE
python -m backend.cli list-keys
python -m backend.cli revoke-key --prefix sr_AbC12xyz
```

Only a SHA-256 hash of each key is stored, so a lost key can't be recovered —
mint a replacement and revoke the old one. Revocation takes effect on the next
request.

`AUTH_ENABLED=false` in `.env` disables the check entirely. That's for
throwaway local runs only; the API logs a warning at boot when it's off.

## Try it

```bash
curl -X POST http://localhost:8000/api/sessions \
  -H "Content-Type: application/json" \
  -H "X-API-Key: sr_..." \
  -d '{"url": "https://ischool-zoom-recordings.s3.../recording.mp4", "language": "english"}'
# -> {"session_id": "...", "status": "queued"}

curl -H "X-API-Key: sr_..." http://localhost:8000/api/sessions/<session_id>
# poll this until status == "complete" (or "failed", check error_message)
```

## API surface

| Method | Path | Auth | Purpose |
|---|---|---|---|
| POST | `/api/sessions` | `X-API-Key` | Submit a recording URL + language, returns `session_id` |
| GET | `/api/sessions/{id}` | `X-API-Key` | Status + full report once complete |
| GET | `/api/sessions?limit=50` | `X-API-Key` | Recent sessions (for a future history/dashboard view) |
| GET | `/health` | public | Liveness check |

## Choosing an LLM provider

`LLM_PROVIDER=gemini` (default) uses Gemini's free tier — good for MVP validation, but rate-limited. `LLM_PROVIDER=anthropic` uses Claude via forced tool-use for structured output, more reliable and higher quality, costs per token. Both are enforced into the same JSON schema (`review_engine/schemas.py`) so switching providers doesn't change anything downstream.

## What's deliberately not here yet

- **User accounts** — API keys authenticate a *caller*, not a *person*. There's no `instructor_id`, so every key sees every session. The `api_keys` table is where that FK attaches when instructor accounts land; until then don't hand keys to people who shouldn't see all sessions.
- **Key scoping / rate limiting** — a valid key can do anything any other valid key can, as often as it likes.
- **Fine-grained job progress** — status only shows `downloading` / `transcribing` / `analyzing`, not percent-complete within each stage. Fine for a spinner, not enough for a progress bar.
- **Company-specific rubrics, AI chat, PDF export** — all in the original spec's "Future Features," and all layer cleanly on top of `ReportRecord.raw_report_json` once you get there.
