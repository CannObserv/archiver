"""MediaPreservation, MediaCommand and MediaOutput column contracts (archiver#662 slice B)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoSource,
    MediaCommand,
    MediaOutput,
    MediaPreservation,
)

T0 = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)


async def _preservation(session, **overrides) -> MediaPreservation:
    source = InfoSource(url="https://example.com/hearing.mp4", source_specs=[])
    item = InfoItem(name="hearing")
    session.add_all([source, item])
    await session.flush()
    values = dict(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=["full", "analysis-audio/1"],
        kind="video",
        state="queued",
        created_at=T0,
    )
    values.update(overrides)
    preservation = MediaPreservation(**values)
    session.add(preservation)
    await session.flush()
    return preservation


@pytest.mark.parametrize("state", ["queued", "requested", "stored", "failed", "abandoned"])
async def test_known_preservation_states_are_accepted(session, state):
    await _preservation(session, state=state)


async def test_an_unknown_preservation_state_is_refused(session):
    with pytest.raises(IntegrityError):
        await _preservation(session, state="issued")


async def test_kind_is_video_audio_or_absent(session):
    await _preservation(session, kind=None, outputs=["analysis-audio/1"])
    with pytest.raises(IntegrityError):
        await _preservation(session, kind="film")


async def test_a_new_preservation_gets_an_id_and_defaults(session):
    preservation = await _preservation(session)
    assert isinstance(preservation.preservation_id, ULID)
    assert preservation.refresh is False
    assert preservation.destination is None
    assert preservation.closed_at is None


async def test_a_command_belongs_to_its_preservation(session):
    preservation = await _preservation(session, state="requested")
    command = MediaCommand(
        command_id=str(ULID()),
        preservation_id=preservation.preservation_id,
        issued_at=T0,
        state="requested",
    )
    session.add(command)
    await session.flush()
    assert command.attempt == 1

    await session.execute(
        delete(MediaPreservation).where(
            MediaPreservation.preservation_id == preservation.preservation_id
        )
    )
    session.expunge_all()
    assert (await session.execute(select(MediaCommand))).scalars().all() == []


@pytest.mark.parametrize("state", ["queued", "skipped"])
async def test_a_command_is_never_queued(session, state):
    preservation = await _preservation(session, state="requested")
    session.add(
        MediaCommand(
            command_id=str(ULID()),
            preservation_id=preservation.preservation_id,
            issued_at=T0,
            state=state,
        )
    )
    with pytest.raises(IntegrityError):
        await session.flush()


@pytest.mark.parametrize("status", ["stored", "failed", "not_applicable"])
async def test_known_output_statuses_are_accepted(session, status):
    preservation = await _preservation(session, state="stored")
    session.add(
        MediaOutput(preservation_id=preservation.preservation_id, output="full", status=status)
    )
    await session.flush()


async def test_one_row_per_output(session):
    preservation = await _preservation(session, state="stored")
    session.add(
        MediaOutput(preservation_id=preservation.preservation_id, output="full", status="stored")
    )
    await session.flush()
    session.add(
        MediaOutput(preservation_id=preservation.preservation_id, output="full", status="failed")
    )
    with pytest.raises(IntegrityError):
        await session.flush()
