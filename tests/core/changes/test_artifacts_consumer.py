"""Tests for the ``content.artifacts`` consumer (archiver#170).

Archiver's second group consumer, and the one that closes the replication loop:
`replication_complete` is what finally writes `info_item_rep_specs.public_url`.

Covers, per-message:
1. A success fact → public_url on the assignment, command closed, message acked
2. A repeat of the same success → idempotent (T4 re-emits by design)
3. A terminal failure → command closed with the producer's reason, acked
4. A non-terminal failure → command still open, acked
5. An unknown command_id → ack and drop, nothing written
6. A DB failure leaves the message un-acked (redelivery, not loss)
7. Another event type on the stream → acked, ignored
7a. ``capture_stored`` / ``capture_failed`` (archiver#380) → applied to the
   capture command, acked; unknown command → dropped
8. ``blob_persisted`` / ``persist_failed`` (archiver#276) → applied to the persist
   command and its digest's revisions, acked; unknown command → dropped

And, around the loop:
9. The group is created at "0"
10. A poison frame is DLQ'd rather than wedging the loop
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from co_core.pure.adapters.bus.envelope import to_wire
from co_core.pure.adapters.bus.streams import CONTENT_ARTIFACTS, group_name
from co_core.pure.models.changes import (
    BlobPersistedEvent,
    PersistFailedEvent,
    ReplicationCompleteEvent,
    ReplicationFailedEvent,
    SourceRevisionObservedEvent,
)
from fakeredis import aioredis as fakeredis_aio
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.changes import artifacts_consumer, group_consumer
from src.core.changes.artifacts_consumer import CONSUMER_GROUP
from src.core.models import (
    CaptureCommand,
    InfoItem,
    InfoItemRepSpec,
    InfoSource,
    MediaCommand,
    MediaPreservation,
    PersistCommand,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.services.capture import STATE_FAILED as CAPTURE_FAILED
from src.core.services.capture import STATE_REQUESTED as CAPTURE_REQUESTED
from src.core.services.capture import STATE_STORED as CAPTURE_STORED
from src.core.services.persist_writeback import STATE_PERSISTED
from src.core.services.replication_issuance import STATE_REQUESTED
from src.core.services.replication_writeback import (
    STATE_COMPLETE,
    STATE_FAILED,
)
from tests.core.changes._fakeredis_xautoclaim import with_redis_cursor

PUBLIC_URL = "https://storage.googleapis.com/co-archive/archive/wa-lcb/x.html"
OCCURRED_AT = datetime(2026, 8, 18, 9, 0, tzinfo=UTC)


@pytest.fixture
async def fake_redis():
    r = with_redis_cursor(fakeredis_aio.FakeRedis())
    yield r
    await r.aclose()


@pytest.fixture
def session_factory(test_engine):
    return async_sessionmaker(bind=test_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_tables(test_engine):
    """These tests commit for real — the consumer opens its own session, so the
    savepoint-isolated ``session`` fixture would be invisible to it."""
    statements = (
        "TRUNCATE TABLE information.capture_commands CASCADE",
        "TRUNCATE TABLE information.persist_commands CASCADE",
        "TRUNCATE TABLE information.replication_commands CASCADE",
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


@pytest.fixture
async def issued_command(session_factory) -> ReplicationCommand:
    """One assignment with one open command against it, committed for real."""
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/artifacts", source_specs=[])
        item = InfoItem(name="artifacts-item", rep_fields={})
        spec = RepSpec(provider="gcs", name="artifacts-spec", schema_version=1, document={})
        s.add_all([source, item, spec])
        await s.flush()
        assignment = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
        revision = SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "b" * 64,
            captured_at=datetime.now(UTC),
        )
        s.add_all([assignment, revision])
        await s.flush()
        command = ReplicationCommand(
            command_id="cmd-artifacts-1",
            info_item_rep_spec_id=assignment.id,
            source_revision_id=revision.source_revision_id,
            info_source_id=revision.info_source_id,
            provider="gcs",
            credentials_alias="alias",
            destination="archive/wa-lcb/x.html",
            media_type="text/html",
            blob_uri="file:///blobs/b.bin",
            state=STATE_REQUESTED,
        )
        s.add(command)
        await s.commit()
        return command


async def _assignment(session_factory, command: ReplicationCommand) -> InfoItemRepSpec:
    async with session_factory() as s:
        return await s.get(InfoItemRepSpec, command.info_item_rep_spec_id)


async def _reload(session_factory, command: ReplicationCommand) -> ReplicationCommand:
    async with session_factory() as s:
        return await s.get(ReplicationCommand, command.command_id)


def _complete(command: ReplicationCommand, public_url: str = PUBLIC_URL) -> dict:
    event = ReplicationCompleteEvent(
        occurred_at=OCCURRED_AT,
        command_id=command.command_id,
        public_url=public_url,
        info_item_rep_spec_id=str(command.info_item_rep_spec_id),
        source_revision_id=str(command.source_revision_id),
        info_source_id=str(command.info_source_id),
    )
    return to_wire(event)


def _failed(command: ReplicationCommand, *, reason: str, terminal: bool) -> dict:
    event = ReplicationFailedEvent(
        occurred_at=OCCURRED_AT,
        command_id=command.command_id,
        info_item_rep_spec_id=str(command.info_item_rep_spec_id),
        source_revision_id=str(command.source_revision_id),
        info_source_id=str(command.info_source_id),
        reason=reason,
        terminal=terminal,
        attempts=2,
        detail="from the producer",
    )
    return to_wire(event)


async def _publish(fake_redis, fields: dict) -> None:
    await fake_redis.xadd(CONTENT_ARTIFACTS, fields)


async def _consume(fake_redis, session_factory, *, name: str = "artifacts:1") -> int:
    consumer = artifacts_consumer.build_consumer(fake_redis, consumer_name=name)
    await artifacts_consumer.ensure_group(consumer)
    return await artifacts_consumer.consume_once(
        session_factory=session_factory, consumer=consumer, block_ms=10
    )


async def _pending(fake_redis) -> int:
    info = await fake_redis.xpending(CONTENT_ARTIFACTS, artifacts_consumer.CONSUMER_GROUP)
    return info["pending"] if isinstance(info, dict) else info[0]


# --- per-message ---


@pytest.mark.asyncio
async def test_success_writes_public_url_and_acks(fake_redis, session_factory, issued_command):
    await _publish(fake_redis, _complete(issued_command))

    settled = await _consume(fake_redis, session_factory)

    assert settled == 1
    assert await _pending(fake_redis) == 0
    assignment = await _assignment(session_factory, issued_command)
    assert assignment.public_url == PUBLIC_URL
    command = await _reload(session_factory, issued_command)
    assert command.state == STATE_COMPLETE


@pytest.mark.asyncio
async def test_repeated_success_is_idempotent(fake_redis, session_factory, issued_command):
    """A redelivery that finds matching bytes re-emits the same fact by design."""
    await _publish(fake_redis, _complete(issued_command))
    await _consume(fake_redis, session_factory)
    await _publish(fake_redis, _complete(issued_command))

    assert await _consume(fake_redis, session_factory) == 1

    assignment = await _assignment(session_factory, issued_command)
    assert assignment.public_url == PUBLIC_URL


@pytest.mark.asyncio
async def test_terminal_failure_closes_the_command(fake_redis, session_factory, issued_command):
    await _publish(fake_redis, _failed(issued_command, reason="blob_expired", terminal=True))

    assert await _consume(fake_redis, session_factory) == 1

    command = await _reload(session_factory, issued_command)
    assert command.state == STATE_FAILED
    assert command.reason == "blob_expired"
    assert command.closed_at is not None


@pytest.mark.asyncio
async def test_non_terminal_failure_leaves_the_command_open_and_acks(
    fake_redis, session_factory, issued_command
):
    """The *message* is settled either way — the command's openness is registry
    state, not delivery state."""
    await _publish(
        fake_redis, _failed(issued_command, reason="provider_unavailable", terminal=False)
    )

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    command = await _reload(session_factory, issued_command)
    assert command.state == STATE_REQUESTED
    assert command.closed_at is None


@pytest.mark.asyncio
async def test_unknown_command_id_is_dropped(fake_redis, session_factory, issued_command):
    """The registry is the authority on what it issued; a fact about anything
    else is ack-and-drop, matching content.revisions' unknown-source posture."""
    stray = ReplicationCompleteEvent(
        occurred_at=OCCURRED_AT,
        command_id="never-issued",
        public_url=PUBLIC_URL,
        info_item_rep_spec_id=str(issued_command.info_item_rep_spec_id),
        source_revision_id=str(issued_command.source_revision_id),
        info_source_id=str(issued_command.info_source_id),
    )
    await _publish(fake_redis, to_wire(stray))

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    assignment = await _assignment(session_factory, issued_command)
    assert assignment.public_url is None


