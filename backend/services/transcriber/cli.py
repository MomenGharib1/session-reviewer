"""
Standalone CLI for testing the transcription pipeline without the rest of
the backend.

Usage:
    python -m transcriber.cli --url "https://example.com/session.mp4" --language english --session-id test-001
"""
from __future__ import annotations

import argparse
import logging
import uuid

from .pipeline import run_pipeline


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the session transcription pipeline")
    parser.add_argument("--url", required=True, help="Recording URL")
    parser.add_argument(
        "--language", default="auto", choices=["arabic", "english", "auto"], help="Session language"
    )
    parser.add_argument("--session-id", default=None, help="Session ID (default: random UUID)")
    parser.add_argument("-v", "--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )

    session_id = args.session_id or f"session-{uuid.uuid4().hex[:8]}"
    transcript = run_pipeline(args.url, args.language, session_id)

    print(f"\n=== Session {session_id} ===")
    print(f"Duration: {transcript.duration_seconds:.1f}s  Language: {transcript.language}")
    print("\nSpeaker stats:")
    for s in transcript.speaker_stats:
        print(f"  {s.speaker_role.value:10s} {s.speaker_id:15s} "
              f"{s.total_talk_time_seconds:7.1f}s ({s.talk_time_percentage}%)  segments={s.segment_count}")
    print("\nTranscript preview:")
    print(transcript.to_plain_transcript()[:1500])
    print(f"\nFull transcript saved under storage/transcripts/{session_id}.json")


if __name__ == "__main__":
    main()
