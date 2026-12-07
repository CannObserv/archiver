"""info_sources.wait: the browser wait condition, and a fetch_discontinuities field for it

Revision ID: 382842b2f8d9
Revises: 7d2e4c19a567
Create Date: 2026-12-06 21:30:00.000000

archiver#615 (cannobserv#820, co-core 0.54.2). What a ``render='browser'``
fetch waits for after ``load`` before Replicator stores the DOM, announced on
``info.registry`` beside ``render``.

- ``info_sources.wait``: nullable JSONB, no default, no back-fill. ``NULL`` =
  no condition, today's behaviour for every row.
- ``ck_info_sources_wait_browser``: ``wait IS NULL OR render = 'browser'``.
  co-core's Emit refuses a ``wait`` beside any other mode, so a row breaking
  this would make every announcement of the source raise, and the periodic
  full-set snapshot with it. Every row is ``NULL`` on creation, so it holds.
- ``ck_fetch_discontinuities_field`` gains ``wait``: a wait change is recorded
  like a render flip (archiver#567).

**Expand-only** (archiver#330 D3): the previous release's ORM never names the
column, and widening a CHECK refuses nothing it wrote.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "382842b2f8d9"
down_revision: str | Sequence[str] | None = "7d2e4c19a567"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FIELD_CK = "ck_fetch_discontinuities_field"


def upgrade() -> None:
    """Add the column and its check; widen the discontinuity field check."""
    op.add_column(
        "info_sources",
        sa.Column("wait", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        schema="information",
    )
    op.create_check_constraint(
        "ck_info_sources_wait_browser",
        "info_sources",
        "wait IS NULL OR render = 'browser'",
        schema="information",
    )
    op.drop_constraint(_FIELD_CK, "fetch_discontinuities", schema="information", type_="check")
    op.create_check_constraint(
        _FIELD_CK,
        "fetch_discontinuities",
        "field IN ('render', 'user_agent', 'wait')",
        schema="information",
    )


def downgrade() -> None:
    """Drop the wait rows' field first, then the column. Destroys every stored wait."""
    op.execute("DELETE FROM information.fetch_discontinuities WHERE field = 'wait'")
    op.drop_constraint(_FIELD_CK, "fetch_discontinuities", schema="information", type_="check")
    op.create_check_constraint(
        _FIELD_CK,
        "fetch_discontinuities",
        "field IN ('render', 'user_agent')",
        schema="information",
    )
    op.drop_constraint(
        "ck_info_sources_wait_browser", "info_sources", schema="information", type_="check"
    )
    op.drop_column("info_sources", "wait", schema="information")
