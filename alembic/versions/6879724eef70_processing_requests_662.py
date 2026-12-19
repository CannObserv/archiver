"""processing_requests, processing_commands

Revision ID: 6879724eef70
Revises: a696349b2223
Create Date: 2026-12-19 12:00:00.000000

archiver#662 slice C: processing requests. One row per client ask
(``processing_requests``), one per ``content.process`` command sent for it
(``processing_commands``). Both cascade with the source or the request; a
re-issue's predecessor is ``SET NULL``.

Empty on creation. Requests queue while ``ARCHIVER_PROCESSING_ISSUANCE`` is
unset, and nothing is sent. **Expand-only** (archiver#330 D3): two new tables
that the previous release's ORM never names.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "6879724eef70"
down_revision: str | Sequence[str] | None = "a696349b2223"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "information"


def upgrade() -> None:
    """Create the two tables and their indexes."""
    op.create_table(
        "processing_requests",
        sa.Column("request_id", sa.String(length=26), nullable=False),
        sa.Column("processor", sa.String(length=32), nullable=False),
        sa.Column("info_source_id", sa.String(length=26), nullable=False),
        sa.Column("input_digests", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("inputs", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("spec", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("spec_fingerprint", sa.Text(), nullable=False),
        sa.Column("media_type", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("empty", sa.Boolean(), nullable=True),
        sa.Column("output_digest", sa.Text(), nullable=True),
        sa.Column("output_uri", sa.Text(), nullable=True),
        sa.Column("output_size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("output_media_type", sa.Text(), nullable=True),
        sa.Column("processor_version", sa.Text(), nullable=True),
        sa.Column("fact_spec_fingerprint", sa.Text(), nullable=True),
        sa.Column("spec_schema_version", sa.Integer(), nullable=True),
        sa.Column("decided_by_command_id", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'requested', 'stored', 'failed', 'abandoned')",
            name="ck_processing_requests_state",
        ),
        sa.CheckConstraint(
            "processor IN ('audio_features', 'align')", name="ck_processing_requests_processor"
        ),
        sa.ForeignKeyConstraint(
            ["info_source_id"], [f"{S}.info_sources.info_source_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("request_id"),
        schema=S,
    )
    op.create_index(
        "ix_processing_requests_queued",
        "processing_requests",
        ["created_at"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "ix_processing_requests_key",
        "processing_requests",
        ["processor", "spec_fingerprint"],
        unique=False,
        schema=S,
    )
    op.create_index(
        "ix_processing_requests_output_digest",
        "processing_requests",
        ["output_digest"],
        unique=False,
        schema=S,
    )

    op.create_table(
        "processing_commands",
        sa.Column("command_id", sa.Text(), nullable=False),
        sa.Column("request_id", sa.String(length=26), nullable=False),
        sa.Column("reissue_of", sa.Text(), nullable=True),
        sa.Column("attempt", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("terminal", sa.Boolean(), nullable=True),
        sa.Column("last_fact_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('requested', 'stored', 'failed', 'abandoned')",
            name="ck_processing_commands_state",
        ),
        sa.CheckConstraint("attempt >= 1", name="ck_processing_commands_attempt"),
        sa.ForeignKeyConstraint(
            ["request_id"], [f"{S}.processing_requests.request_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reissue_of"], [f"{S}.processing_commands.command_id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("command_id"),
        schema=S,
    )
    op.create_index(
        "ix_processing_commands_open",
        "processing_commands",
        ["issued_at"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("closed_at IS NULL AND state = 'requested'"),
    )
    op.create_index(
        "ix_processing_commands_request",
        "processing_commands",
        ["request_id"],
        unique=False,
        schema=S,
    )


def downgrade() -> None:
    """Drop the two tables: the request history is lost (the outputs stay stored)."""
    op.drop_index("ix_processing_commands_request", table_name="processing_commands", schema=S)
    op.drop_index("ix_processing_commands_open", table_name="processing_commands", schema=S)
    op.drop_table("processing_commands", schema=S)
    op.drop_index(
        "ix_processing_requests_output_digest", table_name="processing_requests", schema=S
    )
    op.drop_index("ix_processing_requests_key", table_name="processing_requests", schema=S)
    op.drop_index("ix_processing_requests_queued", table_name="processing_requests", schema=S)
    op.drop_table("processing_requests", schema=S)
