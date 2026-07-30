# How a session becomes a report

End-to-end walkthrough of what happens from the moment you paste a recording URL
until a scored QA report appears — every stage, which models run for English vs
Arabic, where each piece of data is stored, and why the pipeline is shaped the
way it is.

---

## The 10,000-foot view

```mermaid
flowchart TD
    A[Browser: paste URL + pick language] -->|POST /api/sessions| B[Next.js proxy route]
    B -->|adds X-API-Key, server-side| C[FastAPI]
    C --> D[(Postgres: create session row, status=QUEUED)]
    C --> E[[Redis: enqueue job]]
    C -.returns session_id instantly.-> A
    A -->|polls GET /api/sessions/id every 4s| C

    E --> F[Celery worker picks up job]
    F --> G[1. Download recording]
    G --> H[2. Extract audio to 16kHz mono WAV]
    H --> I[2b. Trim leading silence]
    I --> J[3. Transcribe with Whisper]
    J --> K[4. Attribute speakers]
    K --> L[5. Save transcript JSON]
    L --> M[6. LLM analysis: score vs rubric]
    M --> N[7. Translate Arabic evidence to English]
    N --> O[(Postgres: save report, status=COMPLETE)]
    O -.next poll sees COMPLETE.-> A
    A --> P[Browser renders the report]
```

The API call returns in **milliseconds** — it only creates a row and drops a job
on the queue. All the heavy work happens in a **background worker**, and the
browser finds out it's done by polling. That separation is the whole reason a
75-minute session doesn't tie up a web request.

---

## Stage 0 — Submitting (browser → API)

1. You paste a recording URL and pick a language (`auto` / `english` / `arabic`)
   on the home page, and hit **Analyze session**.
2. The browser calls the **Next.js app's own** `/api/sessions` route — *not* the
   FastAPI backend directly. That Next route (`frontend/app/api/sessions/route.ts`)
   runs on the server, attaches the secret `X-API-Key` header, and forwards to
   FastAPI. This keeps the API key off the browser entirely — it never ships in
   any JavaScript the user can read.
3. FastAPI (`backend/api/routes/sessions.py`) validates the language, creates a
   **`sessions` row** with `status=QUEUED`, and enqueues a Celery task
   `process_session(session_id)`. It returns `{session_id, status}` immediately.
4. The browser navigates to `/sessions/{id}` and starts **polling**
   `GET /api/sessions/{id}` every 4 seconds. Each poll shows the current status;
   the moment it reads `complete`, it renders the report.

**Status lifecycle** (the `sessions.status` column):

```
QUEUED → DOWNLOADING → TRANSCRIBING → ANALYZING → COMPLETE
                                              └──→ FAILED (with error_message)
```

---

## Stage 1 — Download (`services/transcriber/downloader.py`)

The worker resolves the URL to a local video file. `SessionDownloader` handles
several source types:

- **Direct file link** (e.g. an S3 pre-signed URL) — streamed to disk.
- **Google Drive** share links (via `gdown`).
- **Generic** fallback via `yt-dlp` (Dropbox, Vimeo, etc.).
- Zoom/Teams API hooks exist as stubs.

Guards: it checks the `content-type` looks like video (a 403/expired link often
returns HTML/XML with a 200), and enforces `MAX_DOWNLOAD_SIZE_MB` so a giant file
can't fill the disk.

**Stored:** `storage/raw_video/{session_id}.{ext}`

---

## Stage 2 — Extract audio (`services/transcriber/audio_extractor.py`)

FFmpeg pulls a **mono 16 kHz PCM WAV** — exactly what Whisper wants internally, so
no resampling later. It shells out to `ffmpeg` and `ffprobe` (both must be on PATH).

**Stored:** `storage/audio/{session_id}.wav`

---

## Stage 2b — Trim leading silence (same file)

Instructors open the room early and wait for the student, so recordings routinely
start with **15–20 minutes of dead air** (measured: 14–19 min on real sessions).
`find_first_speech()` runs FFmpeg `silencedetect` and returns the timestamp where
speech begins; `trim_leading_silence()` cuts everything before it.

Two things this buys:

- **Speed**: every downstream stage sees ~20% less audio.
- **A silent-recording guard**: if the *whole* file is below the silence
  threshold, it raises `SilentAudioError` in seconds — instead of a 10-minute
  transcription that returns nothing. (Real case: some Zoom `640x360` exports had
  a completely dead audio track at `-91 dB`.)

The number of seconds trimmed (`offset`) is **remembered** and added back to every
timestamp later, so a quote shown at `[24:12]` points at 24:12 of the *original*
recording — not the trimmed clip.

