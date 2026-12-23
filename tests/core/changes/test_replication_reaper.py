"""The replication reaper timer (archiver#170).

MUST-6's obligation. It runs on a clock rather than off an arrival because the
condition it detects is the *absence* of a message — a provider 5xx that
Replicator retries unboundedly publishes no fact at all while it does.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.adapters.bus.streams import CONTENT_CAPTURE, CONTENT_PERSIST
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.changes import replication_reaper
from src.core.models import (
    CaptureCommand,
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoSource,
    MediaCommand,
    MediaPreservation,
    PersistCommand,
    ProcessingCommand,
    ProcessingRequest,
    ReplicationCommand,
    RepSpec,
    Retrieval,
    SourceRevision,
)
from src.core.services import (
    capture,
    media_preservation,
    persist_issuance,
    processing_requests,
    retrievals,
)
from src.core.services.replication_issuance import STATE_REQUESTED
from src.core.services.replication_writeback import STATE_ABANDONED


@pytest.fixture
def session_factory(test_engine):
    return async_sessionmaker(bind=test_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_tables(test_engine):
    statements = (
        "TRUNCATE TABLE information.capture_commands CASCADE",
        "TRUNCATE TABLE information.replication_commands CASCADE",
        "TRUNCATE TABLE information.persist_commands CASCADE",
        "TRUNCATE TABLE information.changes_outbox CASCADE",
        "TRUNCATE TABLE information.info_item_rep_specs CASCADE",
        "TRUNCATE TABLE information.source_revisions CASCADE",
        "TRUNCATE TABLE information.info_items CASCADE",
        "TRUNCATE TABLE information.rep_specs CASCADE",
        "TRUNCATE TABLE information.info_sources CASCADE",
    )
    async with test_engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))
    yield
    async with test_engine.begin() as conn:
        for statement in statements:
            await conn.execute(text(statement))


async def _open_command(session_factory, *, age: timedelta) -> str:
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/reaper", source_specs=[])
        item = InfoItem(name="reaper-item", rep_fields={})
        spec = RepSpec(provider="gcs", name="reaper-spec", schema_version=1, document={})
        s.add_all([source, item, spec])
        await s.flush()
        assignment = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
        revision = SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "e" * 64,
            captured_at=datetime.now(UTC),
        )
        s.add_all([assignment, revision])
        await s.flush()
        command = ReplicationCommand(
            command_id="cmd-reaper-1",
            info_item_rep_spec_id=assignment.id,
            source_revision_id=revision.source_revision_id,
            info_source_id=revision.info_source_id,
            provider="gcs",
            credentials_alias="alias",
            destination="archive/x.html",
            media_type="text/html",
            state=STATE_REQUESTED,
            issued_at=datetime.now(UTC) - age,
        )
        s.add(command)
        await s.commit()
        return command.command_id


async def _state(session_factory, command_id: str) -> str:
    async with session_factory() as s:
        command = await s.get(ReplicationCommand, command_id)
        return command.state


# --- knobs ---


def test_interval_defaults_when_unset_or_malformed():
    assert replication_reaper.resolve_interval(None) == replication_reaper.DEFAULT_INTERVAL_SECONDS
    assert (
        replication_reaper.resolve_interval("banana") == replication_reaper.DEFAULT_INTERVAL_SECONDS
    )


def test_interval_is_clamped_to_its_floor():
    """A malformed knob degrades the sweep; it never disables the safety net."""
    assert replication_reaper.resolve_interval("1") == 60.0


def test_horizon_parses_seconds_and_clamps():
    assert replication_reaper.resolve_horizon("7200") == timedelta(hours=2)
    assert replication_reaper.resolve_horizon("5") == timedelta(seconds=300)
    assert replication_reaper.resolve_horizon(None) == timedelta(hours=6)


# --- sweeping ---


@pytest.mark.asyncio
async def test_sweep_commits_the_abandonment(session_factory):
    command_id = await _open_command(session_factory, age=timedelta(hours=9))

    reaped = await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    assert reaped == 1
    assert await _state(session_factory, command_id) == STATE_ABANDONED


@pytest.mark.asyncio
async def test_sweep_leaves_a_recent_command_open(session_factory):
    command_id = await _open_command(session_factory, age=timedelta(minutes=5))

    assert await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6)) == 0
    assert await _state(session_factory, command_id) == STATE_REQUESTED


@pytest.mark.asyncio
async def test_run_sweeps_once_at_startup_then_waits(session_factory):
    """A process that crashed mid-outage comes back to a backlog already past
    the horizon; waiting a full period to notice serves nobody."""
    command_id = await _open_command(session_factory, age=timedelta(hours=9))
    stop = asyncio.Event()

    task = asyncio.create_task(
        replication_reaper.run(
            session_factory=session_factory,
            stop_event=stop,
            interval=3600.0,
            horizon=timedelta(hours=6),
        )
    )
    for _ in range(100):
        await asyncio.sleep(0.01)
        if await _state(session_factory, command_id) == STATE_ABANDONED:
            break
    stop.set()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert await _state(session_factory, command_id) == STATE_ABANDONED


@pytest.mark.asyncio
async def test_a_failing_sweep_does_not_kill_the_loop(session_factory, monkeypatch):
    """The reaper is a safety net; one bad pass must not remove it."""
    calls = {"n": 0}

    async def _boom(*_args, **_kwargs):
        calls["n"] += 1
        raise RuntimeError("database is down")

    monkeypatch.setattr(replication_reaper, "sweep_once", _boom)
    stop = asyncio.Event()
    task = asyncio.create_task(
        replication_reaper.run(
            session_factory=session_factory,
            stop_event=stop,
            interval=0.01,
            horizon=timedelta(hours=6),
            error_backoff_base=0.01,
        )
    )
    await asyncio.sleep(0.05)
    stop.set()
    task.cancel()
    try:
        await task
    except asyncio.CancelledError:
        pass

    assert calls["n"] >= 1
    assert task.done()


# --- persist commands (archiver#276 PR C) ---


async def _open_persist(session_factory, *, age: timedelta) -> str:
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/persist-reaper", source_specs=[])
        s.add(source)
        await s.flush()
        revision = SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "f" * 64,
            captured_at=datetime.now(UTC),
            blob_fingerprint="f" * 64,
            content_cache_uri="gs://co-gcs-blobs/blobs/" + "f" * 64 + ".bin",
        )
        s.add(revision)
        await s.flush()
        command = PersistCommand(
            command_id="pcmd-reaper-1",
            source_revision_id=revision.source_revision_id,
            content_fingerprint=revision.blob_fingerprint,
            blob_uri=revision.content_cache_uri,
            media_type="text/html",
            state=STATE_REQUESTED,
            issued_at=datetime.now(UTC) - age,
        )
        s.add(command)
        await s.commit()
        return command.command_id


@pytest.mark.asyncio
async def test_the_sweep_reissues_a_silent_persist_and_commits(session_factory, monkeypatch):
    """The same timer serves persist: its condition is also an absence (P3)."""
    monkeypatch.setenv(persist_issuance.ISSUANCE_ENV, "1")
    command_id = await _open_persist(session_factory, age=timedelta(hours=9))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        states = {
            c.command_id: c.state for c in (await s.execute(select(PersistCommand))).scalars()
        }
        outbox = (
            await s.execute(
                select(func.count())
                .select_from(ChangesOutboxRow)
                .where(ChangesOutboxRow.topic == CONTENT_PERSIST)
            )
        ).scalar_one()
    assert states.pop(command_id) == STATE_ABANDONED
    assert list(states.values()) == [STATE_REQUESTED]
    assert outbox == 1


@pytest.mark.asyncio
async def test_a_failing_persist_sweep_does_not_cost_replication_its_reaping(
    session_factory, monkeypatch
):
    """MUST-6's safety net must survive a defect in the newer persist half (CR 10)."""
    command_id = await _open_command(session_factory, age=timedelta(hours=9))

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("persist sweep defect")

    monkeypatch.setattr(persist_issuance, "reap_open_persists", _boom)

    reaped = await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    assert reaped == 1
    assert await _state(session_factory, command_id) == STATE_ABANDONED


