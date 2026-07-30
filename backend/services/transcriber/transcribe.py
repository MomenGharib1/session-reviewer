"""
Speech-to-text + word alignment + speaker diarization, via WhisperX.

Plain Whisper only gives you "what was said." WhisperX adds two things this
project actually needs:
  1. Word-level timestamps (via forced alignment) — more precise than
     Whisper's native segment timestamps.
  2. Speaker diarization (via pyannote.audio) — required for every
     talk-time / wait-time / interruption metric in the rubric.

Models are cached at module level so repeated calls (e.g. processing many
sessions in a worker process) don't reload multi-GB models every time.

That caching assumes VRAM is plentiful. On a small card it isn't: whisper +
wav2vec2 + pyannote resident together exceed a 4GB GPU once inference working
memory is added, and the job dies with CUDA OOM partway through. Set
LOW_VRAM=true to unload each model as soon as its stage is done — costs a
reload per session (seconds), buys the ability to run at all.
"""
from __future__ import annotations

import gc
import logging
from pathlib import Path
from typing import Optional

from .config import settings

logger = logging.getLogger(__name__)

_whisper_model = None
_whisper_model_key: tuple | None = None  # (model_name, compute_type, initial_prompt) currently resident
_align_models: dict[str, tuple] = {}  # language -> (model, metadata)
_diarize_model = None


def _release(*objs) -> None:
    """
    Drop references and hand the memory back to the CUDA allocator.

    torch caches freed blocks rather than returning them to the driver, so
    without empty_cache() the VRAM stays claimed and the *next* model still
    can't allocate — `del` alone does not free the card.
    """
    for o in objs:
        del o
    gc.collect()
    try:
        import torch

        if torch.cuda.is_available():
            torch.cuda.empty_cache()
    except Exception:  # noqa: BLE001 — freeing memory must never fail a job
        logger.debug("empty_cache unavailable", exc_info=True)


def _is_gpu_memory_error(exc: Exception) -> bool:
    """
    True if an exception looks like the GPU ran out of memory or otherwise
    couldn't run the model — the signals we can recover from by moving to CPU.

    CTranslate2 (faster-whisper) surfaces these as RuntimeError with messages
    like "CUDA failed with error out of memory" or cuBLAS/cuDNN allocation
    failures; torch raises OutOfMemoryError. On a shared 4GB card, whether a
    model fits depends on what else is using the GPU at that moment, so this is
    a runtime condition, not a config error.
    """
    msg = str(exc).lower()
    return any(
        s in msg
        for s in ("out of memory", "cuda failed", "cublas", "cudnn", "cuda error",
                  "cuda_error", "device-side assert", "no kernel image", "cuda runtime")
    )


def unload_whisper() -> None:
    global _whisper_model, _whisper_model_key
    if _whisper_model is not None:
        logger.info("Unloading Whisper model")
        m, _whisper_model = _whisper_model, None
        _whisper_model_key = None
        _release(m)


def unload_align() -> None:
    global _align_models
    if _align_models:
        logger.info("Unloading alignment model(s) (LOW_VRAM)")
        m, _align_models = _align_models, {}
        _release(m)


def unload_diarize() -> None:
    global _diarize_model
    if _diarize_model is not None:
        logger.info("Unloading diarization pipeline (LOW_VRAM)")
        m, _diarize_model = _diarize_model, None
        _release(m)


def _whisper_config_for(language_code: str | None) -> tuple[str, str, str | None]:
    """
    (model_name, compute_type, initial_prompt) for a language.

    Arabic gets its own model + code-switch priming when configured; everything
    else (including auto-detect) uses the fast default. Routing is on the
    REQUESTED language, which is explicit for Arabic sessions — the form asks —
    so we know before the first transcription pass.
    """
    if language_code == "ar" and settings.WHISPER_MODEL_AR:
        return (
            settings.WHISPER_MODEL_AR,
            settings.COMPUTE_TYPE_AR or settings.COMPUTE_TYPE,
            settings.ASR_INITIAL_PROMPT_AR or None,
        )
    return settings.WHISPER_MODEL, settings.COMPUTE_TYPE, None