**Stored:** `storage/audio/{session_id}_trimmed.wav` (when trimming happens)

Config: `TRIM_LEADING_SILENCE`, `SILENCE_THRESHOLD_DB` (default `-35`),
`MIN_LEADING_SILENCE_SECONDS`.

---

## Stage 3 — Transcribe (`services/transcriber/transcribe.py`)

This is where **language routing** happens. The model is chosen by the requested
language (`_whisper_config_for`):

| Language | Model | Compute type | Extra |
|---|---|---|---|
| **English** (or auto) | `small` | `float16` (GPU) | — |
| **Arabic** | `large-v3` | `int8` (GPU) | Egyptian code-switch **priming prompt** |

Why the split:

- `small` is fast and accurate enough for English, and fits the GPU comfortably.
- Egyptian Arabic broke `small` — it garbled the dialect and mangled
  code-switching (an English "loop" spoken inside Arabic came out as `لوب`).
  `large-v3` transcribes the dialect correctly, and a short **priming prompt**
  (`درس برمجة بالمصري فيه كلمات إنجليزية زي loop و list...`) biases Whisper to keep
  code-switched English terms in Latin script. `large-v3` at `int8` is the
  version that fits the 4 GB card (~2.5 GB peak).

The engine underneath is **faster-whisper** (CTranslate2), via WhisperX.

**Robustness — GPU OOM → CPU fallback:** on a 4 GB card shared with the desktop,
whether the model fits depends on what else is using the GPU right now. If the GPU
throws an out-of-memory / CUDA error, transcription catches it, frees the card,
and **retries the same model on CPU** (slower, but it always finishes) rather than
failing the job. `BATCH_SIZE` (default `4`) is kept low deliberately — it's the
main driver of the transcription-time VRAM spike.

