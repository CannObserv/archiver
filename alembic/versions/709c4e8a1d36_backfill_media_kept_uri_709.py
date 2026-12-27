"""backfill media_outputs.kept_uri for the outputs stored before option D

Revision ID: 709c4e8a1d36
Revises: 714b0c5e2a17
Create Date: 2026-12-27 06:00:00.000000

archiver#709 - six kept outputs were stored on 2026-12-20, before every command
asked for the original to be kept (archiver#700), so no fact named a permanent
copy. Replicator has since copied each one, publication to permanent, server-side
(replicator#406), and reported them in a manifest (sha256
``91dc1e8078dddc4dcd70f616f1653e98a9276d89720b78cd00f72014e83aa297``).

**Each URI is the manifest's own text**, never built from the fingerprint
(archiver#698): a derived URI could name bytes that aren't there.

Fills a null on a kept output only. A recorded ``kept_uri`` is never overwritten,
and an ``analysis-audio/1`` row stays null: it is in the permanent store already.
The count is logged and not enforced, since every database but production holds
none of these rows.

Idempotent: a re-run matches no row. Downgrade is a no-op - the copies exist
either way, and ``e30ea13b876d``'s downgrade drops the column.
"""

import logging
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "709c4e8a1d36"
down_revision: str | Sequence[str] | None = "714b0c5e2a17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

logger = logging.getLogger("alembic.runtime.migration")

# (content_fingerprint, kept_uri), copied from the manifest.
KEPT_URIS: tuple[tuple[str, str], ...] = (
    (
        "bf4ea602e077572f91be5b9b27be30d67a9044ce54bc51e68b611ae31c8c0cbd",
        "gs://co-gcs-replicator/blobs/bf4ea602e077572f91be5b9b27be30d67a9044ce54bc51e68b611ae31c8c0cbd.bin",  # noqa: E501
    ),
    (
        "6c4f3c8e52a43d31353179b7b45e61df2ba4f812c52a8fcc48c909c5a4aa614c",
        "gs://co-gcs-replicator/blobs/6c4f3c8e52a43d31353179b7b45e61df2ba4f812c52a8fcc48c909c5a4aa614c.bin",  # noqa: E501
    ),
    (
        "584ce9048fca812ecbf5396fe757add836d239e75ab04adc482e52b87f45a036",
        "gs://co-gcs-replicator/blobs/584ce9048fca812ecbf5396fe757add836d239e75ab04adc482e52b87f45a036.bin",  # noqa: E501
    ),
    (
        "eb7a51636d32c44f9ed1182a4d208ded48e852590a1825000074ab8a6ae458cf",
        "gs://co-gcs-replicator/blobs/eb7a51636d32c44f9ed1182a4d208ded48e852590a1825000074ab8a6ae458cf.bin",  # noqa: E501
    ),
    (
        "2dc8f7ba8b5855ec7071408b3d854a29284f09255c1ea1033a1e4028dbe0eb6e",
        "gs://co-gcs-replicator/blobs/2dc8f7ba8b5855ec7071408b3d854a29284f09255c1ea1033a1e4028dbe0eb6e.bin",  # noqa: E501
    ),
    (
        "e5ea33326d312b3d19e6676acf57e9663ab0102d07b02479011c89fd674450dd",
        "gs://co-gcs-replicator/blobs/e5ea33326d312b3d19e6676acf57e9663ab0102d07b02479011c89fd674450dd.bin",  # noqa: E501
    ),
)


def upgrade() -> None:
    """Record each copy on the kept output with its fingerprint."""
    fill = sa.text(
        "UPDATE information.media_outputs"
        "   SET kept_uri = :kept_uri"
        " WHERE content_fingerprint = :content_fingerprint"
        "   AND output IN ('full', 'audio_track', 'audio_rendition')"
        "   AND kept_uri IS NULL"
    )
    bind = op.get_bind()
    filled = sum(
        bind.execute(
            fill, {"content_fingerprint": content_fingerprint, "kept_uri": kept_uri}
        ).rowcount
        for content_fingerprint, kept_uri in KEPT_URIS
    )
    logger.info("archiver#709: recorded kept_uri on %s media output(s)", filled)


def downgrade() -> None:
    """No-op: the copies exist, so the URIs stay true."""
