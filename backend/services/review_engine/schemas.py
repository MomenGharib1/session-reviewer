"""
The structured output contract for the LLM analysis stage.

This mirrors the QA rubric from the spec exactly (8 categories, each /10,
plus an overall /100) so the report renders directly without translation
logic on the frontend.
"""
from __future__ import annotations

from pydantic import BaseModel, Field


class CategoryScore(BaseModel):
    score: int = Field(..., ge=0, le=10)
    justification: str = Field(..., description="1-3 sentences explaining the score")
    evidence: list[str] = Field(
        default_factory=list,
        description="Short transcript snippets (<20 words each) that support this score. "
        "Empty if nothing specific stood out.",
    )
    # Index-aligned with `evidence`. Holds the ORIGINAL-language quote when that
    # quote was translated (e.g. an Arabic session -> English report), or "" where
    # the evidence was already English. Filled by the post-analysis translation
    # pass, never by the model — so it defaults empty and older reports simply
    # don't have it (the UI treats missing/blank as "English only").
    evidence_original: list[str] = Field(default_factory=list)


class QAReport(BaseModel):
    overall_score: int = Field(..., ge=0, le=100)
    summary: str = Field(..., description="2-4 sentence overview of the session")

    greeting: CategoryScore
    engagement: CategoryScore
    teaching_quality: CategoryScore
    student_interaction: CategoryScore
    communication: CategoryScore
    time_management: CategoryScore
    error_handling: CategoryScore
    homework: CategoryScore

    strengths: list[str] = Field(..., description="3-6 bullet points")
    weaknesses: list[str] = Field(..., description="2-5 bullet points")
    recommendations: list[str] = Field(..., description="3-6 actionable, specific bullet points")

    def detailed_scores(self) -> dict[str, int]:
        return {
            "greeting": self.greeting.score,
            "engagement": self.engagement.score,
            "teaching_quality": self.teaching_quality.score,
            "student_interaction": self.student_interaction.score,
            "communication": self.communication.score,
            "time_management": self.time_management.score,
            "error_handling": self.error_handling.score,
            "homework": self.homework.score,
            "overall": self.overall_score,
        }


# JSON schema used for LLM structured-output enforcement (Gemini response_schema
# and Anthropic forced tool-use both consume a JSON-schema-shaped dict).
#
# Written by hand rather than via QAReport.model_json_schema() — pydantic v2
# emits nested models as $ref/$defs, which Gemini's response_schema does not
# support and Anthropic's tool input_schema handles inconsistently. Inlining
# keeps this portable across providers. Keep this in sync with QAReport above.
def _category_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "score": {"type": "integer", "minimum": 0, "maximum": 10},
            "justification": {"type": "string"},
            "evidence": {
                "type": "array",
                # The field description is load-bearing: structured-output models
                # weight it heavily, and the system prompt's translate-evidence
                # rule alone was NOT enough — on a real Arabic session the model
                # pasted 10/12 quotes back in Arabic. Restating the requirement
                # here, on the exact field, is what makes it stick.
                "items": {
                    "type": "string",
                    "description": (
                        "One short supporting quote (<20 words) copied VERBATIM from the "
                        "transcript in its original language — do not translate or "
                        "paraphrase. Start with the speaker label and the [MM:SS] "
                        "timestamp exactly as they appear, then the exact quoted words."
                    ),
                },
            },
        },
        "required": ["score", "justification", "evidence"],
    }


CATEGORY_FIELDS = [
    "greeting",
    "engagement",
    "teaching_quality",
    "student_interaction",
    "communication",
    "time_management",
    "error_handling",
    "homework",
]

QA_REPORT_JSON_SCHEMA = {
    "type": "object",
    "properties": {
        "overall_score": {"type": "integer", "minimum": 0, "maximum": 100},
        "summary": {"type": "string"},
        **{field: _category_schema() for field in CATEGORY_FIELDS},
        "strengths": {"type": "array", "items": {"type": "string"}},
        "weaknesses": {"type": "array", "items": {"type": "string"}},
        "recommendations": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["overall_score", "summary", *CATEGORY_FIELDS, "strengths", "weaknesses", "recommendations"],
}
