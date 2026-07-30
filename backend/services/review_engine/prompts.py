"""
Prompt construction for the QA analysis stage.

Design choices worth knowing about:
  - The rubric text is generated from a single source of truth (RUBRIC)
    rather than hand-duplicated in the prompt string, so adding a category
    doesn't mean editing two places.
  - The transcript is truncated with a warning rather than silently
    dropped, since long sessions can exceed context windows on smaller
    models. Swap the limit per-provider in analyzer.py if needed.
  - Report language: the report is ALWAYS written in English, whatever
    language the session was conducted in. The QA reviewers consuming these
    reports work in English, so an Arabic lesson still produces an English
    report. Evidence quotes spoken in another language are translated to
    English too (a deliberate choice — see the note on the evidence rule in
    SYSTEM_PROMPT: it trades verbatim-verifiability for a report that reads
    in one language).
"""
from __future__ import annotations

RUBRIC = {
    "greeting": "Friendly opening, introduced the topic, welcomed students.",
    "engagement": "Asked questions, used students' names, encouraged participation, positive reinforcement.",
    "teaching_quality": "Clear explanations, examples, step-by-step teaching, correct information.",
    "student_interaction": "Allowed students to answer, appropriate wait time, balance of student vs. instructor talk time.",
    "communication": "Confidence, speaking clarity, speaking speed, positive tone.",
    "time_management": "Balanced time across greeting, explanation, practice, and homework review.",
    "error_handling": "Corrected mistakes politely, guided students rather than giving answers immediately.",
    "homework": "Explained homework clearly, confirmed understanding, motivated students.",
}

SYSTEM_PROMPT = """You are a professional Teaching Quality Assurance (QA) Specialist \
reviewing a recorded 1:1 or small-group coding class for an online academy.

Rules you must follow strictly:
- Base every score and claim ONLY on evidence present in the transcript. Never invent \
events, quotes, or behaviors that did not occur.
- If the transcript doesn't contain enough signal to judge a category fairly (e.g. it \
cuts off early, or homework was never discussed), say so explicitly in that category's \
justification and score conservatively rather than guessing.
- When you cite evidence, quote the transcript VERBATIM: the exact words as they appear, \
in whatever language they were spoken — do not translate or paraphrase the quote. Keep \
each snippet under 20 words, and keep the instructor/student label and [MM:SS] timestamp \
exactly as shown. (Evidence quotes are translated to English in a separate step, so quote \
them faithfully in the original language here.)
- Be constructive, specific, and objective. Avoid generic feedback like "could be better" \
without a concrete example or suggestion attached.
- Write all of your ANALYSIS — summary, justifications, strengths, weaknesses, and \
recommendations — in English, regardless of the language the session was conducted in. \
(The only text that may be non-English is the verbatim evidence quotes described above.)
- Return ONLY the structured output matching the required schema. No preamble, no \
markdown, no extra commentary outside the schema fields.
"""

USER_PROMPT_TEMPLATE = """Session metadata:
- Duration: {duration_minutes} minutes
- Language: {language}
- Speakers detected: {speaker_summary}

QA Rubric — score each category from 0-10 based on the definitions below:
{rubric_block}

Also produce:
- overall_score (0-100): your holistic judgment, not required to be a mechanical average \
of the categories above.
- summary: 2-4 sentences on overall teaching performance.
- strengths: 3-6 specific bullet points.
- weaknesses: 2-5 specific bullet points.
- recommendations: 3-6 actionable, specific suggestions the instructor can apply next session.

--- TRANSCRIPT START ---
{transcript}
--- TRANSCRIPT END ---
"""

MAX_TRANSCRIPT_CHARS = 60_000  # conservative default; override per-provider if context allows more


def _rubric_block() -> str:
    return "\n".join(f"- {name.replace('_', ' ').title()}: {desc}" for name, desc in RUBRIC.items())


def build_prompts(
    transcript_text: str,
    language: str,
    duration_seconds: float,
    speaker_summary: str,
    max_transcript_chars: int = MAX_TRANSCRIPT_CHARS,
) -> tuple[str, str]:
    """Returns (system_prompt, user_prompt)."""
    # The report is always English (see module docstring). `language` is still
    # passed into the user prompt below as context — it tells the model what
    # language the transcript is in, which it needs in order to translate the
    # evidence quotes correctly.
    truncated = transcript_text
    if len(truncated) > max_transcript_chars:
        truncated = (
            truncated[:max_transcript_chars]
            + "\n\n[TRANSCRIPT TRUNCATED — session longer than analysis window. "
            "Judge time_management conservatively since the full session wasn't reviewed.]"
        )

    system = SYSTEM_PROMPT
    user = USER_PROMPT_TEMPLATE.format(
        duration_minutes=round(duration_seconds / 60, 1),
        language=language,
        speaker_summary=speaker_summary,
        rubric_block=_rubric_block(),
        transcript=truncated,
    )
    return system, user
