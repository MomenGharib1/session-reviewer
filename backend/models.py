"""
ORM models.

Kept intentionally minimal for the MVP — SessionRecord tracks the job
lifecycle, ReportRecord holds the LLM output once analysis completes.
Instructor accounts, company rubrics, and the dashboard (average score,
progress over time, etc.) all build on top of these two tables later by
adding an `instructor_id` FK and querying/aggregating ReportRecord — no
schema rework needed to get there.
"""
import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Enum, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _uuid() -> str:
    return str(uuid.uuid4())


class SessionStatus(str, enum.Enum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    TRANSCRIBING = "transcribing"
    ANALYZING = "analyzing"
    COMPLETE = "complete"
    FAILED = "failed"


class SessionRecord(Base):
    __tablename__ = "sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    source_url: Mapped[str] = mapped_column(Text, nullable=False)
    language: Mapped[str] = mapped_column(String, nullable=False)  # "arabic" | "english" | "auto"
    status: Mapped[SessionStatus] = mapped_column(Enum(SessionStatus), default=SessionStatus.QUEUED, nullable=False)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)

    duration_seconds: Mapped[float | None] = mapped_column(Float, nullable=True)
    transcript_path: Mapped[str | None] = mapped_column(String, nullable=True)

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    report: Mapped["ReportRecord | None"] = relationship(back_populates="session", uselist=False)


class ReportRecord(Base):
    __tablename__ = "reports"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    session_id: Mapped[str] = mapped_column(ForeignKey("sessions.id"), nullable=False, unique=True)

    overall_score: Mapped[int] = mapped_column(Integer, nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)

    # Stored as JSON rather than one column per rubric category — the
    # rubric already lives in one place (review_engine/prompts.py) and
    # this avoids a migration every time a category is added or renamed.
    detailed_scores: Mapped[dict] = mapped_column(JSON, nullable=False)
    strengths: Mapped[list] = mapped_column(JSON, nullable=False)
    weaknesses: Mapped[list] = mapped_column(JSON, nullable=False)
    recommendations: Mapped[list] = mapped_column(JSON, nullable=False)
    raw_report_json: Mapped[dict] = mapped_column(JSON, nullable=False)  # full QAReport, for the future AI-chat feature

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    session: Mapped["SessionRecord"] = relationship(back_populates="report")


class ApiKey(Base):
    """
    A credential for calling /api/sessions. Only the SHA-256 hash is stored
    (see auth.py for why a plain hash is appropriate for these), so the
    plaintext key exists only in the operator's hands after minting.

    `name` is free text identifying the holder ("frontend", "mo's laptop")
    so a key can be revoked without guessing which one it is. When instructor
    accounts land, this table is where an `instructor_id` FK would attach to
    scope a key to one user.
    """

    __tablename__ = "api_keys"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=_uuid)
    name: Mapped[str] = mapped_column(String, nullable=False)
    key_hash: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    prefix: Mapped[str] = mapped_column(String, nullable=False)  # first chars, for display only

    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
