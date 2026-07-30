"""
Orchestrates the full transcription pipeline end to end.

    run_pipeline(url, language, session_id) -> Transcript

This is the single entry point the backend job queue (Celery/RQ task)
should call. Everything else in this package is an implementation detail
behind this function.
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from pathlib import Path
from typing import Optional

from .attribute import attribute_speakers
from .audio_extractor import extract_audio, get_duration_seconds, trim_leading_silence
from .config import settings
from .downloader import SessionDownloader
from .schemas import SourceType, SpeakerRole, SpeakerStats, Transcript, TranscriptSegment
from .transcribe import transcribe_and_diarize

logger = logging.getLogger(__name__)


class NoSpeechError(Exception):
    """The recording contained no transcribable speech."""


def run_pipeline(url: str, language: str, session_id: str) -> Transcript:
    """
    language: "arabic" | "english" | "auto" (see settings.LANGUAGE_MAP)
    """
    settings.ensure_dirs()
    lang_code = settings.LANGUAGE_MAP.get(language.lower(), None)

    # 1. Download
    downloader = SessionDownloader()
    video_path, source_type = downloader.download(url, session_id)

    # 2. Extract audio
    audio_path = extract_audio(video_path, session_id)
    full_duration = get_duration_seconds(audio_path)

    # 2b. Skip the dead air before anyone speaks.
    #
    # Raises SilentAudioError if there is no speech at all — which is a real
    # case, not a theoretical one: two of three sample recordings had entirely
    # dead audio tracks. Catching it here costs seconds instead of a full
    # transcription that returns nothing.
    #
    # `offset` is added back to every timestamp below, so the report still
    # refers to positions in the ORIGINAL recording. Getting that wrong would
    # silently shift every evidence quote by ~14 minutes.
    speech_audio, offset = trim_leading_silence(audio_path, session_id)
    duration = get_duration_seconds(speech_audio)

    # 3. Transcribe (+ align, + diarize if the pyannote backend is selected)
    raw_result = transcribe_and_diarize(speech_audio, language=lang_code)

    # 4. Build structured segments
    segments = _build_segments(raw_result)

    if offset > 0:
        for seg in segments:
            seg.start += offset
            seg.end += offset

    # Refuse to continue on a transcript with no speech in it.
    #
    # This is a correctness guard, not just tidiness. An empty transcript
    # flows through _assign_roles (no speakers), into Transcript(segments=[]),
    # and to_plain_transcript() then hands the analyzer an EMPTY STRING. The
    # LLM is still asked to score the session against all 8 rubric categories
    # and will oblige - inventing scores, justifications, and "evidence"
    # quotes for a session it never saw. A fabricated review of a teacher is
    # far worse than a failed job, so fail loudly instead.
    #
    # Seen in practice with a Zoom recording whose audio track was silent
    # (3 kb/s AAC, -91 dB throughout): the recorder captured no audio at all.
    if not segments:
        raise NoSpeechError(
            f"No speech was detected in this recording ({duration:.0f}s of audio). "
            "The transcript would be empty, so there is nothing to review. This "
            "usually means the recording's audio track is silent or missing - "
            "check that the source actually captured audio (open it and listen), "
            "rather than only video."
        )

    # 5. Work out who is who.
    if settings.DIARIZATION_BACKEND == "llm":
        # No acoustic clustering happened, so the talk-time heuristic has
        # nothing to work from — the LLM assigns roles directly.
        from ..review_engine import get_provider
        from ...config import settings as app_settings

        provider = get_provider(
            app_settings.LLM_PROVIDER, app_settings.LLM_API_KEY, app_settings.LLM_MODEL or None
        )
        segments = attribute_speakers(segments, provider)
        speaker_stats = _stats_from_roles(segments)
    else:
        # Infer instructor vs. student from talk-time (heuristic — see docstring)
        segments, speaker_stats = _assign_roles(segments, duration)

    transcript = Transcript(
        session_id=session_id,
        source_url=url,
        source_type=source_type,
        language=raw_result.get("language", lang_code or "unknown"),
        # The FULL recording's length, not the trimmed one. The rubric scores
        # time management, and "the lesson ran 78 minutes" is the true fact;
        # "64 minutes" would silently forgive a session that opened 14 minutes
        # early.
        duration_seconds=full_duration,
        segments=segments,
        speaker_stats=speaker_stats,
        raw_video_path=str(video_path),
        audio_path=str(audio_path),
    )

    _save_transcript(transcript)

    if settings.DELETE_INTERMEDIATE_FILES:
        _cleanup(video_path, audio_path)

    return transcript


def _build_segments(raw_result: dict) -> list[TranscriptSegment]:
    segments = []
    for seg in raw_result.get("segments", []):
        text = (seg.get("text") or "").strip()
        if not text:
            continue
        segments.append(
            TranscriptSegment(
                start=seg["start"],
                end=seg["end"],
                speaker_id=seg.get("speaker", "SPEAKER_UNKNOWN"),
                text=text,
            )
        )
    return segments


def _assign_roles(
    segments: list[TranscriptSegment], duration: float
) -> tuple[list[TranscriptSegment], list[SpeakerStats]]:
    """
    Heuristic for mapping anonymous diarization labels (SPEAKER_00,
    SPEAKER_01, ...) to instructor/student roles.

    Assumption: in a 1-instructor : N-student teaching session, the
    instructor talks the most in total. This holds well in practice for
    Kodland/iSchool-style 1:1 or small-group sessions, but breaks down for:
      - Panel-style sessions with multiple co-instructors
      - Sessions where students talk more than the instructor overall
        (e.g. presentation/exam sessions)

    For higher accuracy later, replace this with:
      - The first speaker in the first 30s (instructors almost always open
        the session), combined with talk-time as a tiebreaker, or
      - A voice-enrollment step where instructors register a reference
        clip once, matched via speaker embeddings.
    """
    talk_time: dict[str, float] = defaultdict(float)
    seg_count: dict[str, int] = defaultdict(int)

    for seg in segments:
        talk_time[seg.speaker_id] += seg.duration
        seg_count[seg.speaker_id] += 1

    if not talk_time:
        return segments, []

    instructor_id = max(talk_time, key=talk_time.get)

    role_by_speaker = {
        spk: (SpeakerRole.INSTRUCTOR if spk == instructor_id else SpeakerRole.STUDENT)
        for spk in talk_time
    }

    for seg in segments:
        seg.speaker_role = role_by_speaker.get(seg.speaker_id, SpeakerRole.UNKNOWN)

    total_talk = sum(talk_time.values()) or 1.0
    speaker_stats = [
        SpeakerStats(
            speaker_id=spk,
            speaker_role=role_by_speaker[spk],
            total_talk_time_seconds=round(t, 2),
            segment_count=seg_count[spk],
            talk_time_percentage=round(100 * t / total_talk, 1),
        )
        for spk, t in sorted(talk_time.items(), key=lambda kv: -kv[1])
    ]

    return segments, speaker_stats


def _stats_from_roles(segments: list[TranscriptSegment]) -> list[SpeakerStats]:
    """
    Build SpeakerStats when roles were assigned directly (the LLM backend).

    _assign_roles can't be reused: it derives roles FROM acoustic clusters by
    talk-time, and here the roles are already known and there are no clusters.
    """
    talk: dict[SpeakerRole, float] = defaultdict(float)
    count: dict[SpeakerRole, int] = defaultdict(int)
    for seg in segments:
        talk[seg.speaker_role] += seg.duration
        count[seg.speaker_role] += 1

    total = sum(talk.values()) or 1.0
    return [
        SpeakerStats(
            speaker_id=f"LLM_{role.value.upper()}",
            speaker_role=role,
            total_talk_time_seconds=round(seconds, 2),
            segment_count=count[role],
            talk_time_percentage=round(100 * seconds / total, 1),
        )
        for role, seconds in sorted(talk.items(), key=lambda kv: -kv[1])
    ]


def _save_transcript(transcript: Transcript) -> Path:
    settings.ensure_dirs()
    out_path = settings.TRANSCRIPT_DIR / f"{transcript.session_id}.json"
    out_path.write_text(transcript.model_dump_json(indent=2), encoding="utf-8")
    logger.info("Saved transcript -> %s", out_path)
    return out_path


def _cleanup(video_path: Path, audio_path: Path) -> None:
    for p in (video_path, audio_path):
        try:
            Path(p).unlink(missing_ok=True)
        except OSError as exc:
            logger.warning("Failed to delete intermediate file %s: %s", p, exc)
