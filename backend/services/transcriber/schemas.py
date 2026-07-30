"""
Data models for the transcription pipeline output.

This is the contract between the transcription pipeline and everything
downstream (the LLM analysis engine). Keep it stable — the QA report
generator will depend on this shape.
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class SourceType(str, Enum):
    DIRECT_MP4 = "direct_mp4"
    GOOGLE_DRIVE = "google_drive"
    ZOOM = "zoom"
    MICROSOFT_TEAMS = "microsoft_teams"
    DROPBOX = "dropbox"
    GENERIC = "generic"  # handled via yt-dlp fallback


class SpeakerRole(str, Enum):
    INSTRUCTOR = "instructor"
    STUDENT = "student"
    UNKNOWN = "unknown"


class TranscriptSegment(BaseModel):
    start: float = Field(..., description="Start time in seconds")
    end: float = Field(..., description="End time in seconds")
    speaker_id: str = Field(..., description="Raw diarization label, e.g. SPEAKER_00")
    speaker_role: SpeakerRole = SpeakerRole.UNKNOWN
    text: str

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 3)


class SpeakerStats(BaseModel):
    speaker_id: str
    speaker_role: SpeakerRole
    total_talk_time_seconds: float
    segment_count: int
    talk_time_percentage: float


class Transcript(BaseModel):
    session_id: str
    source_url: str
    source_type: SourceType
    language: str
    duration_seconds: float
    segments: list[TranscriptSegment]
    speaker_stats: list[SpeakerStats]
    raw_video_path: Optional[str] = None
    audio_path: Optional[str] = None

    def to_plain_transcript(self) -> str:
        """Human-readable transcript for feeding to the LLM analysis step."""
        lines = []
        for seg in self.segments:
            ts = _format_timestamp(seg.start)
            role = seg.speaker_role.value.upper() if seg.speaker_role != SpeakerRole.UNKNOWN else seg.speaker_id
            lines.append(f"[{ts}] {role}: {seg.text.strip()}")
        return "\n".join(lines)


def _format_timestamp(seconds: float) -> str:
    m, s = divmod(int(seconds), 60)
    h, m = divmod(m, 60)
    return f"{h:02d}:{m:02d}:{s:02d}" if h else f"{m:02d}:{s:02d}"
