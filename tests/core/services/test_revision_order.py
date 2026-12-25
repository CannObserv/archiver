"""Which of a source's revisions is the current one (archiver#725).

``captured_at`` stays the first capture's when old content comes back, so it can't
say. The blob's expiry can: every full fetch moves it forward.

``A`` and ``B`` are two versions of one file, ``A`` captured first.
"""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from ulid import ULID

from src.core.models import InfoSource, SourceRevision
from src.core.services.revision_order import newest_first

T0 = datetime(2026, 8, 17, 12, 0, tzinfo=UTC)
DAY = timedelta(days=1)


async def _source(session) -> InfoSource:
    source = InfoSource(url=f"https://example.com/{ULID()}", source_specs=[])
    session.add(source)
    await session.flush()
    return source


async def _add(session, source, name: str, *, captured: datetime, expires: datetime | None):
    session.add(
        SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint=name,
            captured_at=captured,
            content_cache_expires_at=expires,
        )
    )
    await session.flush()


async def _order(session, source) -> list[str]:
    rows = await session.scalars(
        select(SourceRevision.content_fingerprint)
        .where(SourceRevision.info_source_id == source.info_source_id)
        .order_by(*newest_first())
    )
    return list(rows)


async def test_a_file_that_changed_back_is_the_newest(session):
    source = await _source(session)
    await _add(session, source, "A", captured=T0, expires=T0 + 9 * DAY)
    await _add(session, source, "B", captured=T0 + DAY, expires=T0 + 8 * DAY)

    assert await _order(session, source) == ["A", "B"]


async def test_with_no_expiry_anywhere_the_last_captured_is_the_newest(session):
    source = await _source(session)
    await _add(session, source, "A", captured=T0, expires=None)
    await _add(session, source, "B", captured=T0 + DAY, expires=None)

    assert await _order(session, source) == ["B", "A"]


async def test_the_last_captured_stays_the_newest_with_its_cache_cleared(session):
    """Clear Cache blanks the expiry; it must not hand the source to an older version."""
    source = await _source(session)
    await _add(session, source, "A", captured=T0, expires=T0 + 7 * DAY)
    await _add(session, source, "B", captured=T0 + DAY, expires=None)

    assert await _order(session, source) == ["B", "A"]


async def test_an_older_revision_with_no_expiry_comes_last(session):
    """One written before blobs had an expiry never outranks a fetched one."""
    source = await _source(session)
    await _add(session, source, "old", captured=T0 - DAY, expires=None)
    await _add(session, source, "A", captured=T0, expires=T0 + 9 * DAY)
    await _add(session, source, "B", captured=T0 + DAY, expires=T0 + 8 * DAY)

    assert await _order(session, source) == ["A", "B", "old"]


async def test_another_sources_captures_do_not_count(session):
    "XX, whatever else the query reads."
    source, other = await _source(session), await _source(session)
    await _add(session, source, "A", captured=T0, expires=T0 + 7 * DAY)
    await _add(session, source, "B", captured=T0 + DAY, expires=None)
    await _add(session, other, "C", captured=T0 + 5 * DAY, expires=T0 + 12 * DAY)

    rows = await session.scalars(
        select(SourceRevision.content_fingerprint)
        .where(SourceRevision.info_source_id.in_([source.info_source_id, other.info_source_id]))
        .order_by(SourceRevision.info_source_id, *newest_first())
    )
    assert [r for r in rows if r != "C"] == ["B", "A"]
