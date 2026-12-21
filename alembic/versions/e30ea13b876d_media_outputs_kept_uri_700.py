"""media_outputs.kept_uri

Revision ID: e30ea13b876d
Revises: 6879724eef70
Create Date: 2026-12-21 12:00:00.000000

archiver#700 (option D, #693 decision 7): each kept output's copy in Replicator's
permanent store, as the fact reported it (co-core 0.54.12's
``MediaOutputResult.kept_uri``). Null when nothing was kept: a row stored before
option D, a Replicator without it, ``not_applicable``, or ``analysis-audio/1``.

**Expand-only** (archiver#330 D3): one nullable column the previous release's ORM
never names. Existing rows stay null; nothing is backfilled here.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e30ea13b876d"
down_revision: str | Sequence[str] | None = "6879724eef70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "information"


def upgrade() -> None:
    """Add the nullable ``kept_uri``."""
    op.add_column("media_outputs", sa.Column("kept_uri", sa.Text(), nullable=True), schema=S)


def downgrade() -> None:
    """Drop it: the URIs are lost, never the kept bytes."""
    op.drop_column("media_outputs", "kept_uri", schema=S)
