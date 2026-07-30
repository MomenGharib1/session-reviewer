"""
Runs the transcript through an LLM and returns a validated QAReport.

Two providers are supported behind one interface — swap via
LLM_PROVIDER=gemini|anthropic in the environment. Both are forced into
structured output (not "please return JSON" prompting) so a malformed
response is rare, but we still validate through pydantic and retry once
on failure rather than trusting the API blindly.
"""
from __future__ import annotations

import json
import logging
from abc import ABC, abstractmethod

from pydantic import ValidationError

from ..transcriber.schemas import Transcript
from .prompts import build_prompts
from .schemas import QA_REPORT_JSON_SCHEMA, QAReport

logger = logging.getLogger(__name__)


class AnalysisError(Exception):
    pass


class LLMQuotaError(Exception):
    """
    The provider refused the request on quota/rate grounds.

    Deliberately NOT a subclass of AnalysisError: analyze_transcript retries
    AnalysisError, and retrying a quota rejection is actively harmful — every
    attempt counts against the same allowance. Gemini's free tier for
    gemini-3.5-flash is 20 requests *per day*; a retry loop burns it in
    seconds and then everything fails for the rest of the day.
    """


class LLMProvider(ABC):
    @abstractmethod
    def generate_structured(self, system_prompt: str, user_prompt: str, json_schema: dict) -> dict:
        """Return a raw dict matching json_schema."""
        raise NotImplementedError


# Gemini's response_schema is not JSON Schema — it's a narrower proto that
# accepts only these keys. Anything else raises
# "ValueError: Unknown field for Schema: <key>" at call time.
_GEMINI_SCHEMA_KEYS = frozenset(
    {"type", "format", "description", "nullable", "enum", "items", "properties", "required"}
)


def _sanitize_schema_for_gemini(node: dict) -> dict:
    """
    Translate our JSON-schema-shaped dict into what Gemini accepts.

    QA_REPORT_JSON_SCHEMA carries `minimum`/`maximum` on the score fields.
    Gemini rejects both outright, which made the *default* provider fail on
    every call with "Unknown field for Schema: minimum".

    Dropping the bounds silently would let the model emit score: 47 out of 10,
    so instead they're folded into the field's description — Gemini still gets
    told the range, just in prose rather than as a constraint. Hard enforcement
    is unaffected: QAReport's pydantic ge/le validators reject out-of-range
    values, and analyze_transcript retries on ValidationError.
    """
    if not isinstance(node, dict):
        return node

    out: dict = {}
    for key, value in node.items():
        if key not in _GEMINI_SCHEMA_KEYS:
            continue
        if key == "properties" and isinstance(value, dict):
            out[key] = {k: _sanitize_schema_for_gemini(v) for k, v in value.items()}
        elif key == "items":
            out[key] = _sanitize_schema_for_gemini(value)
        else:
            out[key] = value

    lo, hi = node.get("minimum"), node.get("maximum")
    if lo is not None or hi is not None:
        bounds = f"Must be an integer between {lo} and {hi} inclusive."
        out["description"] = f"{out['description']} {bounds}".strip() if out.get("description") else bounds

    return out


class GeminiProvider(LLMProvider):
    """MVP default — free tier is workable for early volume."""

    def __init__(self, api_key: str, model: str = "gemini-2.0-flash"):
        import google.generativeai as genai

        genai.configure(api_key=api_key)
        self._genai = genai
        self._model_name = model

    def generate_structured(self, system_prompt: str, user_prompt: str, json_schema: dict) -> dict:
        from google.api_core import exceptions as gexc

        model = self._genai.GenerativeModel(
            model_name=self._model_name,
            system_instruction=system_prompt,
            generation_config={
                "response_mime_type": "application/json",
                "response_schema": _sanitize_schema_for_gemini(json_schema),
            },
        )
        try:
            # retry=None disables the SDK's built-in backoff, which is the
            # wrong behaviour for the error we care most about: left on, a
            # single analyze call spends minutes quietly re-sending a request
            # the server already refused, and every attempt is charged against
            # the daily free-tier allowance — which is how 20 requests/day
            # evaporate on one transcript. Retry policy is decided below
            # per error type instead, because quota and transient failures
            # want opposite treatment.
            response = model.generate_content(user_prompt, request_options={"retry": None})
        except gexc.ResourceExhausted as exc:
            # Quota/rate rejection — retrying makes it strictly worse.
            raise LLMQuotaError(
                f"{self._model_name} refused the request: free-tier quota exhausted. "
                f"Gemini's free tier is metered per model AND per day (gemini-3.5-flash "
                f"allows 20 requests/day), so this will keep failing until the quota "
                f"resets — retrying now only makes it worse. Either wait for the reset, "
                f"enable billing on the Google Cloud project, or switch to "
                f"LLM_PROVIDER=anthropic. Original: {str(exc)[:200]}"
            ) from exc
        except (gexc.ServiceUnavailable, gexc.DeadlineExceeded, gexc.InternalServerError) as exc:
            # Transient server-side failure (503 "high demand", timeouts).
            # Raised as AnalysisError specifically so analyze_transcript's
            # retry loop picks it up — the opposite of the quota case above.
            raise AnalysisError(
                f"{self._model_name} was temporarily unavailable ({type(exc).__name__}): "
                f"{str(exc)[:200]}"
            ) from exc
        return json.loads(response.text)


