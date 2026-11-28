"""``set_render``'s source-row lock never waits on a revision insert or a bind (archiver#379 CR 1).

A ``source_revisions`` insert takes ``FOR KEY SHARE`` on its source through the
foreign key, and ``bind_info_source`` takes the same lock after locking its item.
``FOR UPDATE`` conflicts with both: a render save would stall the source's ingest,
and against a bind it inverts bind's item -> source order. ``FOR NO KEY UPDATE``
conflicts only with itself and stronger, which still serializes two render saves
(the capture issuers' precedent, ``test_capture_locking.py``).
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from asyncpg.exceptions import LockNotAvailableError
from sqlalchemy import delete, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoSource, SourceRevision
from src.core.services.render_mode import set_render


@pytest.fixture
async def committed_source(test_engine):
    factory = async_sessionmaker(bind=test_engine, expire_on_commit=False)
    async with factory() as s:
        source = InfoSource(url="https://example.com/render-lock-probe", source_specs=[])
        s.add(source)
        await s.commit()
    yield factory, source
    async with factory() as s:
        await s.execute(
            delete(InfoSource).where(InfoSource.info_source_id == source.info_source_id)
        )
        await s.commit()


@pytest.mark.asyncio
async def test_a_render_save_does_not_wait_on_an_uncommitted_revision_insert(committed_source):
    factory, source = committed_source
    async with factory() as inserting, factory() as saving:
        inserting.add(
            SourceRevision(
                info_source_id=source.info_source_id,
                content_fingerprint="sha256:" + "e" * 64,
                captured_at=datetime.now(UTC),
            )
        )
        await inserting.flush()  # holds FOR KEY SHARE on the source row
        await saving.execute(text("SET LOCAL lock_timeout = '2s'"))

        result = await set_render(
            saving, source.info_source_id, "browser", acknowledge_discontinuity=True
        )

        assert result.source.render == "browser"
        await saving.rollback()
        await inserting.rollback()


@pytest.mark.asyncio
async def test_two_render_saves_for_one_source_still_serialize(committed_source):
    """The weaker lock still conflicts with itself: the second save waits on the row."""
    factory, source = committed_source
    async with factory() as first, factory() as second:
        await set_render(first, source.info_source_id, "browser", acknowledge_discontinuity=True)
        await second.execute(text("SET LOCAL lock_timeout = '500ms'"))

        with pytest.raises(DBAPIError) as caught:
            await set_render(
                second, source.info_source_id, "browser", acknowledge_discontinuity=True
            )
        assert isinstance(caught.value.orig.__cause__, LockNotAvailableError)
        await second.rollback()
        await first.rollback()
