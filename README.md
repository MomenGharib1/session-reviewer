# AI Session Reviewer

Automated QA review for recorded teaching sessions. Paste a recording URL,
get a scored report back — no manual review.

```
session-reviewer/
  backend/     FastAPI + Celery + PostgreSQL + Redis — see backend/README.md
  frontend/    Next.js + Tailwind             — see frontend/README.md
```

## Quickest path to a working local demo

```bash
# 1. Infra
docker run -d --name pg -e POSTGRES_PASSWORD=postgres -e POSTGRES_DB=session_reviewer -p 5432:5432 postgres:16
docker run -d --name redis -p 6379:6379 redis:7

# 2. Backend
cd backend
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt -r services/transcriber/requirements.txt
cp .env.example .env   # fill in LLM_API_KEY + HF_TOKEN
cd ..

# 3. Schema + an API key (both from session-reviewer/)
alembic upgrade head
python -m backend.cli create-key --name frontend   # prints the key ONCE — copy it

# 4. Backend processes (2 terminals, both from session-reviewer/)
uvicorn backend.main:app --reload --port 8000              # terminal A
celery -A backend.services.jobs.celery_app worker -l info  # terminal B

# 5. Frontend
cd frontend
npm install
cp .env.local.example .env.local   # paste the key as SESSION_REVIEWER_API_KEY
npm run dev
```

Open http://localhost:3000, paste a session URL, watch it move through
queued → downloading → transcribing → analyzing → complete.

You also need **ffmpeg** on your PATH (`ffmpeg` *and* `ffprobe` — the pipeline
shells out to both). It's a system binary, not a pip package.

### Hardware note

The `.env.example` transcription defaults (`large-v3` / `cuda` / `float16`)
assume a ~10GB-VRAM GPU. On a consumer GPU or CPU-only machine set
`WHISPER_MODEL=small`, `DEVICE=cpu`, `COMPUTE_TYPE=int8` instead — slower, but
it runs. Budget ~4GB of disk for the ML deps and models on top of the repo.

## What's built so far

- **Transcription pipeline** (`backend/services/transcriber/`) — download (direct URL, Google Drive, S3 pre-signed, generic yt-dlp fallback; Zoom/Teams API stubs) → FFmpeg audio extraction → WhisperX transcription + diarization
- **Review engine** (`backend/services/review_engine/`) — LLM analysis against the QA rubric, structured output via Gemini or Claude, evidence-grounded scoring
- **Job orchestration** (`backend/services/jobs/`) — Celery task chaining transcription → analysis → persistence
- **API** (`backend/api/`, `backend/main.py`) — submit a session, poll for status/report
- **Auth** (`backend/auth.py`, `backend/cli.py`) — `X-API-Key` on every `/api/sessions` route, keys stored hashed, minted/revoked via CLI
- **Migrations** (`backend/migrations/`) — Alembic owns the schema; the app never touches DDL at runtime
- **Frontend** (`frontend/`) — submission form, live status stepper, full report view with the waveform scoring visualization. Talks to the backend through its own `/api` route handlers so the API key stays server-side.

## How it works

See **[WORKFLOW.md](WORKFLOW.md)** — the full end-to-end walkthrough: what happens
after you submit a URL, which Whisper model runs for English vs Arabic, how
speakers are attributed, where every piece of data is stored, and the design
decisions behind the pipeline.

## Where this goes next

See **[NEXT-PHASE.md](NEXT-PHASE.md)** — measured performance breakdown, why
diarization is 73% of the runtime, the ranked options for speeding it up, and
the hard-coded 3600s limits that break on sessions over an hour.

## What's not built yet (see individual READMEs for details)

- User accounts (API keys authenticate a caller, not a person — every key sees every session)
- Dashboard / instructor history / analytics (spec's "Future Analytics" and "Dashboard" sections)
- Company-specific rubrics, AI chat on reports, PDF export, session comparison
- Official Zoom/Teams OAuth API wiring (currently raises a clear `NotImplementedError` with setup instructions rather than scraping)