# --- capture commands (archiver#380 slice A) ---


async def _open_capture(session_factory, *, age: timedelta) -> str:
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/capture-reaper", source_specs=[])
        s.add(source)
        await s.flush()
        command = CaptureCommand(
            command_id="ccmd-reaper-1",
            info_source_id=source.info_source_id,
            url=source.url,
            viewport_width=1280,
            viewport_height=800,
            full_page=True,
            state=capture.STATE_REQUESTED,
            issued_at=datetime.now(UTC) - age,
        )
        s.add(command)
        await s.commit()
        return command.command_id


async def _capture_state(session_factory, command_id: str) -> tuple[str, str | None, int]:
    async with session_factory() as s:
        row = await s.get(CaptureCommand, command_id)
        outbox = (
            await s.execute(
                select(func.count())
                .select_from(ChangesOutboxRow)
                .where(ChangesOutboxRow.topic == CONTENT_CAPTURE)
            )
        ).scalar_one()
        return row.state, row.reason, outbox


@pytest.mark.asyncio
async def test_the_sweep_abandons_a_silent_capture_reissues_it_and_commits(
    session_factory, monkeypatch
):
    """Captures ride the same timer; slice C re-issues a silent one, capped (C2)."""
    monkeypatch.setenv(capture.ENABLED_ENV, "1")
    command_id = await _open_capture(session_factory, age=timedelta(hours=2))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    assert await _capture_state(session_factory, command_id) == (
        capture.STATE_ABANDONED,
        capture.REASON_NO_FACT,
        1,
    )
    async with session_factory() as s:
        [reissue] = (
            (await s.execute(select(CaptureCommand).where(CaptureCommand.reissue_of == command_id)))
            .scalars()
            .all()
        )
        assert (reissue.state, reissue.attempt) == (capture.STATE_REQUESTED, 2)


