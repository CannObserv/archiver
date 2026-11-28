"""info_sources.render: the source's fetch render mode

Revision ID: 165ea64cebdc
Revises: e4897ee850d9
Create Date: 2026-11-28 21:00:00.000000

archiver#379: how Watcher's ``content.fetch`` for this source is carried out,
``http`` (a plain request, today's fetch) or ``browser`` (Replicator's confined
renderer, replicator#63). Carried on ``info.registry`` as
``RegistryAnnouncementEmit.render``, with ``http`` announced as ``null`` so every
existing source's frame is byte for byte what Watcher sees today.

- ``render varchar(16) NOT NULL DEFAULT 'http'``: every existing row reads
  ``http``. On Postgres 16 a constant default is a catalog change, not a table
  rewrite.
- ``ck_info_sources_render``: exactly co-core's ``RenderMode``
  (``tests/core/services/test_render_mode.py`` pins the parity).

**Expand-only** (archiver#330 D3): the column is server-defaulted, so the
previous release's ORM, which doesn't name it, still writes.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "165ea64cebdc"
down_revision: str | Sequence[str] | None = "e4897ee850d9"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Add the column, defaulted to ``http``, and its vocabulary CHECK."""
    op.add_column(
        "info_sources",
        sa.Column("render", sa.String(length=16), server_default="http", nullable=False),
        schema="information",
    )
    op.create_check_constraint(
        "ck_info_sources_render",
        "info_sources",
        "render IN ('http', 'browser')",
        schema="information",
    )


def downgrade() -> None:
    """Reverse. A source set to ``browser`` goes back to fetching over HTTP."""
    op.drop_constraint(
        "ck_info_sources_render", "info_sources", type_="check", schema="information"
    )
    op.drop_column("info_sources", "render", schema="information")
