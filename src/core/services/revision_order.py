"""Which of a source's revisions is the current one (archiver#725).

A revision is one version of the content, and it keeps the ``captured_at`` of its
first capture. When a file changes and changes back, the version in between was
captured last but the older one is what the source serves. The blob's expiry tells
them apart: every full fetch moves it forward (``source_revision._refresh_cache_reference``).

For "what does this source hold now". A history list means when each version first
appeared, and orders by ``captured_at``.
"""

from sqlalchemy import ColumnElement, and_, case, func

from src.core.models import SourceRevision


def newest_first() -> tuple[ColumnElement, ...]:
    """``ORDER BY`` terms that put a source's current revision first.

    Fetched last, by expiry. A revision with no expiry sorts last, unless it is the
    source's last captured: one posted over HTTP with no blob is still the newest.
    ``captured_at`` decides the rest. Clear Cache keeps the expiry, so it never
    changes the answer; a ``PATCH`` that nulls it can.

    Not a total order: end the ``order_by`` in ``source_revision_id``, in sight of
    the guard that checks each one (``tests/core/test_order_by_guard.py``).

    The last capture is judged among the rows the query's ``WHERE`` keeps.
    """
    last_captured = func.max(SourceRevision.captured_at).over(
        partition_by=SourceRevision.info_source_id
    )
    current_without_expiry = and_(
        SourceRevision.content_cache_expires_at.is_(None),
        SourceRevision.captured_at == last_captured,
    )
    return (
        case((current_without_expiry, 0), else_=1),
        SourceRevision.content_cache_expires_at.desc().nulls_last(),
        SourceRevision.captured_at.desc(),
    )