@pytest.mark.asyncio
async def test_the_sweep_abandons_without_reissue_while_capture_is_off(session_factory):
    command_id = await _open_capture(session_factory, age=timedelta(hours=2))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    assert await _capture_state(session_factory, command_id) == (
        capture.STATE_ABANDONED,
        capture.REASON_NO_FACT,
        0,
    )


@pytest.mark.asyncio
async def test_the_sweep_leaves_a_recent_capture_open(session_factory):
    command_id = await _open_capture(session_factory, age=timedelta(minutes=10))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    state, _, _ = await _capture_state(session_factory, command_id)
    assert state == capture.STATE_REQUESTED


@pytest.mark.asyncio
async def test_a_failing_capture_sweep_does_not_cost_replication_its_reaping(
    session_factory, monkeypatch
):
    """The newest half is contained like persist's (CR 10)."""
    command_id = await _open_command(session_factory, age=timedelta(hours=9))

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("capture sweep defect")

    monkeypatch.setattr(capture, "reap_open_captures", _boom)

    reaped = await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    assert reaped == 1
    assert await _state(session_factory, command_id) == STATE_ABANDONED


@pytest.mark.asyncio
async def test_the_capture_sweep_persists_a_stored_capture_owed_one(session_factory, monkeypatch):
    """Slice B's catch-up: e.g. a capture stored before slice B, or a lost persist."""
    monkeypatch.setenv(persist_issuance.ISSUANCE_ENV, "1")
    command_id = await _open_capture(session_factory, age=timedelta(minutes=5))
    async with session_factory() as s:
        row = await s.get(CaptureCommand, command_id)
        row.state = capture.STATE_STORED
        row.content_fingerprint = "e" * 64
        row.blob_uri = "gs://co-gcs-blobs/blobs/" + "e" * 64 + ".bin"
        row.media_type = "image/png"
        row.blob_expires_at = datetime.now(UTC) + timedelta(days=6)
        await s.commit()

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        persists = (await s.execute(select(PersistCommand))).scalars().all()
    assert [p.capture_command_id for p in persists] == [command_id]


@pytest.mark.asyncio
async def test_a_failing_catch_up_does_not_cost_the_capture_abandon(session_factory, monkeypatch):
    """CR 11: abandon and catch-up commit separately; a catch-up defect is contained."""
    command_id = await _open_capture(session_factory, age=timedelta(hours=2))

    async def _boom(*_args, **_kwargs):
        raise RuntimeError("catch-up defect")

    monkeypatch.setattr(persist_issuance, "persist_missing_captures", _boom)

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    state, reason, _ = await _capture_state(session_factory, command_id)
    assert (state, reason) == (capture.STATE_ABANDONED, capture.REASON_NO_FACT)


# --- media commands (archiver#662 slice B) ---


def test_media_horizon_parses_seconds_and_floors_above_replicators_worst_case():
    """Below 3 x the 4 h deadline plus the 4 h 10 m reclaim (16 h 10 m) the reaper would
    re-issue a command Replicator may still be working (#662 issuecomment-7863909611)."""
    assert replication_reaper.resolve_media_horizon(None) == timedelta(hours=24)
    assert replication_reaper.resolve_media_horizon("172800") == timedelta(hours=48)
    assert replication_reaper.resolve_media_horizon("3600") == timedelta(hours=16, minutes=10)
    assert replication_reaper.resolve_media_horizon("50000") == timedelta(hours=16, minutes=10)
    assert replication_reaper.resolve_media_horizon("60000") == timedelta(seconds=60000)


async def _open_media(session_factory, *, age: timedelta) -> str:
    async with session_factory() as s:
        source = InfoSource(url="https://tvw.org/watch/reaper", source_specs=[])
        item = InfoItem(name="media-reaper", rep_fields={})
        s.add_all([source, item])
        await s.flush()
        preservation = MediaPreservation(
            info_item_id=item.info_item_id,
            info_source_id=source.info_source_id,
            url=source.url,
            outputs=["analysis-audio/1"],
            state=media_preservation.STATE_REQUESTED,
        )
        s.add(preservation)
        await s.flush()
        command = MediaCommand(
            command_id="mcmd-reaper-1",
            preservation_id=preservation.preservation_id,
            state=media_preservation.STATE_REQUESTED,
            issued_at=datetime.now(UTC) - age,
        )
        s.add(command)
        await s.commit()
        return command.command_id