@pytest.mark.asyncio
async def test_database_failure_leaves_the_message_pending(
    fake_redis, session_factory, issued_command
):
    """Redelivery, not loss — the ack strictly follows the commit."""
    await _publish(fake_redis, _complete(issued_command))

    with patch(
        "src.core.changes.artifacts_consumer.apply_success",
        side_effect=RuntimeError("database is down"),
    ):
        settled = await _consume(fake_redis, session_factory)

    assert settled == 0
    assert await _pending(fake_redis) == 1


@pytest.mark.asyncio
async def test_foreign_event_type_is_acked_and_ignored(fake_redis, session_factory, issued_command):
    """It decoded fine, it just is not ours."""
    observed = SourceRevisionObservedEvent(
        occurred_at=OCCURRED_AT,
        info_source_id=str(issued_command.info_source_id),
        extracted_fingerprint="sha256:" + "d" * 64,
        captured_at=OCCURRED_AT,
        content_size_bytes=1024,
        content_media_type="text/plain",
        source_media_type="text/html",
        blob_uri="file:///blobs/d.bin",
        command_id="cmd-observed",
    )
    await _publish(fake_redis, to_wire(observed))

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    async with session_factory() as s:
        count = await s.scalar(select(func.count()).select_from(ReplicationCommand))
    assert count == 1


