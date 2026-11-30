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
from sqlalchemy import delete, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import AppUser, InfoSource, SourceRevision
from src.core.services.fetch_discontinuity import Actor
from src.core.services.render_mode import set_render

ACTOR = Actor.dashboard(None)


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
            saving, source.info_source_id, "browser", acknowledge_discontinuity=True, actor=ACTOR
        )

        assert result.source.render == "browser"
        await saving.rollback()
        await inserting.rollback()


@pytest.mark.asyncio
async def test_two_render_saves_for_one_source_still_serialize(committed_source):
    """The weaker lock still conflicts with itself: the second save waits on the row."""
    factory, source = committed_source
    async with factory() as first, factory() as second:
        await set_render(
            first, source.info_source_id, "browser", acknowledge_discontinuity=True, actor=ACTOR
        )
        await second.execute(text("SET LOCAL lock_timeout = '500ms'"))

        with pytest.raises(DBAPIError) as caught:
            await set_render(
                second,
                source.info_source_id,
                "browser",
                acknowledge_discontinuity=True,
                actor=ACTOR,
            )
        assert isinstance(caught.value.orig.__cause__, LockNotAvailableError)
        await second.rollback()
        await first.rollback()


@pytest.mark.asyncio
async def test_recording_the_change_does_not_wait_on_the_operators_row(committed_source):
    """The record's FK takes FOR KEY SHARE on ``app_users`` (archiver#567 D6).

    The dashboard's login upsert is a no-key UPDATE of that row (an email
    change), which KEY SHARE doesn't conflict with: an operator's concurrent
    request never stalls their render save.
    """
    factory, source = committed_source
    async with factory() as s:
        user = AppUser(external_id="ext-567-lock", email="lock@example.com")
        s.add(user)
        await s.commit()
    try:
        async with factory() as updating, factory() as saving:
            await updating.execute(
                update(AppUser).where(AppUser.id == user.id).values(email="moved@example.com")
            )  # holds FOR NO KEY UPDATE on the user row
            await saving.execute(text("SET LOCAL lock_timeout = '2s'"))

            result = await set_render(
                saving,
                source.info_source_id,
                "browser",
                acknowledge_discontinuity=True,
                actor=Actor.dashboard(user.id),
            )

            assert result.discontinuity is not None
            await saving.rollback()
            await updating.rollback()
    finally:
        async with factory() as s:
            await s.execute(delete(AppUser).where(AppUser.id == user.id))
            await s.commit()
