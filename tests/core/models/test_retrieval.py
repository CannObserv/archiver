"""Retrieval column contracts (archiver#714 slice B)."""

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from ulid import ULID

from src.core.models import InfoItem, InfoSource, Retrieval, SourceRevision, WatchCheckCommand

pytestmark = pytest.mark.asyncio


async def _retrieval(session, **values) -> Retrieval:
    item = InfoItem(name="retrieval probe")
    source = InfoSource(url=f"https://example.com/{ULID()}", source_specs=[])
    session.add_all([item, source])
    await session.flush()
    row = Retrieval(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        **{"state": "queued", **values},
    )
    session.add(row)
    await session.flush()
    return row


async def test_a_queued_row_defaults_its_clock_and_counters(session):
    row = await _retrieval(session)
    await session.refresh(row)

    assert row.created_at is not None
    assert row.requeues == 0
    assert (row.command_id, row.issued_at, row.retrieved_at, row.closed_at) == (None,) * 4


async def test_an_unknown_state_is_refused(session):
    with pytest.raises(IntegrityError):
        await _retrieval(session, state="paused")


@pytest.mark.parametrize("state", ["queued", "requested"])
async def test_an_item_has_one_open_retrieval(session, state):
    row = await _retrieval(session)
    session.add(
        Retrieval(info_item_id=row.info_item_id, info_source_id=row.info_source_id, state=state)
    )
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_closed_rows_do_not_count_as_open(session):
    row = await _retrieval(session, state="kept")
    session.add(
        Retrieval(info_item_id=row.info_item_id, info_source_id=row.info_source_id, state="queued")
    )
    await session.flush()


async def test_deleting_the_item_deletes_its_retrievals(session):
    row = await _retrieval(session)
    await session.commit()

    await session.execute(delete(InfoItem).where(InfoItem.info_item_id == row.info_item_id))
    await session.commit()

    assert (await session.execute(select(Retrieval.retrieval_id))).all() == []


async def test_a_deleted_command_or_revision_leaves_the_row(session):
    row = await _retrieval(session)
    command = WatchCheckCommand(
        command_id=str(ULID()), info_item_id=row.info_item_id, requested_at=row.created_at
    )
    revision = SourceRevision(
        info_source_id=row.info_source_id,
        content_fingerprint="sha256:" + "a" * 64,
        captured_at=row.created_at,
    )
    session.add_all([command, revision])
    await session.flush()
    row.command_id, row.source_revision_id = command.command_id, revision.source_revision_id
    await session.flush()

    await session.delete(command)
    await session.delete(revision)
    await session.flush()
    await session.refresh(row)

    assert (row.command_id, row.source_revision_id) == (None, None)