# --- the capture outcomes (archiver#380 slice A) ---
#
# co-core 0.37.1 decodes the pair; until #380 they took the foreign-event ack
# (#397). Each now closes the capture command it names.

CAPTURE_DIGEST = "e" * 64


@pytest.fixture
async def capture_command(session_factory) -> CaptureCommand:
    """One source with one open capture command against it, committed for real."""
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/artifacts", source_specs=[])
        s.add(source)
        await s.flush()
        command = CaptureCommand(
            command_id="ccmd-artifacts-1",
            info_source_id=source.info_source_id,
            url=source.url,
            viewport_width=1280,
            viewport_height=800,
            full_page=True,
            state=CAPTURE_REQUESTED,
        )
        s.add(command)
        await s.commit()
        return command


def _capture_frame(event_type: str, payload: dict, *, command_id: str) -> dict[str, str]:
    """A capture outcome as Replicator would put it on the wire (cannobserv#571).

    Built by hand, not with ``to_wire``: it is the frame that arrives, whatever
    co-core this side has installed.
    """
    occurred_at = OCCURRED_AT.isoformat()
    body = {
        "schema_version": 1,
        "event_type": event_type,
        "occurred_at": occurred_at,
        "command_id": command_id,
        "url": "https://example.com/artifacts",
        "info_source_id": "01K2E0CCCCCCCCCCCCCCCCCCCC",
        **payload,
    }
    return {
        "key": f"{command_id}:{occurred_at}",
        "payload": json.dumps(body),
        "event_type": event_type,
        "schema_version": "1",
        "occurred_at": occurred_at,
        "content_type": "application/json",
    }


_CAPTURE_STORED = {
    "content_fingerprint": CAPTURE_DIGEST,
    "blob_uri": f"gs://co-gcs-blobs/blobs/{CAPTURE_DIGEST}.bin",
    "media_type": "image/png",
    "size_bytes": 2048,
    "image_width": 1280,
    "image_height": 4096,
    "final_url": "https://example.com/artifacts",
    "captured_at": OCCURRED_AT.isoformat(),
    "blob_expires_at": "2026-08-25T09:00:00+00:00",
}