class AnthropicProvider(LLMProvider):
    """Higher quality / more reliable structured output, paid per-token."""

    def __init__(self, api_key: str, model: str = "claude-sonnet-4-6"):
        import anthropic

        self._client = anthropic.Anthropic(api_key=api_key)
        self._model = model

    def generate_structured(self, system_prompt: str, user_prompt: str, json_schema: dict) -> dict:
        tool_name = "submit_qa_report"
        response = self._client.messages.create(
            model=self._model,
            max_tokens=4096,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
            tools=[
                {
                    "name": tool_name,
                    "description": "Submit the completed QA report.",
                    "input_schema": json_schema,
                }
            ],
            tool_choice={"type": "tool", "name": tool_name},
        )
        for block in response.content:
            if block.type == "tool_use" and block.name == tool_name:
                return block.input
        raise AnalysisError("Model did not return a tool_use block with the QA report.")


def get_provider(provider_name: str, api_key: str, model: str | None = None) -> LLMProvider:
    if provider_name == "gemini":
        return GeminiProvider(api_key, model) if model else GeminiProvider(api_key)
    if provider_name == "anthropic":
        return AnthropicProvider(api_key, model) if model else AnthropicProvider(api_key)
    raise ValueError(f"Unknown LLM_PROVIDER '{provider_name}', expected 'gemini' or 'anthropic'")


def _speaker_summary(transcript: Transcript) -> str:
    parts = []
    for s in transcript.speaker_stats:
        parts.append(f"{s.speaker_role.value} ({s.speaker_id}): {s.talk_time_percentage}% of talk time")
    return "; ".join(parts) if parts else "unknown"


_CATEGORY_FIELDS = (
    "greeting", "engagement", "teaching_quality", "student_interaction",
    "communication", "time_management", "error_handling", "homework",
)


def _has_non_english(text: str) -> bool:
    """True if the string carries Arabic (or other non-Latin) script."""
    for ch in text:
        o = ord(ch)
        # Arabic + Arabic Supplement/Extended-A blocks.
        if 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F or 0x08A0 <= o <= 0x08FF:
            return True
    return False


def _ensure_english_evidence(report: QAReport, provider: LLMProvider) -> QAReport:
    """
    Translate any evidence quote that came back in a non-English script.

    The report prompt tells the model to translate evidence, and the evidence
    field description repeats it — but on a real Arabic session the report model
    (gemini flash-lite) still pasted most quotes back verbatim in Arabic: its
    instinct to quote literally beats a translate instruction competing with the
    scoring/justifying it's doing in the same call.

    A dedicated pass fixes it reliably because it has ONE job. Speaker label and
    [MM:SS] timestamp are preserved; only the spoken words are translated. If the
    pass fails for any reason, the original evidence is kept rather than dropped —
    a report with an Arabic quote is worse than English, but far better than no
    report.
    """
    items: list[tuple[str, int, str]] = []
    for field in _CATEGORY_FIELDS:
        for i, ev in enumerate(getattr(report, field).evidence):
            if _has_non_english(ev):
                items.append((field, i, ev))
    if not items:
        return report

    # Preserve the original-language quotes so the report can show them alongside
    # the English translation. Aligned per category; "" where the quote was
    # already English (e.g. code-switched terms in an Arabic session).
    for field in _CATEGORY_FIELDS:
        cat = getattr(report, field)
        cat.evidence_original = [""] * len(cat.evidence)

    logger.info("Translating %d non-English evidence quote(s) to English", len(items))
    schema = {
        "type": "object",
        "properties": {
            "translations": {
                "type": "array",
                "items": {"type": "string"},
                "description": "English translations, one per input quote, in the same order.",
            }
        },
        "required": ["translations"],
    }
    numbered = "\n".join(f"{n}. {text}" for n, (_, _, text) in enumerate(items))
    system = (
        "You translate short quotes from a teaching session into English. "
        "Each quote begins with a SPEAKER label and a [MM:SS] timestamp — keep those "
        "EXACTLY as given, and translate only the spoken words after them into natural "
        "English. Return exactly one translation per input, in the same order."
    )
    user = f"Translate these {len(items)} quotes into English:\n\n{numbered}"

    try:
        raw = provider.generate_structured(system, user, schema)
        translations = raw.get("translations", [])
        if len(translations) != len(items):
            logger.warning(
                "Evidence translation returned %d for %d quotes; keeping originals",
                len(translations), len(items),
            )
            return report
        for (field, idx, original), translated in zip(items, translations):
            if translated and not _has_non_english(translated):
                cat = getattr(report, field)
                cat.evidence[idx] = translated          # English, shown as the aid
                cat.evidence_original[idx] = original    # original quote, shown as evidence
    except Exception as exc:  # noqa: BLE001 — never fail a report over evidence polish
        logger.warning("Evidence translation pass failed, keeping originals: %s", exc)

    return report


def analyze_transcript(transcript: Transcript, provider: LLMProvider, max_retries: int = 1) -> QAReport:
    system_prompt, user_prompt = build_prompts(
        transcript_text=transcript.to_plain_transcript(),
        language=transcript.language,
        duration_seconds=transcript.duration_seconds,
        speaker_summary=_speaker_summary(transcript),
    )

    last_error: Exception | None = None
    for attempt in range(max_retries + 1):
        try:
            raw = provider.generate_structured(system_prompt, user_prompt, QA_REPORT_JSON_SCHEMA)
            report = QAReport.model_validate(raw)
            # The report prose is reliably English, but evidence quotes from a
            # non-English session often aren't — a dedicated pass guarantees it.
            return _ensure_english_evidence(report, provider)
        except (ValidationError, json.JSONDecodeError, AnalysisError) as exc:
            last_error = exc
            logger.warning("Analysis attempt %d/%d failed validation: %s", attempt + 1, max_retries + 1, exc)

    raise AnalysisError(f"LLM analysis failed after {max_retries + 1} attempts: {last_error}")
