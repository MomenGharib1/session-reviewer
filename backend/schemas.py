from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

from .models import SessionStatus


class CreateSessionRequest(BaseModel):
    url: str = Field(..., description="Recording URL — direct file link, Google Drive share link, or S3 presigned URL")
    language: str = Field("auto", description="'arabic' | 'english' | 'auto'")


class CreateSessionResponse(BaseModel):
    session_id: str
    status: SessionStatus


class CategoryScoreDTO(BaseModel):
    score: int
    justification: str
    evidence: list[str]
    # Index-aligned original-language quotes (Arabic session -> English report).
    # Defaulted so reports generated before this field existed still deserialize.
    evidence_original: list[str] = []


class ReportDTO(BaseModel):
    overall_score: int
    summary: str
    detailed_scores: dict[str, int]
    strengths: list[str]
    weaknesses: list[str]
    recommendations: list[str]
    categories: dict[str, CategoryScoreDTO]


class SessionStatusResponse(BaseModel):
    session_id: str
    status: SessionStatus
    source_url: str
    language: str
    error_message: str | None = None
    duration_seconds: float | None = None
    created_at: datetime
    updated_at: datetime
    report: ReportDTO | None = None
