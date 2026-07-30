# Transcription Pipeline

Download → extract audio → transcribe → align → diarize → structured transcript JSON.

This is the first stage of the AI Session Reviewer. Its only job is to turn
a recording URL into a `Transcript` object (see `schemas.py`) with
speaker-labeled, timestamped text. The LLM analysis engine (next stage)
consumes `transcript.to_plain_transcript()` or the raw JSON.

## Setup

```bash
# System dependency
sudo apt-get install ffmpeg   # or: brew install ffmpeg

# Python dependencies — install a CUDA-matched torch build first if you
# have a GPU (recommended; CPU works but is much slower for large-v3):
# https://pytorch.org/get-started/locally/
pip install -r requirements.txt
```

### Hugging Face token (required for diarization)

1. Create a token at https://huggingface.co/settings/tokens
2. Accept the terms for:
   - https://huggingface.co/pyannote/speaker-diarization-3.1
   - https://huggingface.co/pyannote/segmentation-3.0
3. `export HF_TOKEN=hf_xxxxxxxx`

## Try it

```bash
export HF_TOKEN=hf_xxxxxxxx
python -m transcriber.cli --url "https://example.com/session.mp4" --language english -v
```

Output lands in `storage/transcripts/<session_id>.json`.

## Config

All settings are environment variables, see `config.py` for the full list.
Notable ones:

| Var | Default | Notes |
|---|---|---|
| `WHISPER_MODEL` | `large-v3` | use `medium` for faster/cheaper, still solid quality |
| `DEVICE` | `cuda` | set to `cpu` if no GPU |
| `COMPUTE_TYPE` | `float16` | use `int8` on CPU |
| `HF_TOKEN` | — | required for diarization |
| `DELETE_INTERMEDIATE_FILES` | `false` | set `true` in prod — don't keep raw student recordings around longer than needed |

## Known limitations (by design, not oversight)

- **Zoom / Teams downloads are stubbed**, not scraped. Recording links from
  these platforms are auth-gated and expire — scraping them breaks
  frequently and violates ToS. `downloader.py` has clear TODOs pointing to
  the official Zoom Server-to-Server OAuth API and Microsoft Graph API;
  wire these in once you've registered the apps.
- **Instructor vs. student role assignment is a heuristic**: whoever talks
  most overall is labeled `instructor`. This is reliable for typical
  1-instructor : few-student sessions but can misfire on panels or
  presentation-heavy sessions. See the docstring in
  `pipeline.py::_assign_roles` for the upgrade path (voice enrollment).
- **No job queue wiring included.** `run_pipeline()` is a plain blocking
  function on purpose — wrap it in a Celery/RQ task in the backend layer
  rather than calling it directly from an API request handler, since a
  1-hour recording can take several minutes to process.
