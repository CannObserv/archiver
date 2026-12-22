"""ix_processing_requests_info_source

Revision ID: 924ad7aa8c33
Revises: e30ea13b876d
Create Date: 2026-12-22 21:30:00.000000

archiver#690: ``processing_requests.info_source_id`` had no index. InfoItem
detail's Media section filters on it twice per render (``source_views``' page and
its count), and the ``info_sources`` foreign key's ``ON DELETE CASCADE`` looks up
by it. The column alone: a source holds a handful of requests, so sorting them
needs no index.

**Expand-only** (archiver#330 D3): an index the previous release never names. A
plain ``CREATE INDEX``: the table is small (46 rows in production, 2026-12-22),
so the write lock is brief, and ``alembic/env.py`` bounds the wait for it.
"""

from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = "924ad7aa8c33"
down_revision: str | Sequence[str] | None = "e30ea13b876d"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

S = "information"


def upgrade() -> None:
    """Index ``info_source_id``."""
    op.create_index(
        "ix_processing_requests_info_source", "processing_requests", ["info_source_id"], schema=S
    )


def downgrade() -> None:
    """Drop the index."""
    op.drop_index("ix_processing_requests_info_source", table_name="processing_requests", schema=S)