Only **one Whisper model is resident at a time** (a 4 GB card can't hold two);
switching language unloads the previous one first.

**Alignment** (wav2vec2 word-level timestamps) exists behind `ENABLE_ALIGNMENT`
but is **off** — nothing downstream reads word-level data, and it cost ~11% of
runtime.

---

## Stage 4 — Who is speaking? (`services/transcriber/attribute.py`)

Whisper gives *what* was said with timestamps, but not *who* said it. There are
two backends, selected by `DIARIZATION_BACKEND`:

- **`llm`** (current default) — the LLM reads the transcript and splits it into
  speaker **turns** (instructor vs student), from conversational context. A 1:1
  coding lesson makes this easy: the person giving instructions and asking
  guiding questions is the instructor.
- **`pyannote`** — acoustic diarization (pyannote.audio). Accurate but it was
  **~85% of total GPU runtime**, so on this hardware it's the slow path.

The `llm` backend is what makes a 60-minute session finish in ~10 minutes instead
of ~65 on this laptop, and it removes the HuggingFace-gated pyannote models from
the critical path entirely. Measured trade-off: it disagreed with pyannote on ~27%
of individual segments but produced an **identical report score**, because the
rubric reads the *shape* of the conversation, not per-second labels.

---

## Stage 5 — Save the transcript

The structured `Transcript` (segments with start/end/speaker/text, speaker stats,
duration) is written to disk as JSON before analysis. This is the artifact a
future "AI chat on the report" feature would read, and it's what let us re-run
analysis without re-transcribing during development.

**Stored:** `storage/transcripts/{session_id}.json`

If the transcript came out **empty** (silence that slipped past the trim guard),
`NoSpeechError` is raised here — the job fails cleanly rather than handing the LLM
an empty transcript and letting it *invent* a review of a session it never saw.

---

## Stage 6 — Analysis (`services/review_engine/`)

The transcript text is sent to **Gemini** with the QA rubric, using **structured
output** (a forced JSON schema) so the response always matches the `QAReport`
shape — not "please return JSON" prompting.

The rubric is 8 categories, each scored 0–10, plus an overall 0–100:

`greeting`, `engagement`, `teaching_quality`, `student_interaction`,
`communication`, `time_management`, `error_handling`, `homework`.

Each category also carries a `justification` and **evidence** — short verbatim
quotes from the transcript with speaker + `[MM:SS]`.

- **The report is always written in English**, whatever language the session was
  in. Prose (summary, strengths, weaknesses, recommendations, justifications) is
  English by instruction.
- **Provider**: Gemini by default (`LLM_PROVIDER=gemini`, free tier), with an
  Anthropic/Claude path available. The exact model is `LLM_MODEL`
  (e.g. `gemini-3.1-flash-lite`).
- The response is validated through pydantic; a malformed response retries once.

Quota/transient handling: a Gemini quota rejection raises a distinct
`LLMQuotaError` (retrying only makes it worse), while a transient 503 is retried.

---

## Stage 7 — Bilingual evidence (Arabic sessions)

For an English session, evidence quotes are already English — done. For an
**Arabic** session, the analysis model quotes the transcript **verbatim in Arabic**,
then a **dedicated translation pass** (`_ensure_english_evidence`) translates each
Arabic quote to English. Both are kept:

- `evidence[i]` — the English translation (the reading aid)
- `evidence_original[i]` — the original Arabic quote (the real evidence)

The report UI shows the Arabic quote with the English beneath it. This is a
separate, single-purpose LLM call because when the *analysis* model was asked to
translate inline, its "quote literally" instinct won and it pasted Arabic
verbatim; a call with one job does it reliably.

---

## Stage 8 — Persist & finish

The worker writes a **`reports` row** (overall score, summary, per-category scores,
strengths/weaknesses/recommendations, and the full report JSON), flips the session
to `status=COMPLETE`, and stops. The next browser poll sees `complete` and fetches
the report via `GET /api/sessions/{id}`, which assembles the DTO from the stored
JSON and renders it.

If anything failed along the way, the session is set to `FAILED` with a readable
`error_message`, which the UI shows directly.

---

## Where everything is stored

| Data | Location | Notes |
|---|---|---|
| Raw video | `storage/raw_video/{id}.{ext}` | Local disk; deleted if `DELETE_INTERMEDIATE_FILES=true` |
| Extracted audio | `storage/audio/{id}.wav` (+ `_trimmed.wav`) | 16 kHz mono PCM |
| Transcript | `storage/transcripts/{id}.json` | The structured `Transcript` |
| Session + report rows | **Postgres** (Neon) — `sessions`, `reports` | Schema owned by Alembic migrations |
| API keys | **Postgres** — `api_keys` | Stored as SHA-256 hashes, never plaintext |
| Job queue + results | **Redis** (Upstash) | Celery broker + result backend |
| ML model weights | `~/.cache/huggingface`, `~/.cache/torch` | Downloaded once, cached |

Three DB tables: **`sessions`** (job lifecycle), **`reports`** (the LLM output,
one-to-one with a session), **`api_keys`** (auth). Schema changes go through
`alembic upgrade head`, never `create_all`.

---

## The moving parts (processes you run)

| Process | Command (from `session-reviewer/`) | Job |
|---|---|---|
| **API** | `uvicorn backend.main:app --port 8000` | Accepts submissions, serves status/report. Returns in ms. |
| **Worker** | `celery -A backend.services.jobs.celery_app worker --pool=solo` | Does the actual download→transcribe→attribute→analyze work. `--pool=solo` is required on Windows. |
| **Frontend** | `npm run build` then `npm run start` | The UI. Production build (not `npm run dev`) on low-RAM machines. |

They communicate through Postgres (state) and Redis (the queue) — the API and
worker share no memory, so the API never blocks on a running job.

---

## Which models run, at a glance

| Step | English session | Arabic session |
|---|---|---|
| Transcription | Whisper **`small`** / float16 | Whisper **`large-v3`** / int8 + Egyptian priming |
| Speaker roles | LLM (Gemini) turn attribution | LLM (Gemini) turn attribution |
| Scoring | Gemini structured output → `QAReport` | same |
| Evidence | English quotes as-is | Arabic verbatim **+** dedicated English translation pass |
| Report language | English | English (prose); evidence bilingual |

Everything after transcription is language-agnostic — the Arabic-specific work is
entirely in the transcription model + priming and the evidence translation pass.

---

## Key design decisions (the "why")

- **Async by construction.** The API never runs the pipeline; it queues it. A
  75-minute session can't be a web request.
- **Timestamps always refer to the original recording**, even though silence is
  trimmed before transcription — the trim offset is added back.
- **Fail loudly on silence.** An empty transcript would let the LLM fabricate a
  review; that's worse than a failed job, so it's blocked.
- **Idempotent jobs.** A worker that dies mid-job can have its task redelivered by
  Redis hours later; `process_session` refuses to re-run a session that already
  reached a terminal state, so a finished report is never silently overwritten.
- **Degrade, don't crash.** GPU can't fit the model → fall back to CPU. A stale
  session from a dead worker → a reaper marks it failed instead of leaving the UI
  spinning forever.
- **Speed came from removing work, not faster hardware** — trimming silence and
  replacing acoustic diarization with LLM attribution are what put a 1-hour
  session under an hour on a 4 GB laptop. See `NEXT-PHASE.md` for the measurements.
