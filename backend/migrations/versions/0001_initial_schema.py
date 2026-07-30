"""Initial schema: sessions, reports, api_keys

Baselines what init_db()/create_all used to produce, plus the api_keys table
that API-key auth needs.

If you have an existing dev database created by the old create_all path, the
tables already exist — stamp instead of upgrading:

    alembic stamp head

Revision ID: 0001
Revises:
Create Date: 2026-07-16
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "0001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# Mirrors models.SessionStatus. Spelled out literally rather than imported so
# this migration keeps describing the schema *as of this revision* even after
# the enum in models.py gains or loses a member.
#
# SQLAlchemy's Enum(PyEnumClass) persists member NAMES, not values — the DB
# holds 'QUEUED', not 'queued'. Keep these uppercase to match.
SESSION_STATUS = sa.Enum(
    "QUEUED",
    "DOWNLOADING",
    "TRANSCRIBING",
    "ANALYZING",
    "COMPLETE",
    "FAILED",
    name="sessionstatus",
)


def upgrade() -> None:
    op.create_table(
        "sessions",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("language", sa.String(), nullable=False),
        sa.Column("status", SESSION_STATUS, nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("duration_seconds", sa.Float(), nullable=True),
        sa.Column("transcript_path", sa.String(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    # The sessions list endpoint orders by created_at desc; without this it's
    # a full scan + sort once the table is non-trivial.
    op.create_index("ix_sessions_created_at", "sessions", ["created_at"])

    op.create_table(
        "reports",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("overall_score", sa.Integer(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("detailed_scores", sa.JSON(), nullable=False),
        sa.Column("strengths", sa.JSON(), nullable=False),
        sa.Column("weaknesses", sa.JSON(), nullable=False),
        sa.Column("recommendations", sa.JSON(), nullable=False),
        sa.Column("raw_report_json", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.ForeignKeyConstraint(["session_id"], ["sessions.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("session_id"),
    )

    op.create_table(
        "api_keys",
        sa.Column("id", sa.String(), nullable=False),
        sa.Column("name", sa.String(), nullable=False),
        sa.Column("key_hash", sa.String(length=64), nullable=False),
        sa.Column("prefix", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    # Unique: every auth request is an exact lookup on this column.
    op.create_index("ix_api_keys_key_hash", "api_keys", ["key_hash"], unique=True)


def downgrade() -> None:
    op.drop_index("ix_api_keys_key_hash", table_name="api_keys")
    op.drop_table("api_keys")
    op.drop_table("reports")
    op.drop_index("ix_sessions_created_at", table_name="sessions")
    op.drop_table("sessions")
    # Postgres keeps the enum type after its last table is dropped; without
    # this, re-running upgrade fails with "type sessionstatus already exists".
    SESSION_STATUS.drop(op.get_bind(), checkfirst=True)