async def _capture(session_factory, command: CaptureCommand) -> CaptureCommand:
    async with session_factory() as s:
        return await s.get(CaptureCommand, command.command_id)


@pytest.mark.asyncio
async def test_capture_stored_closes_the_command_and_acks(
    fake_redis, session_factory, capture_command
):
    await _publish(
        fake_redis,
        _capture_frame("capture_stored", _CAPTURE_STORED, command_id=capture_command.command_id),
    )

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0
    assert await fake_redis.xlen(f"{CONTENT_ARTIFACTS}.dlq") == 0

    row = await _capture(session_factory, capture_command)
    assert row.state == CAPTURE_STORED
    assert row.content_fingerprint == CAPTURE_DIGEST
    assert row.image_height == 4096
    assert row.blob_expires_at == datetime(2026, 8, 25, 9, 0, tzinfo=UTC)


@pytest.mark.asyncio
async def test_capture_failed_is_recorded_and_acked(fake_redis, session_factory, capture_command):
    await _publish(
        fake_redis,
        _capture_frame(
            "capture_failed",
            {"reason": "wait_timeout", "terminal": True, "detail": "load not reached"},
            command_id=capture_command.command_id,
        ),
    )

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    row = await _capture(session_factory, capture_command)
    assert row.state == CAPTURE_FAILED
    assert row.reason == "wait_timeout"
    assert row.detail == "load not reached"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("capture_stored", _CAPTURE_STORED),
        ("capture_failed", {"reason": "http_status", "terminal": True, "status_code": 404}),
    ],
)
async def test_capture_outcome_for_unknown_command_is_dropped(
    fake_redis, session_factory, capture_command, event_type, payload
):
    """Only Archiver issues ``content.capture``: a fact about anything else is
    ack-and-drop, never the foreign-event ack it took before #380."""
    await _publish(fake_redis, _capture_frame(event_type, payload, command_id="ccmd-unknown"))

    with (
        patch.object(artifacts_consumer.logger, "info") as info,
        patch.object(artifacts_consumer.logger, "warning") as warning,
    ):
        assert await _consume(fake_redis, session_factory) == 1

    assert await _pending(fake_redis) == 0
    assert await fake_redis.xlen(f"{CONTENT_ARTIFACTS}.dlq") == 0
    assert not [c for c in info.call_args_list if c.args[0].startswith("Ignoring non-outcome")]
    dropped = [c for c in warning.call_args_list if "never issued" in c.args[0]]
    assert [c.kwargs["extra"]["command_id"] for c in dropped] == ["ccmd-unknown"]
    row = await _capture(session_factory, capture_command)
    assert row.state == CAPTURE_REQUESTED


# --- the persist outcomes (archiver#276) ---
#
# Both decode once co-core >= 0.19.6 is pinned, so without these branches they
# would fall through to the foreign-event ack below and be lost, not quarantined.

PERSIST_DIGEST = "c" * 64


@pytest.fixture
async def persist_command(session_factory) -> PersistCommand:
    """One revision carrying a raw digest, with one open persist against it."""
    async with session_factory() as s:
        source = InfoSource(url="https://example.com/persist", source_specs=[])
        s.add(source)
        await s.flush()
        revision = SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "a" * 64,
            captured_at=datetime.now(UTC),
            blob_fingerprint=PERSIST_DIGEST,
        )
        s.add(revision)
        await s.flush()
        command = PersistCommand(
            command_id="pcmd-artifacts-1",
            source_revision_id=revision.source_revision_id,
            content_fingerprint=PERSIST_DIGEST,
            blob_uri=f"gs://co-gcs-blobs/blobs/{PERSIST_DIGEST}.bin",
            media_type="text/html",
            state=STATE_REQUESTED,
        )
        s.add(command)
        await s.commit()
        return command


async def _persisted_revision(session_factory, command: PersistCommand) -> SourceRevision:
    async with session_factory() as s:
        return await s.get(SourceRevision, command.source_revision_id)


