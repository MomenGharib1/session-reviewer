"""
Speaker attribution from text alone, as an alternative to acoustic diarization.

WHY THIS EXISTS
---------------
pyannote is correct but it is ~85% of the pipeline's runtime: measured, a
48.5-minute session spent 45 of its 60 GPU-minutes diarizing, on a GTX 1650
running at 98% utilisation. There is no headroom to reclaim — the card is the
ceiling — and that put a 60-minute session at ~65 minutes end to end, past the
point where a human could just watch the lesson themselves.

Whisper already gives us timestamped segments. For a 1-to-1 teaching session the
roles are strongly implied by what is said: the person giving instructions and
asking questions they know the answer to is the instructor. So we ask the LLM.

WHAT WE MEASURED (2026-07-17, real 48.5-min session)
----------------------------------------------------
Against pyannote's labels on the same transcript:

  - per-segment agreement: 73%
  - talk-time: instructor 71.1% (LLM) vs 59.8% (pyannote)
  - BUT the QA report scored **65 either way**, every category within +/-1.

That last line is the whole argument. The product does not ship segment labels;
it ships a scored report. Two attributions that disagree on a third of segments
produced the same verdict.

Caveats, honestly:
  - n=1. One session. The +/-1 category wobble may just be LLM run-to-run
    variance — that baseline has not been measured.
  - pyannote is NOT ground truth here: it found THREE speakers in a 1:1 lesson
    and the talk-time heuristic labelled the 5.4% cluster "student". Several
    disagreements looked like the LLM was the one getting it right
    ("And then export var speed." reads as instruction-giving, not a student).
  - Talk-time really is ~11pp off. It did not move the score on this session,
    but a session hinging on talk-time balance might land differently.

Set DIARIZATION_BACKEND=pyannote to go back to acoustics.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .schemas import SpeakerRole, TranscriptSegment

if TYPE_CHECKING:
    # Import for typing only. At runtime this would be a circular import:
    # review_engine.analyzer imports transcriber.schemas, which initialises the
    # transcriber package, whose pipeline imports this module — so importing
    # LLMProvider here for real means whether the app starts depends on which
    # package Python happens to touch first. (tasks.py imports review_engine
    # before transcriber, which is exactly the order that breaks.)
    #
    # `from __future__ import annotations` makes the annotation below a string,
    # so nothing is evaluated at runtime.
    from ..review_engine.analyzer import LLMProvider

logger = logging.getLogger(__name__)


class AttributionError(Exception):
    pass


_SYSTEM = (
    "You reconstruct who is speaking in a recorded 1-to-1 online coding lesson.\n"
    "There is ONE instructor and ONE student. Occasionally a parent joins briefly — "
    "label a parent 'student', since they are not the instructor.\n\n"
    "You receive the complete transcript: numbered segments with start times and no "
    "speaker labels. Split it into TURNS — contiguous runs of segments spoken by the "
    "same person — and say who owns each turn.\n\n"
    "Telling them apart:\n"
    "- INSTRUCTOR: explains concepts, gives step-by-step instructions ('now type X', "
    "'and then export var speed'), asks questions they already know the answer to, "
    "corrects mistakes, praises, manages time and agenda, drives the lesson.\n"
    "- STUDENT: answers, reports what they see ('it says error', '687'), asks for help, "
    "says they're stuck, follows instructions, confirms ('okay', 'yeah').\n\n"
    "Rules:\n"
    "- Turns must be CONTIGUOUS and cover EVERY index with no gaps and no overlaps: "
    "turn[k].to + 1 == turn[k+1].from, always.\n"
    "- Consecutive turns alternate speakers — that is what makes them separate turns.\n"
    "- Real lessons have LONG turns: an explanation is many consecutive segments by one "
    "person. Do not alternate every segment; that is the classic failure mode. Typical "
    "turn length is 2-6 segments.\n"
    "- Short fillers ('yeah', 'okay', 'mhm') usually belong to the listener interrupting "
    "briefly. Only start a new turn if the conversation genuinely changes hands."
)

_SCHEMA = {
    "type": "object",
    "properties": {
        "turns": {
            "type": "array",
            "description": "Contiguous speaker turns covering every segment index, in order.",
            "items": {
                "type": "object",
                "properties": {
                    "from": {"type": "integer", "description": "first segment index in this turn"},
                    "to": {"type": "integer", "description": "last segment index in this turn, inclusive"},
                    "role": {"type": "string", "enum": ["instructor", "student"]},
                },
                "required": ["from", "to", "role"],
            },
        }
    },
    "required": ["turns"],
}

# Ask for turns over at most this many segments per call. Turn ranges compress
# ~4:1 against per-segment labels, but a very long session can still overflow
# the output cap and come back truncated.
_MAX_SEGMENTS_PER_CALL = 400


def attribute_speakers(
    segments: list[TranscriptSegment],
    provider: "LLMProvider",
) -> list[TranscriptSegment]:
    """
    Assign speaker_role/speaker_id to every segment using the LLM.

    Mutates and returns the segments. Never raises for a bad LLM answer: any
    index the model fails to cover falls back to STUDENT and is logged. A wrong
    label on a few segments degrades a rubric score slightly; refusing to produce
    a report at all is worse.
    """
    if not segments:
        return segments

    for start in range(0, len(segments), _MAX_SEGMENTS_PER_CALL):
        end = min(start + _MAX_SEGMENTS_PER_CALL, len(segments))
        _attribute_range(segments, start, end, provider)

    unresolved = [s for s in segments if s.speaker_role == SpeakerRole.UNKNOWN]
    if unresolved:
        logger.warning(
            "LLM attribution left %d/%d segments unlabelled; defaulting them to student",
            len(unresolved), len(segments),
        )
        for s in unresolved:
            s.speaker_role = SpeakerRole.STUDENT

    for s in segments:
        s.speaker_id = f"LLM_{s.speaker_role.value.upper()}"

    turns = sum(1 for a, b in zip(segments, segments[1:]) if a.speaker_role != b.speaker_role)
    inst = sum(1 for s in segments if s.speaker_role == SpeakerRole.INSTRUCTOR)
    logger.info(
        "LLM attribution: %d segments -> %d instructor / %d student, %d speaker turns",
        len(segments), inst, len(segments) - inst, turns + 1,
    )
    return segments


def _attribute_range(
    segments: list[TranscriptSegment],
    start: int,
    end: int,
    provider: "LLMProvider",
) -> None:
    # The model sees the WHOLE transcript regardless of which slice it labels:
    # attribution depends on who spoke before, and a window that starts blind
    # measurably flip-flops (368 speaker switches against a true ~198).
    lines = "\n".join(
        f"{i}\t[{s.start:.1f}]\t{s.text.strip()}" for i, s in enumerate(segments)
    )
    user = (
        f"Full transcript of a 1-to-1 coding lesson, {len(segments)} segments "
        f"(0 to {len(segments)-1}):\n\n{lines}\n\n"
        f"=== TASK ===\n"
        f"Using the whole conversation above as context, split segments {start} to "
        f"{end-1} into speaker turns. Cover every index in that range."
    )

    try:
        raw = provider.generate_structured(_SYSTEM, user, _SCHEMA)
    except Exception as exc:  # noqa: BLE001
        raise AttributionError(f"LLM speaker attribution failed: {exc}") from exc

    applied = 0
    for turn in raw.get("turns", []):
        try:
            lo, hi = int(turn["from"]), int(turn["to"])
            role = SpeakerRole.INSTRUCTOR if turn["role"] == "instructor" else SpeakerRole.STUDENT
        except (KeyError, ValueError, TypeError):
            continue
        # Clamp to the requested range: models occasionally return turns that
        # spill past what was asked for, and letting them overwrite a
        # neighbouring window's labels would silently corrupt it.
        for i in range(max(lo, start), min(hi + 1, end)):
            segments[i].speaker_role = role
            applied += 1

    logger.debug("Attributed %d/%d segments in range %d-%d", applied, end - start, start, end - 1)
