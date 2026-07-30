from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session as DBSession

from ...auth import require_api_key
from ...database import get_db
from ...models import ReportRecord, SessionRecord, SessionStatus
from ...schemas import CategoryScoreDTO, CreateSessionResponse, CreateSessionRequest, ReportDTO, SessionStatusResponse
from ...services.jobs.tasks import process_session

# Auth is applied at the router level rather than per-route so a new endpoint
# added here is authenticated by default — forgetting the dependency can't
# silently expose it. /health stays public (it's registered in main.py).
router = APIRouter(
    prefix="/api/sessions",
    tags=["sessions"],
    dependencies=[Depends(require_api_key)],
)

VALID_LANGUAGES = {"arabic", "english", "auto"}


@router.post("", response_model=CreateSessionResponse, status_code=201)
def create_session(payload: CreateSessionRequest, db: DBSession = Depends(get_db)):
    language = payload.language.lower()
    if language not in VALID_LANGUAGES:
        raise HTTPException(400, f"language must be one of {sorted(VALID_LANGUAGES)}")
    if not payload.url.strip():
        raise HTTPException(400, "url is required")

    record = SessionRecord(source_url=payload.url, language=language, status=SessionStatus.QUEUED)
    db.add(record)
    db.commit()
    db.refresh(record)

    # Enqueue the background job. The API returns immediately — the
    # frontend polls GET /api/sessions/{id} for status.
    #
    # The row is already committed at this point, so a failure to enqueue
    # would otherwise strand it in QUEUED forever: no worker ever claims it,
    # and the frontend polls "queued" indefinitely with nothing to show for
    # it. Mark it FAILED so the state is at least truthful and visible.
    try:
        process_session.delay(record.id)
    except Exception as exc:  # noqa: BLE001 — broker down, bad REDIS_URL, etc.
        record.status = SessionStatus.FAILED
        record.error_message = f"Could not enqueue processing job: {exc}"[:2000]
        db.commit()
        raise HTTPException(503, "Could not queue the session for processing. Try again shortly.")

    return CreateSessionResponse(session_id=record.id, status=record.status)


@router.get("/{session_id}", response_model=SessionStatusResponse)
def get_session(session_id: str, db: DBSession = Depends(get_db)):
    record = db.get(SessionRecord, session_id)
    if record is None:
        raise HTTPException(404, "Session not found")

    report_dto = None
    if record.report is not None:
        r: ReportRecord = record.report
        raw = r.raw_report_json
        report_dto = ReportDTO(
            overall_score=r.overall_score,
            summary=r.summary,
            detailed_scores=r.detailed_scores,
            strengths=r.strengths,
            weaknesses=r.weaknesses,
            recommendations=r.recommendations,
            categories={
                field: CategoryScoreDTO(**raw[field])
                for field in (
                    "greeting", "engagement", "teaching_quality", "student_interaction",
                    "communication", "time_management", "error_handling", "homework",
                )
            },
        )

    return SessionStatusResponse(
        session_id=record.id,
        status=record.status,
        source_url=record.source_url,
        language=record.language,
        error_message=record.error_message,
        duration_seconds=record.duration_seconds,
        created_at=record.created_at,
        updated_at=record.updated_at,
        report=report_dto,
    )


@router.get("", response_model=list[SessionStatusResponse])
def list_sessions(db: DBSession = Depends(get_db), limit: int = 50):
    records = db.query(SessionRecord).order_by(SessionRecord.created_at.desc()).limit(limit).all()
    return [get_session(r.id, db) for r in records]