@pytest.mark.asyncio
async def test_blob_persisted_stamps_the_revision_and_acks(
    fake_redis, session_factory, persist_command
):
    fact = BlobPersistedEvent(
        occurred_at=OCCURRED_AT,
        command_id=persist_command.command_id,
        content_fingerprint=PERSIST_DIGEST,
        size_bytes=77,
    )
    await _publish(fake_redis, to_wire(fact))

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    revision = await _persisted_revision(session_factory, persist_command)
    assert revision.persisted_at == OCCURRED_AT
    async with session_factory() as s:
        command = await s.get(PersistCommand, persist_command.command_id)
    assert command.state == STATE_PERSISTED
    assert command.size_bytes == 77


@pytest.mark.asyncio
async def test_persist_failed_is_recorded_and_acked(fake_redis, session_factory, persist_command):
    fact = PersistFailedEvent(
        occurred_at=OCCURRED_AT,
        command_id=persist_command.command_id,
        content_fingerprint=PERSIST_DIGEST,
        reason="blob_expired",
        terminal=True,
    )
    await _publish(fake_redis, to_wire(fact))

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    async with session_factory() as s:
        command = await s.get(PersistCommand, persist_command.command_id)
    assert command.state == STATE_FAILED
    assert command.reason == "blob_expired"
    revision = await _persisted_revision(session_factory, persist_command)
    assert revision.persisted_at is None


@pytest.mark.asyncio
async def test_persist_outcome_for_unknown_command_is_dropped(
    fake_redis, session_factory, persist_command
):
    fact = BlobPersistedEvent(
        occurred_at=OCCURRED_AT,
        command_id="never-issued",
        content_fingerprint=PERSIST_DIGEST,
        size_bytes=1,
    )
    await _publish(fake_redis, to_wire(fact))

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0

    revision = await _persisted_revision(session_factory, persist_command)
    assert revision.persisted_at is None


# --- around the loop ---


@pytest.mark.asyncio
async def test_group_is_created_at_zero(fake_redis, session_factory, issued_command):
    """Entries published before the group exists are still consumed — the
    ordering guarantee that lets the consumer land before the producer cuts
    over."""
    await _publish(fake_redis, _complete(issued_command))

    assert await _consume(fake_redis, session_factory) == 1

    assignment = await _assignment(session_factory, issued_command)
    assert assignment.public_url == PUBLIC_URL


@pytest.mark.asyncio
async def test_undecodable_frame_is_quarantined(fake_redis, session_factory):
    """A frame that will not decode goes to the DLQ instead of wedging the loop."""
    await fake_redis.xadd(CONTENT_ARTIFACTS, {"not": "an envelope"})

    with patch.object(group_consumer.logger, "warning") as warning:
        settled = await _consume(fake_redis, session_factory)

    assert settled == 0
    # The scan ended on the cursor, not on MAX_QUARANTINE_PASSES (archiver#259).
    assert not [c for c in warning.call_args_list if "pass ceiling" in c.args[0]]
    dlq_len = await fake_redis.xlen(f"{CONTENT_ARTIFACTS}.dlq")
    assert dlq_len == 1


def test_consumer_group_conforms_to_the_cluster_convention() -> None:
    """The group name is derived, not spelled (cannobserv#384).

    co-core's ``<service>.<stream-suffix>`` convention went 0/5 across the
    cluster while it existed only as a docstring beside a free-string ``group``
    parameter. Since >=0.13.1 it is an importable helper, so archiver derives
    rather than restates. ``archiver.artifacts`` is what the broker already
    carries, so this is a no-op at runtime and needs no rename in
    CannObserv/broker#1 Phase 3.

    **The literal assertion below is the load-bearing half, and it guards
    upstream.** Deriving moved a wire contract's value out of this repo: a
    future co-core that changed ``group_name``'s derivation would rename
    archiver's consumer group on a plain ``uv sync``, with no diff here to
    review. ``ensure_group`` creates at ``0`` rather than ``$``
    (``group_consumer.py``) and every handler is idempotent, so the damage is a
    full replay plus an orphaned group on the broker rather than skipped
    messages - but nothing else in the repo would catch it. Do not "simplify"
    this test by dropping the comparison against the literal; the comparison
    against ``group_name`` is the tautological half.
    """
    assert CONSUMER_GROUP == group_name(CONTENT_ARTIFACTS, "archiver")
    assert CONSUMER_GROUP == "archiver.artifacts"