@pytest.mark.asyncio
async def test_the_sweep_abandons_a_silent_media_command_reissues_it_and_commits(
    session_factory, monkeypatch
):
    monkeypatch.setenv(media_preservation.ISSUANCE_ENV, "1")
    command_id = await _open_media(session_factory, age=timedelta(hours=25))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        first = await s.get(MediaCommand, command_id)
        [reissue] = (
            (await s.execute(select(MediaCommand).where(MediaCommand.reissue_of == command_id)))
            .scalars()
            .all()
        )
    assert first.state == media_preservation.STATE_ABANDONED
    assert (reissue.state, reissue.attempt) == (media_preservation.STATE_REQUESTED, 2)


@pytest.mark.asyncio
async def test_the_sweep_leaves_a_media_command_inside_its_own_horizon(session_factory):
    """Replication's 6 h horizon doesn't reach media: 12 h is still inside 24 h."""
    command_id = await _open_media(session_factory, age=timedelta(hours=12))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        assert (await s.get(MediaCommand, command_id)).state == media_preservation.STATE_REQUESTED


# --- processing commands (archiver#662 slice C) ---


async def _open_processing(session_factory, *, age: timedelta) -> str:
    async with session_factory() as s:
        source = InfoSource(url="https://tvw.org/watch/processing-reaper", source_specs=[])
        s.add(source)
        await s.flush()
        request = ProcessingRequest(
            processor="audio_features",
            info_source_id=source.info_source_id,
            input_digests=["a" * 64],
            inputs=[{"uri": f"gs://co-gcs-replicator/blobs/{'a' * 64}.bin", "digest": "a" * 64}],
            spec={"algorithm_version": 1},
            spec_fingerprint="spec1:sha256:" + "b" * 64,
            media_type="audio/ogg",
            state=processing_requests.STATE_REQUESTED,
        )
        s.add(request)
        await s.flush()
        command = ProcessingCommand(
            command_id="pcmd-reaper-1",
            request_id=request.request_id,
            state=processing_requests.STATE_REQUESTED,
            issued_at=datetime.now(UTC) - age,
        )
        s.add(command)
        await s.commit()
        return command.command_id


@pytest.mark.asyncio
async def test_the_sweep_abandons_a_silent_processing_command_and_commits(session_factory):
    command_id = await _open_processing(session_factory, age=timedelta(hours=25))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        command = await s.get(ProcessingCommand, command_id)
        request = await s.get(ProcessingRequest, command.request_id)
    assert command.state == processing_requests.STATE_ABANDONED
    assert request.state == processing_requests.STATE_ABANDONED


@pytest.mark.asyncio
async def test_the_sweep_leaves_a_processing_command_inside_its_day(session_factory):
    command_id = await _open_processing(session_factory, age=timedelta(hours=12))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        command = await s.get(ProcessingCommand, command_id)
    assert command.state == processing_requests.STATE_REQUESTED


# --- retrievals (archiver#714 slice B) ---


async def _open_retrieval(session_factory, *, age: timedelta) -> Retrieval:
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/retrieval-reaper.pdf", source_specs=[])
        item = InfoItem(name="retrieval-reaper")
        s.add_all([source, item])
        await s.flush()
        row = Retrieval(
            info_item_id=item.info_item_id,
            info_source_id=source.info_source_id,
            state=retrievals.STATE_REQUESTED,
            issued_at=datetime.now(UTC) - age,
        )
        s.add(row)
        await s.commit()
        return row


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("hours", "state"),
    [(4, retrievals.STATE_ABANDONED), (2, retrievals.STATE_REQUESTED)],
)
async def test_the_sweep_abandons_a_retrieval_past_its_horizon(session_factory, hours, state):
    row = await _open_retrieval(session_factory, age=timedelta(hours=hours))

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        assert (await s.get(Retrieval, row.retrieval_id)).state == state


@pytest.mark.asyncio
async def test_a_retrieval_sweep_failure_leaves_the_others_alone(session_factory, monkeypatch):
    command_id = await _open_processing(session_factory, age=timedelta(hours=25))

    async def _broken(*_args, **_kwargs):
        raise RuntimeError("defect")

    monkeypatch.setattr(retrievals, "reap_open_retrievals", _broken)

    await replication_reaper.sweep_once(session_factory, horizon=timedelta(hours=6))

    async with session_factory() as s:
        command = await s.get(ProcessingCommand, command_id)
    assert command.state == processing_requests.STATE_ABANDONED
