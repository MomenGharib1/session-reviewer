"""
The single background job: transcribe a session, run it through the LLM
analyzer, and persist the result. Triggered by the API layer via
`process_session.delay(session_id)`.

Split into two @celery_app.task-free helper functions (_run_transcription,
_run_analysis) so they're independently unit-testable without needing a
running Celery worker or Redis.

Database sessions here are deliberately short-lived - see _update_session.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

from celery.signals import worker_ready

from ...config import settings
from ...database import SessionLocal
from ...models import ReportRecord, SessionRecord, SessionStatus
from ..review_engine import analyze_transcript, get_provider
from ..transcriber.pipeline import run_pipeline
from ..transcriber.schemas import Transcript
from .celery_app import MAX_JOB_SECONDS, celery_app

logger = logging.getLogger(__name__)

# Statuses that mean "work is expected to be happening". A row sitting in one of
# these with nothing actually running is a zombie: no worker will ever finish
# it, and the frontend polls it forever.
NON_TERMINAL = (
    SessionStatus.QUEUED,
    SessionStatus.DOWNLOADING,
    SessionStatus.TRANSCRIBING,
    SessionStatus.ANALYZING,
)

# Only reap rows older than the longest a job could legitimately take, plus
# slack. Judging staleness by age is crude — updated_at only moves on a status
# change, so a session mid-transcription looks identical to a dead one — and the
# cost of being wrong is killing a live job. Hence the generous margin: a zombie
# lingering an extra hour is a nuisance; reaping a running job destroys work.
STALE_AFTER = timedelta(seconds=MAX_JOB_SECONDS + 1800)


def _update_session(session_id: str, **fields: Any) -> None:
    """
    Apply field updates to a SessionRecord using a fresh, short-lived DB
    session.

    Why not hold one Session for the whole task: transcription takes minutes
    to hours, during which the task touches the database not at all. Hosted
    Postgres (Neon, RDS, ...) closes idle connections well inside that window,
    so a connection opened at task start is reliably dead by the time we want
    to record the result - failing with "SSL connection has been closed
    unexpectedly" at the worst possible moment, in the error handler, which
    then throws and leaves the row stranded in TRANSCRIBING forever with no
    error recorded.

    Opening a session per update means every write goes through the engine's
    pool checkout, and pool_pre_ping (see database.py) validates or replaces a
    dead connection first.
    """
    with SessionLocal() as db:
        record = db.get(SessionRecord, session_id)
        if record is None:
            logger.error("session %s vanished mid-job", session_id)
            return
        for key, value in fields.items():
            setattr(record, key, value)
        db.commit()


@celery_app.task(name="reap_stale_sessions")
def reap_stale_sessions() -> int:
    """
    Mark abandoned sessions FAILED.

    Nothing else reconciles them. A worker that is OOM-killed, hard-killed, or
    dies between status updates leaves its row in a non-terminal state forever —
    the task is gone, but the row still says "transcribing", so the UI spins on
    it indefinitely and the user has no way to tell a dead job from a slow one.
    (We produced three of these by hand in one afternoon; an OOM on a 4GB GPU
    will produce them for real.)

    Run it from the CLI (`python -m backend.cli reap-stale`), or on a schedule
    via celery beat. It also runs once when a worker boots — which is exactly
    when the rows a crashed worker left behind need cleaning up.
    """
    cutoff = datetime.now(timezone.utc) - STALE_AFTER
    reaped = 0
    with SessionLocal() as db:
        stale = (
            db.query(SessionRecord)
            .filter(SessionRecord.status.in_(NON_TERMINAL), SessionRecord.updated_at < cutoff)
            .all()
        )
        for record in stale:
            record.status = SessionStatus.FAILED
            record.error_message = (
                f"Abandoned: no worker finished this within "
                f"{STALE_AFTER.total_seconds() / 3600:.0f}h. The worker most likely "
                f"crashed or ran out of memory mid-job. Resubmit the URL to retry."
            )
            reaped += 1
        if reaped:
            db.commit()

    if reaped:
        logger.warning("Reaped %d stale session(s) stuck in a non-terminal state", reaped)
    return reaped


@worker_ready.connect
def _reap_on_startup(**_kwargs) -> None:
    """A booting worker is the best moment to clean up after the one that died."""
    try:
        reap_stale_sessions()
    except Exception:  # noqa: BLE001 — never block worker startup on housekeeping
        logger.exception("Startup reap failed")


def _run_transcription(source_url: str, language: str, session_id: str) -> Transcript:
    return run_pipeline(source_url, language, session_id)


def _run_analysis(transcript: Transcript):
    provider = get_provider(
        settings.LLM_PROVIDER, settings.LLM_API_KEY, settings.LLM_MODEL or None
    )
    return analyze_transcript(transcript, provider)


@celery_app.task(name="process_session", bind=True, max_retries=1)
def process_session(self, session_id: str) -> None:
    # Read what the job needs up front, then let the connection go. Everything
    # after this point is minutes of CPU work with no database involvement.
    with SessionLocal() as db:
        record = db.get(SessionRecord, session_id)
        if record is None:
            logger.error("process_session called with unknown session_id=%s", session_id)
            return

        # Refuse to re-run a session that already reached a terminal state.
        #
        # Redis has no real acks: kombu parks a delivered message in an
        # `unacked` set and restores it after visibility_timeout unless the
        # worker acks. With task_acks_late=False the ack goes out as the task
        # starts — but a worker that is SIGKILLed or OOM-killed never sends it,
        # so hours later the broker hands the job to someone else and it runs a
        # second time. Observed: two workers killed during benchmarking had
        # their tasks resurrect ~4h later and start reprocessing finished
        # sessions.
        #
        # Left alone that means duplicate GPU hours, duplicate LLM spend, and a
        # completed report being silently overwritten. Raising
        # visibility_timeout only postpones it; the durable fix is for the task
        # to be idempotent.
        if record.status in (SessionStatus.COMPLETE, SessionStatus.FAILED):
            logger.warning(
                "process_session(%s) skipped: already %s. This is a redelivered "
                "task from a worker that died without acking.",
                session_id, record.status.value,
            )
            return

        source_url, language = record.source_url, record.language

    try:
        _update_session(session_id, status=SessionStatus.DOWNLOADING)

        # run_pipeline covers download -> audio extraction -> transcribe ->
        # diarize as one blocking call; status only flips to TRANSCRIBING
        # here for UI purposes, the actual sub-steps aren't individually
        # reported. Fine for MVP - split into finer-grained status updates
        # later if the frontend needs a real progress bar.
        _update_session(session_id, status=SessionStatus.TRANSCRIBING)
        transcript = _run_transcription(source_url, language, session_id)

        _update_session(
            session_id,
            duration_seconds=transcript.duration_seconds,
            transcript_path=f"storage/transcripts/{session_id}.json",
            status=SessionStatus.ANALYZING,
        )

        report = _run_analysis(transcript)

        with SessionLocal() as db:
            db.add(ReportRecord(
                session_id=session_id,
                overall_score=report.overall_score,
                summary=report.summary,
                detailed_scores=report.detailed_scores(),
                strengths=report.strengths,
                weaknesses=report.weaknesses,
                recommendations=report.recommendations,
                raw_report_json=report.model_dump(),
            ))
            record = db.get(SessionRecord, session_id)
            record.status = SessionStatus.COMPLETE
            db.commit()

        logger.info("Session %s complete. overall_score=%d", session_id, report.overall_score)

    except Exception as exc:  # noqa: BLE001
        logger.exception("Session %s failed", session_id)
        # Recording the failure gets its own fresh connection and its own
        # error handling: if this throws too, the row is stranded in a
        # non-terminal state and the UI polls it forever, so the real error
        # must at least reach the log.
        try:
            _update_session(
                session_id,
                status=SessionStatus.FAILED,
                error_message=str(exc)[:2000],
            )
        except Exception:  # noqa: BLE001
            logger.exception(
                "Could not record failure for session %s - it will be left in a "
                "non-terminal state. Original error: %s", session_id, exc
            )
        # Don't re-raise into Celery's retry machinery by default - a
        # download/transcription failure is usually not transient
        # (bad URL, expired link, unsupported source). Flip
        # max_retries above and raise here if you want automatic
        # retries for known-transient errors instead.