# --- the media outcomes (archiver#662 slice B) ---
#
# co-core 0.54.10 decodes the pair, and #662 slice A acked them as foreign while
# Archiver issued no content.media. Each now closes the media command it names.

MEDIA_SHA = "d" * 64


@pytest.fixture
async def media_command(session_factory) -> MediaCommand:
    """One preservation with one open media command, committed for real."""
    async with session_factory() as s:
        source = InfoSource(url="https://tvw.org/watch/media", source_specs=[])
        item = InfoItem(name="media-item", rep_fields={})
        s.add_all([source, item])
        await s.flush()
        preservation = MediaPreservation(
            info_item_id=item.info_item_id,
            info_source_id=source.info_source_id,
            url=source.url,
            outputs=["analysis-audio/1"],
            state="requested",
        )
        s.add(preservation)
        await s.flush()
        command = MediaCommand(
            command_id="mcmd-artifacts-1",
            preservation_id=preservation.preservation_id,
            state="requested",
        )
        s.add(command)
        await s.commit()
        return command


_MEDIA_STORED = {
    "tools": {"ffmpeg": "7.1"},
    "fetched": [
        {
            "url": "https://m-download.invintus.com/x_audio.mp3",
            "via": "invintus",
            "sha256": MEDIA_SHA,
            "size_bytes": 4096,
            "media_type": "audio/mpeg",
            "container_start_us": 0,
            "duration_us": 60_000_000,
            "fetched_at": OCCURRED_AT.isoformat(),
        }
    ],
    "outputs": [
        {
            "output": "analysis-audio/1",
            "status": "stored",
            "content_fingerprint": "f" * 64,
            "uri": "gs://co-gcs-replicator/blobs/" + "f" * 64 + ".bin",
            "media_type": "audio/ogg",
            "size_bytes": 512,
            "source_sha256": MEDIA_SHA,
            "method": "encoded",
        }
    ],
}


async def _media(session_factory, command: MediaCommand) -> tuple[MediaCommand, MediaPreservation]:
    async with session_factory() as s:
        row = await s.get(MediaCommand, command.command_id)
        return row, await s.get(MediaPreservation, row.preservation_id)


@pytest.mark.asyncio
async def test_media_stored_closes_the_command_and_acks(fake_redis, session_factory, media_command):
    await _publish(
        fake_redis,
        _capture_frame("media_stored", _MEDIA_STORED, command_id=media_command.command_id),
    )

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0
    assert await fake_redis.xlen(f"{CONTENT_ARTIFACTS}.dlq") == 0
    command, preservation = await _media(session_factory, media_command)
    assert (command.state, preservation.state) == ("stored", "stored")


@pytest.mark.asyncio
async def test_media_failed_is_recorded_and_acked(fake_redis, session_factory, media_command):
    await _publish(
        fake_redis,
        _capture_frame(
            "media_failed",
            {"reason": "media_too_large", "terminal": True},
            command_id=media_command.command_id,
        ),
    )

    assert await _consume(fake_redis, session_factory) == 1
    assert await _pending(fake_redis) == 0
    command, preservation = await _media(session_factory, media_command)
    assert (command.state, preservation.state, preservation.reason) == (
        "failed",
        "failed",
        "media_too_large",
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("event_type", "payload"),
    [
        ("media_stored", _MEDIA_STORED),
        ("media_failed", {"reason": "origin_refused", "terminal": True}),
    ],
)
async def test_media_outcome_for_unknown_command_is_dropped(
    fake_redis, session_factory, media_command, event_type, payload
):
    await _publish(fake_redis, _capture_frame(event_type, payload, command_id="mcmd-unknown"))

    with patch.object(artifacts_consumer.logger, "warning") as warning:
        assert await _consume(fake_redis, session_factory) == 1

    assert await _pending(fake_redis) == 0
    assert await fake_redis.xlen(f"{CONTENT_ARTIFACTS}.dlq") == 0
    dropped = [c for c in warning.call_args_list if "never issued" in c.args[0]]
    assert [c.kwargs["extra"]["command_id"] for c in dropped] == ["mcmd-unknown"]
    command, _ = await _media(session_factory, media_command)
    assert command.state == "requested"