def _get_whisper_model(language_code: str | None = None, device: str | None = None):
    global _whisper_model, _whisper_model_key
    device = device or settings.DEVICE
    name, compute, initial_prompt = _whisper_config_for(language_code)

    # float16 / int8_float16 are GPU-only compute types in CTranslate2. When we
    # fall back to (or are configured for) CPU, force int8, which is the CPU
    # path — otherwise the load errors.
    if device == "cpu":
        compute = "int8"

    key = (name, compute, initial_prompt, device)

    # Only one Whisper model fits a 4GB card at a time. If a different one is
    # needed than the one cached (e.g. an Arabic session after an English one,
    # or a CPU-fallback reload of the same model), free the card first.
    if _whisper_model is not None and _whisper_model_key != key:
        logger.info("Switching Whisper model %r -> %r", _whisper_model_key, key)
        unload_whisper()

    if _whisper_model is None:
        import whisperx
        # initial_prompt rides in asr_options — whisperx passes it through to
        # faster-whisper's decode. Only set it when non-empty; passing the key
        # with None can override faster-whisper's own default handling.
        asr_options = {"initial_prompt": initial_prompt} if initial_prompt else None
        logger.info(
            "Loading Whisper '%s' (%s) on %s%s",
            name, compute, device, " with AR code-switch priming" if initial_prompt else "",
        )
        _whisper_model = whisperx.load_model(
            name,
            device=device,
            compute_type=compute,
            asr_options=asr_options,
        )
        _whisper_model_key = key
    return _whisper_model


def _get_align_model(language_code: str):
    import whisperx
    if language_code not in _align_models:
        logger.info("Loading alignment model for language=%s", language_code)
        model, metadata = whisperx.load_align_model(language_code=language_code, device=settings.DEVICE)
        _align_models[language_code] = (model, metadata)
    return _align_models[language_code]


def _get_diarize_model():
    global _diarize_model
    if _diarize_model is None:
        # Import the submodule directly rather than reaching for
        # `whisperx.diarize` off the top-level package: whisperx does not
        # import that submodule in its __init__, so the attribute only exists
        # once something else has imported it. In the normal flow the earlier
        # whisperx.load_audio/align calls happen to do that, which means an
        # attribute lookup here works by luck of call order and raises
        # "module 'whisperx' has no attribute 'diarize'" the moment this
        # function is called first (e.g. from a test, or after a reorder).
        from whisperx.diarize import DiarizationPipeline

        if not settings.HF_TOKEN:
            raise RuntimeError(
                "HF_TOKEN is not set. Diarization requires a Hugging Face token with "
                "access to pyannote/speaker-diarization-3.1 and pyannote/segmentation-3.0 "
                "(accept the terms on huggingface.co, then create a token at "
                "huggingface.co/settings/tokens)."
            )
        logger.info("Loading diarization pipeline: %s", settings.DIARIZATION_MODEL)
        # Two WhisperX-version landmines here, both worth spelling out:
        #
        # 1. The kwarg is `token`, not `use_auth_token`. WhisperX renamed it
        #    after 3.1; the old name raises "TypeError: ... unexpected keyword
        #    argument 'use_auth_token'".
        #
        # 2. model_name is passed EXPLICITLY. Left to default, WhisperX 3.8
        #    loads pyannote/speaker-diarization-community-1 - a different
        #    gated repo from the pyannote/speaker-diarization-3.1 that this
        #    project's setup docs tell you to accept. The result is a baffling
        #    403 on a model nobody mentioned, from a token that is perfectly
        #    valid for the models you were told about. Naming the model keeps
        #    the code honest with its own documentation and stops a library
        #    upgrade from silently swapping the model under you.
        _diarize_model = DiarizationPipeline(
            model_name=settings.DIARIZATION_MODEL,
            token=settings.HF_TOKEN,
            device=settings.DEVICE,
        )
    return _diarize_model


