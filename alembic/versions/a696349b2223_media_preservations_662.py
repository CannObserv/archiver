"""media_preservations, media_commands, media_outputs

Revision ID: a696349b2223
Revises: d3a7c1e5b9f2
Create Date: 2026-12-19 08:00:00.000000

archiver#662 slice B: media preservation (#410 Q7). One row per request
(``media_preservations``), one per ``content.media`` command sent for it
(``media_commands``), and one per output a fact reported (``media_outputs``).
Everything cascades with the item, source or preservation; the assignment and
a re-issue's predecessor are ``SET NULL``.

Empty on creation. Requests queue while ``ARCHIVER_MEDIA_ISSUANCE`` is unset,
and nothing is sent. **Expand-only** (archiver#330 D3): three new tables that the
previous release's ORM never names.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "a696349b2223"
down_revision: str | Sequence[str] | None = "d3a7c1e5b9f2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "information"


def upgrade() -> None:
    """Create the three tables and their indexes."""
    op.create_table(
        "media_preservations",
        sa.Column("preservation_id", sa.String(length=26), nullable=False),
        sa.Column("info_item_id", sa.String(length=26), nullable=False),
        sa.Column("info_source_id", sa.String(length=26), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("outputs", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("kind", sa.String(length=10), nullable=True),
        sa.Column("info_item_rep_spec_id", sa.String(length=26), nullable=True),
        sa.Column("destination", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("source_credentials_alias", sa.Text(), nullable=True),
        sa.Column("refresh", sa.Boolean(), server_default=sa.text("false"), nullable=False),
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
        sa.Column("tools", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("fetched", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("stored_command_id", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'requested', 'stored', 'failed', 'abandoned')",
            name="ck_media_preservations_state",
        ),
        sa.CheckConstraint(
            "kind IS NULL OR kind IN ('video', 'audio')", name="ck_media_preservations_kind"
        ),
        sa.ForeignKeyConstraint(
            ["info_item_id"], [f"{S}.info_items.info_item_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["info_source_id"], [f"{S}.info_sources.info_source_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["info_item_rep_spec_id"], [f"{S}.info_item_rep_specs.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("preservation_id"),
        schema=S,
    )
    op.create_index(
        "ix_media_preservations_queued",
        "media_preservations",
        ["created_at"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("state = 'queued'"),
    )
    op.create_index(
        "ix_media_preservations_item_source",
        "media_preservations",
        ["info_item_id", "info_source_id"],
        unique=False,
        schema=S,
    )

    op.create_table(
        "media_commands",
        sa.Column("command_id", sa.Text(), nullable=False),
        sa.Column("preservation_id", sa.String(length=26), nullable=False),
        sa.Column("reissue_of", sa.Text(), nullable=True),
        sa.Column("attempt", sa.SmallInteger(), server_default=sa.text("1"), nullable=False),
        sa.Column(
            "issued_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
        ),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("status_code", sa.Integer(), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=True),
        sa.Column("terminal", sa.Boolean(), nullable=True),
        sa.Column("last_fact_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('requested', 'stored', 'failed', 'abandoned')",
            name="ck_media_commands_state",
        ),
        sa.CheckConstraint("attempt >= 1", name="ck_media_commands_attempt"),
        sa.ForeignKeyConstraint(
            ["preservation_id"], [f"{S}.media_preservations.preservation_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["reissue_of"], [f"{S}.media_commands.command_id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("command_id"),
        schema=S,
    )
    op.create_index(
        "ix_media_commands_open",
        "media_commands",
        ["issued_at"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("closed_at IS NULL AND state = 'requested'"),
    )
    op.create_index(
        "ix_media_commands_preservation",
        "media_commands",
        ["preservation_id"],
        unique=False,
        schema=S,
    )

    op.create_table(
        "media_outputs",
        sa.Column("preservation_id", sa.String(length=26), nullable=False),
        sa.Column("output", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("command_id", sa.Text(), nullable=True),
        sa.Column("content_fingerprint", sa.Text(), nullable=True),
        sa.Column("uri", sa.Text(), nullable=True),
        sa.Column("public_url", sa.Text(), nullable=True),
        sa.Column("media_type", sa.Text(), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=True),
        sa.Column("source_sha256", sa.Text(), nullable=True),
        sa.Column("method", sa.Text(), nullable=True),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.CheckConstraint(
            "status IN ('stored', 'failed', 'not_applicable')", name="ck_media_outputs_status"
        ),
        sa.ForeignKeyConstraint(
            ["preservation_id"], [f"{S}.media_preservations.preservation_id"], ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("preservation_id", "output"),
        schema=S,
    )
    op.create_index(
        "ix_media_outputs_fingerprint",
        "media_outputs",
        ["content_fingerprint"],
        unique=False,
        schema=S,
    )


def downgrade() -> None:
    """Drop the three tables: the preservation history is lost (the media stays stored)."""
    op.drop_index("ix_media_outputs_fingerprint", table_name="media_outputs", schema=S)
    op.drop_table("media_outputs", schema=S)
    op.drop_index("ix_media_commands_preservation", table_name="media_commands", schema=S)
    op.drop_index("ix_media_commands_open", table_name="media_commands", schema=S)
    op.drop_table("media_commands", schema=S)
    op.drop_index("ix_media_preservations_item_source", table_name="media_preservations", schema=S)
    op.drop_index("ix_media_preservations_queued", table_name="media_preservations", schema=S)
    op.drop_table("media_preservations", schema=S)
