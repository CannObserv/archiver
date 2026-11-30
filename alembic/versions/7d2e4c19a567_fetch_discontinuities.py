"""fetch_discontinuities: an acknowledged change to how a source is fetched

Revision ID: 7d2e4c19a567
Revises: 0c6b3f1e9a27
Create Date: 2026-11-30 22:00:00.000000

archiver#567 D1 (``docs/plans/2026-11-30-567-discontinuity-marker-design.md``).
One row per source a save moves, written in the save's transaction by
``record_fetch_discontinuities``: #379's render flip now, #376's resolved
user-agent when it is built.

- ``field``: ``render`` or ``user_agent``. A ``render`` row holds both modes; a
  ``user_agent`` value may be ``NULL``, Watcher's pin. ``ck_..._moved`` refuses
  a row whose before equals its after.
- ``changed_at`` defaults to ``now()``, the transaction's start (D2).
- Actors are ids (``app_users`` / ``api_keys``, ``SET NULL``), so the read role
  reads the table whole through the default privileges (archiver#348).
- Cascades with its source, the ``capture_commands`` precedent.

Empty on creation: no flip was ever made (D8). **Expand-only** (archiver#330
D3): a new table the previous release's ORM never names.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "7d2e4c19a567"
down_revision: str | Sequence[str] | None = "0c6b3f1e9a27"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Create the table, its checks and its one index."""
    op.create_table(
        "fetch_discontinuities",
        sa.Column("fetch_discontinuity_id", sa.String(length=26), nullable=False),
        sa.Column("info_source_id", sa.String(length=26), nullable=False),
        sa.Column("field", sa.Text(), nullable=False),
        sa.Column("before_value", sa.Text(), nullable=True),
        sa.Column("after_value", sa.Text(), nullable=True),
        sa.Column("domain_name", sa.Text(), nullable=True),
        sa.Column(
            "changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("surface", sa.Text(), nullable=False),
        sa.Column("changed_by", sa.String(length=26), nullable=True),
        sa.Column("changed_by_key", sa.String(length=26), nullable=True),
        sa.CheckConstraint(
            "field IN ('render', 'user_agent')", name="ck_fetch_discontinuities_field"
        ),
        sa.CheckConstraint(
            "surface IN ('api', 'dashboard', 'backfill')",
            name="ck_fetch_discontinuities_surface",
        ),
        sa.CheckConstraint(
            "field <> 'render' OR ("
            "before_value IS NOT NULL AND after_value IS NOT NULL"
            " AND before_value IN ('http', 'browser') AND after_value IN ('http', 'browser'))",
            name="ck_fetch_discontinuities_render_values",
        ),
        sa.CheckConstraint(
            "before_value IS DISTINCT FROM after_value", name="ck_fetch_discontinuities_moved"
        ),
        sa.ForeignKeyConstraint(
            ["info_source_id"], ["information.info_sources.info_source_id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(["changed_by"], ["information.app_users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(
            ["changed_by_key"], ["information.api_keys.id"], ondelete="SET NULL"
        ),
        sa.PrimaryKeyConstraint("fetch_discontinuity_id"),
        schema="information",
    )
    op.create_index(
        "ix_fetch_discontinuities_source_changed",
        "fetch_discontinuities",
        ["info_source_id", "changed_at"],
        unique=False,
        schema="information",
    )


def downgrade() -> None:
    """Drop the table: the record of every fetch change is lost."""
    op.drop_index(
        "ix_fetch_discontinuities_source_changed",
        table_name="fetch_discontinuities",
        schema="information",
    )
    op.drop_table("fetch_discontinuities", schema="information")
