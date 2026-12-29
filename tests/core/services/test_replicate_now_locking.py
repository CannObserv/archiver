"""Two asks for one copy at once issue one command (archiver#748).

Real rows, two sessions from one factory. A client that timed out and retried may
have both requests running, and each finds no command before the other commits.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.services.fetch_discontinuity import Actor
from src.core.services.replication_issuance import (
    ANSWERED_BY_STORED_OR_OPEN,
    AssignmentNotActiveError,
    issue_for_assignment,
    lock_assignment,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("clean")]

_TRUNCATE = text(
    "TRUNCATE TABLE information.info_items, information.info_sources, information.rep_specs, "
    "information.changes_outbox CASCADE"
)


@pytest.fixture
async def clean(test_engine):
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)
    yield
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)


@pytest.fixture
async def assignment(session_factory) -> InfoItemRepSpec:
    async with session_factory() as s:
        source = InfoSource(url="https://a.example/roster", source_specs=[])
        item = InfoItem(name="lock probe", rep_fields={})
        spec = RepSpec(
            provider="gcs",
            name="lock probe",
            schema_version=1,
            document={
                "provider": "gcs",
                "credentials_alias": "gcs-publication",
                "path_template": "a/{source_revision.id}.html",
            },
        )
        s.add_all([source, item, spec])
        await s.flush()
        row = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
        s.add_all(
            [
                row,
                InfoItemSource(
                    info_item_id=item.info_item_id, info_source_id=source.info_source_id
                ),
                SourceRevision(
                    info_source_id=source.info_source_id,
                    content_fingerprint="sha256:" + "a" * 64,
                    captured_at=datetime.now(UTC),
                    content_cache_uri="gs://temp/a.bin",
                ),
            ]
        )
        await s.commit()
        return row


async def _ask(session, assignment: InfoItemRepSpec):
    locked = await lock_assignment(session, assignment.info_item_id, assignment.id)
    return await issue_for_assignment(
        session, locked, actor=Actor.dashboard(None), answered_by=ANSWERED_BY_STORED_OR_OPEN
    )


async def _blocked(task: asyncio.Task) -> bool:
    done, _ = await asyncio.wait({task}, timeout=0.3)
    return not done


async def test_a_second_ask_waits_and_is_answered_by_the_first(session_factory, assignment):
    async with session_factory() as one, session_factory() as two:
        first = await _ask(one, assignment)
        second = asyncio.create_task(_ask(two, assignment))
        assert await _blocked(second)

        await one.commit()
        answer = await asyncio.wait_for(second, timeout=5)
        await two.commit()

    assert first.new and not answer.new
    assert answer.command.command_id == first.command.command_id
    async with session_factory() as s:
        assert await s.scalar(select(func.count()).select_from(ReplicationCommand)) == 1


async def test_an_ask_sees_a_deactivation_it_waited_for(session_factory, assignment):
    async with session_factory() as one, session_factory() as two:
        row = await one.get(InfoItemRepSpec, assignment.id)
        row.deactivated_at = datetime.now(UTC)
        await one.flush()
        ask = asyncio.create_task(_ask(two, assignment))
        assert await _blocked(ask)

        await one.commit()
        with pytest.raises(AssignmentNotActiveError):
            await asyncio.wait_for(ask, timeout=5)


async def test_a_new_versions_command_is_not_held_up_by_an_ask(session_factory, assignment):
    """The foreign key's ``FOR KEY SHARE`` passes the ask's lock, so ingest never waits."""
    async with session_factory() as one, session_factory() as two:
        await _ask(one, assignment)
        locked = select(InfoItemRepSpec.id).where(InfoItemRepSpec.id == assignment.id)
        found = await asyncio.wait_for(
            two.scalar(locked.with_for_update(read=True, key_share=True)), timeout=5
        )
        assert found == assignment.id


async def test_another_items_assignment_is_not_found(session, assignment):
    other = InfoItem(name="other")
    session.add(other)
    await session.flush()

    assert await lock_assignment(session, other.info_item_id, assignment.id) is None
