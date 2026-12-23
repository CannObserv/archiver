"""retrievals

Revision ID: 714b0c5e2a17
Revises: 924ad7aa8c33
Create Date: 2026-12-23 20:00:00.000000

archiver#714 slice B: one row per ask for the bytes behind an item's active
source. Cascades with the item and the source; the command and the revision it
names are ``SET NULL``.

Empty on creation, and nothing backfills it: a row is queued by a new binding, or
by ``[]`` specs becoming real ones. Rows queue while
``ARCHIVER_RETRIEVAL_ISSUANCE`` is unset, and nothing is sent. **Expand-only**
(archiver#330 D3): a new table the previous release's ORM never names.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "714b0c5e2a17"
down_revision: str | Sequence[str] | None = "924ad7aa8c33"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "information"
T = "retrievals"


def upgrade() -> None:
    """Create the table and its indexes."""
    op.create_table(
        T,
        sa.Column("retrieval_id", sa.String(length=26), nullable=False),
        sa.Column("info_item_id", sa.String(length=26), nullable=False),
        sa.Column("info_source_id", sa.String(length=26), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("state", sa.String(length=20), nullable=False),
        sa.Column("reason", sa.Text(), nullable=True),
        sa.Column("detail", sa.Text(), nullable=True),
        sa.Column("http_status", sa.Integer(), nullable=True),
        sa.Column("command_id", sa.Text(), nullable=True),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("requeues", sa.SmallInteger(), server_default=sa.text("0"), nullable=False),
        sa.Column("next_attempt_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("source_revision_id", sa.String(length=26), nullable=True),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("closed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "state IN ('queued', 'requested', 'retrieved', 'kept', 'failed', 'abandoned', "
            "'superseded')",
            name="ck_retrievals_state",
        ),
        sa.ForeignKeyConstraint(
            ["info_item_id"], [f"{S}.info_items.info_item_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["info_source_id"], [f"{S}.info_sources.info_source_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["command_id"], [f"{S}.watch_check_commands.command_id"], ondelete="SET NULL"
        ),
        sa.ForeignKeyConstraint(
            ["source_revision_id"],
            [f"{S}.source_revisions.source_revision_id"],
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("retrieval_id"),
        schema=S,
    )
    op.create_index(
        "uq_retrievals_open",
        T,
        ["info_item_id"],
        unique=True,
        schema=S,
        postgresql_where=sa.text("state IN ('queued', 'requested')"),
    )
    op.create_index(
        "ix_retrievals_unsettled",
        T,
        ["state", "created_at"],
        unique=False,
        schema=S,
        postgresql_where=sa.text("state IN ('queued', 'requested', 'retrieved')"),
    )
    op.create_index("ix_retrievals_item", T, ["info_item_id", "created_at"], unique=False, schema=S)
    op.create_index("ix_retrievals_source", T, ["info_source_id"], unique=False, schema=S)
    op.create_index("ix_retrievals_command", T, ["command_id"], unique=False, schema=S)
    op.create_index("ix_retrievals_revision", T, ["source_revision_id"], unique=False, schema=S)


def downgrade() -> None:
    """Drop the table: the retrieval history is lost (the kept bytes stay kept)."""
    op.drop_table(T, schema=S)
