"""
Application-wide settings, separate from transcriber/config.py which only
covers the transcription pipeline's own knobs. Both read from the same
.env in practice.
"""
import os
from pathlib import Path

from dotenv import load_dotenv

# Load backend/.env before any os.getenv call below runs. Without this the
# .env both READMEs tell you to create is silently ignored and every setting
# falls back to its default (most visibly, LLM_API_KEY ends up empty and the
# analysis stage fails deep inside the Celery worker).
#
# override=False so a real environment variable — what you'd use in
# production — always beats the checked-out .env file.
load_dotenv(Path(__file__).resolve().parent / ".env", override=False)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


class Settings:
    # --- Database ---
    DATABASE_URL: str = os.getenv("DATABASE_URL", "postgresql+psycopg2://postgres:postgres@localhost:5432/session_reviewer")

    # --- Job queue ---
    REDIS_URL: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")

    # --- LLM ---
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "gemini")  # "gemini" | "anthropic"
    LLM_API_KEY: str = os.getenv("LLM_API_KEY", "")
    LLM_MODEL: str = os.getenv("LLM_MODEL", "")  # empty -> provider default

    # --- API ---
    CORS_ORIGINS: list[str] = os.getenv("CORS_ORIGINS", "http://localhost:3000").split(",")

    # --- Auth ---
    # Every /api/sessions route requires a valid X-API-Key header. Mint keys
    # with `python -m backend.cli create-key --name <who>`. Defaults to on:
    # an API that accepts recording URLs from anyone shouldn't become open by
    # forgetting a flag. Set AUTH_ENABLED=false only for local throwaway runs.
    AUTH_ENABLED: bool = _env_bool("AUTH_ENABLED", True)

    def validate(self) -> None:
        if not self.LLM_API_KEY:
            raise RuntimeError(
                "LLM_API_KEY is not set — the analysis stage will fail without it. "
                "Copy backend/.env.example to backend/.env and fill it in."
            )
        if self.LLM_PROVIDER not in {"gemini", "anthropic"}:
            raise RuntimeError(
                f"LLM_PROVIDER must be 'gemini' or 'anthropic', got {self.LLM_PROVIDER!r}."
            )


settings = Settings()