def transcribe_and_diarize(audio_path: Path, language: Optional[str] = None) -> dict:
    """
    Returns a WhisperX result dict with structure:
      {
        "segments": [
          {"start": float, "end": float, "text": str, "speaker": "SPEAKER_00", "words": [...]},
          ...
        ],
        "language": "en",
      }
    """
    import whisperx

    # 1. Transcribe. Model choice depends on language (Arabic may use a stronger
    #    model with code-switch priming — see _whisper_config_for).
    #
    #    On a 4GB GPU shared with the desktop, whether the model fits depends on
    #    what else is using the card right now. Rather than fail the whole job
    #    with a CUDA OOM, catch it and retry the same model on CPU — slower, but
    #    it always finishes. This is the difference between "your report" and
    #    "out of memory, try again later".
    audio = whisperx.load_audio(str(audio_path))
    try:
        model = _get_whisper_model(language)
        result = model.transcribe(audio, batch_size=settings.BATCH_SIZE, language=language)
    except Exception as exc:  # noqa: BLE001
        if settings.DEVICE == "cpu" or not _is_gpu_memory_error(exc):
            raise  # already on CPU, or a real error unrelated to GPU memory
        logger.warning(
            "GPU couldn't run the model (%s). Falling back to CPU for this session — "
            "slower, but it will finish.", str(exc).strip()[:140],
        )
        unload_whisper()  # free whatever partially loaded before retrying
        model = _get_whisper_model(language, device="cpu")
        result = model.transcribe(audio, batch_size=max(1, settings.BATCH_SIZE // 2), language=language)

    detected_language = result["language"]
    logger.info("Transcription complete. language=%s segments=%d", detected_language, len(result["segments"]))

    if settings.LOW_VRAM:
        unload_whisper()

    # 2. Align for accurate word-level timestamps
    #
    # ENABLE_ALIGNMENT=false skips this. The word-level timestamps it produces
    # are not read by anything downstream (pipeline._build_segments takes only
    # start/end/speaker/text), so its real contribution is sharper segment
    # boundaries and per-word speaker attribution — a quality nicety that cost
    # 11% of total runtime on the measured 48.5-min session. Turn it off and
    # diff the reports; if the scores don't move, it isn't earning its place.
    if settings.ENABLE_ALIGNMENT:
        try:
            align_model, align_metadata = _get_align_model(detected_language)
            result = whisperx.align(
                result["segments"], align_model, align_metadata, audio, settings.DEVICE, return_char_alignments=False
            )
        except Exception as exc:  # noqa: BLE001
            logger.warning("Alignment failed for language=%s, continuing with segment-level timestamps: %s",
                            detected_language, exc)
            result["language"] = detected_language
        finally:
            if settings.LOW_VRAM:
                unload_align()
    else:
        logger.info("Alignment disabled (ENABLE_ALIGNMENT=false); using segment-level timestamps")
        result["language"] = detected_language

    # 3. Diarize + assign speakers to words/segments
    #
    # DIARIZATION_BACKEND=llm skips this entirely — pipeline.py attributes
    # speakers from the transcript text instead. This is the expensive stage:
    # 45 of 60 GPU-minutes on a 48.5-min session, with the card already at 98%
    # utilisation. See attribute.py for what that trade costs in accuracy.
    if settings.DIARIZATION_BACKEND == "llm":
        logger.info("Skipping acoustic diarization (DIARIZATION_BACKEND=llm)")
        result["language"] = detected_language
        gc.collect()
        return result

    # Pass the already-decoded `audio` array rather than the file path. Handing
    # it a path makes pyannote decode the file itself via torchcodec, which
    # (a) only supports FFmpeg 4-7 and hard-fails on newer FFmpeg with
    #     "Could not load libtorchcodec", and
    # (b) re-decodes audio we have decoded once already.
    # The ndarray overload sidesteps both.
    diarize_model = _get_diarize_model()
    diarize_segments = diarize_model(
        audio, min_speakers=settings.MIN_SPEAKERS, max_speakers=settings.MAX_SPEAKERS
    )
    result = whisperx.assign_word_speakers(diarize_segments, result)
    result["language"] = detected_language

    if settings.LOW_VRAM:
        unload_diarize()

    # Free GPU memory between long-running jobs
    gc.collect()

    return result
