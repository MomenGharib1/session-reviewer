"""
Configuration for the transcription pipeline.

All values can be overridden via environment variables. Copy `.env.example`
to `.env` and fill in the values that matter for your setup (HF_TOKEN is
required for speaker diarization).
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Load backend/.env here too, not just in backend/config.py.
#
# This module reads os.getenv at import time. When run under the Celery
# worker it happens to see a populated environment only because tasks.py
# imports backend.config (which loads .env) first — i.e. correctness depends
# on import order. Standalone entry points like `python -m transcriber.cli`
# have no such luck and would silently get HF_TOKEN="", failing diarization
# with a confusing 403.
#
# load_dotenv is idempotent and override=False, so loading twice is harmless
# and a real environment variable still wins.
load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)


class Settings:
    # --- Storage ---
    STORAGE_DIR: Path = Path(os.getenv("STORAGE_DIR", "./storage"))
    RAW_VIDEO_DIR: Path = STORAGE_DIR / "raw_video"
    AUDIO_DIR: Path = STORAGE_DIR / "audio"
    TRANSCRIPT_DIR: Path = STORAGE_DIR / "transcripts"

    # Whether to delete the raw video/audio files after a successful
    # transcription. Keep False during development, set True in prod to
    # save disk + reduce data-retention footprint (recorded student
    # sessions are sensitive data).
    DELETE_INTERMEDIATE_FILES: bool = os.getenv("DELETE_INTERMEDIATE_FILES", "false").lower() == "true"

    # --- Whisper / WhisperX ---
    # "large-v3" is most accurate, "medium" / "small" are faster and fine
    # for CPU-only or lower-VRAM boxes.
    WHISPER_MODEL: str = os.getenv("WHISPER_MODEL", "large-v3")
    DEVICE: str = os.getenv("DEVICE", "cuda")  # "cuda" or "cpu"

    # --- Per-language ASR routing ---
    # 'small' is fine for English but weak on Egyptian Arabic, and it garbles
    # code-switching (English tech terms — "loop", "list" — spoken inside an
    # Arabic sentence). Arabic sessions get their own, stronger model. English
    # sessions keep the fast default untouched. When these are blank, the
    # default WHISPER_MODEL / COMPUTE_TYPE apply, so Arabic behaves exactly as
    # before until you opt in.
    #
    # Whichever model you pick here must actually fit the GPU alongside
    # inference activations (large-v3 fp16 does NOT fit 4GB; int8 might — that's
    # measured in scratch, not assumed). Only one Whisper model is resident at a
    # time; switching language mid-worker unloads the previous one.
    WHISPER_MODEL_AR: str = os.getenv("WHISPER_MODEL_AR", "")       # e.g. "large-v3"
    COMPUTE_TYPE_AR: str = os.getenv("COMPUTE_TYPE_AR", "")         # e.g. "int8_float16"

    # Priming text handed to Whisper as its initial_prompt for Arabic sessions.
    # Whisper biases toward the style of this text, so a short Egyptian sentence
    # that mixes in English tech terms nudges it to (a) use the dialect and
    # (b) keep code-switched English words in Latin script rather than
    # transliterating them into Arabic. Empty = no priming.
    ASR_INITIAL_PROMPT_AR: str = os.getenv(
        "ASR_INITIAL_PROMPT_AR",
        "درس برمجة بالمصري. المدرّس بيشرح باستخدام كلمات إنجليزية زي loop و list و function و variable.",
    )
    COMPUTE_TYPE: str = os.getenv("COMPUTE_TYPE", "float16")  # "float16" (GPU) or "int8" (CPU)
    BATCH_SIZE: int = int(os.getenv("BATCH_SIZE", "16"))

    # Unload each model as soon as its stage finishes, instead of keeping all
    # three resident. Costs a reload per session; required on small GPUs where
    # whisper + wav2vec2 + pyannote together (plus inference working memory)
    # overflow the card and the job dies with CUDA OOM mid-run.
    # Irrelevant on CPU, where the limit is system RAM.
    LOW_VRAM: bool = os.getenv("LOW_VRAM", "false").lower() == "true"

    # Forced alignment (wav2vec2). Its word-level timestamps are not consumed
    # by anything downstream — it buys sharper segment boundaries and per-word
    # speaker attribution, for ~11% of total runtime (measured: 10 of 92 min on
    # a 48.5-min session). Set false to skip; compare reports before deciding.
    ENABLE_ALIGNMENT: bool = os.getenv("ENABLE_ALIGNMENT", "true").lower() == "true"

    # --- Diarization (pyannote via WhisperX) ---
    # Required: a token of type "Read" from
    # https://huggingface.co/settings/tokens. A "Fine-grained" token does not
    # work with default permissions — it only grants access to your own repos,
    # and pyannote/* is someone else's.
    #
    # You must accept the terms ("Agree and access repository") on ALL THREE,
    # signed in as the token's owner:
    #   - pyannote/speaker-diarization-3.1        (the pipeline we ask for)
    #   - pyannote/segmentation-3.0               (loaded by that pipeline)
    #   - pyannote/speaker-diarization-community-1
    #
    # That third one is not a typo and not optional. pyannote.audio 4.x fetches
    # community-1's PLDA assets (plda/xvec_transform.npz) even when you
    # explicitly request 3.1, so the download 403s without it. Verified against
    # pyannote.audio 4.0.7 / whisperx 3.8.6.
    #
    # NB: HfApi.model_info() succeeding is NOT proof of access — it returns
    # metadata for gated repos you cannot download from. Test with an actual
    # hf_hub_download of config.yaml.
    HF_TOKEN: str = os.getenv("HF_TOKEN", "")

    # Pinned explicitly rather than left to WhisperX's default, which changes
    # between versions (3.8 defaults to speaker-diarization-community-1).
    # If you change this, accept that model's terms on huggingface.co first.
    DIARIZATION_MODEL: str = os.getenv("DIARIZATION_MODEL", "pyannote/speaker-diarization-3.1")

    # How speakers get identified. See attribute.py for the measurements.
    #
    #   "pyannote" — acoustic diarization. Accurate, and ~85% of total runtime
    #                (45 of 60 GPU-minutes on a 48.5-min session). Needs the HF
    #                token and the three gated pyannote repos.
    #   "llm"      — ask the LLM who's speaking, from the transcript text.
    #                Seconds instead of ~45 minutes. Agreed with pyannote on 73%
    #                of segments but produced an IDENTICAL report score (65 vs
    #                65, every category within +/-1) on the session we compared.
    #                No HF token needed at all.
    DIARIZATION_BACKEND: str = os.getenv("DIARIZATION_BACKEND", "pyannote")  # "pyannote" | "llm"

    # --- Leading silence ---
    # Instructors open the room early and wait for the student, so recordings
    # routinely begin with 15-20 minutes of nothing (measured: 14.0 min on a real
    # 78.5-min session). Trimming it before transcription is free speed, and the
    # same scan catches a completely dead audio track in seconds rather than
    # after a 10-minute transcription that returns zero segments.
    TRIM_LEADING_SILENCE: bool = os.getenv("TRIM_LEADING_SILENCE", "true").lower() == "true"
    # dB below which audio counts as silence. Real speech in these recordings
    # sits around -23 dB; digital silence reads -91 dB. -35 is comfortably
    # between, so it neither clips quiet talking nor waits for a cough.
    SILENCE_THRESHOLD_DB: int = int(os.getenv("SILENCE_THRESHOLD_DB", "-35"))
    # Don't bother re-encoding to save a trivial amount.
    MIN_LEADING_SILENCE_SECONDS: float = float(os.getenv("MIN_LEADING_SILENCE_SECONDS", "30"))
    MIN_SPEAKERS: int = int(os.getenv("MIN_SPEAKERS", "1"))
    MAX_SPEAKERS: int = int(os.getenv("MAX_SPEAKERS", "6"))

    # --- Language ---
    # Maps the UI's "Arabic" / "English" selection to Whisper language codes.
    LANGUAGE_MAP = {
        "arabic": "ar",
        "english": "en",
        "auto": None,  # let Whisper auto-detect
    }

    # --- Download ---
    DOWNLOAD_TIMEOUT_SECONDS: int = int(os.getenv("DOWNLOAD_TIMEOUT_SECONDS", "1800"))
    MAX_DOWNLOAD_SIZE_MB: int = int(os.getenv("MAX_DOWNLOAD_SIZE_MB", "5000"))

    def ensure_dirs(self) -> None:
        for d in (self.RAW_VIDEO_DIR, self.AUDIO_DIR, self.TRANSCRIPT_DIR):
            d.mkdir(parents=True, exist_ok=True)


settings = Settings()
