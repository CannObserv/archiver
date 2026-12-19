"""Tests for the ``content.derived`` consumer (archiver#662 slice C).

Processor answers ``content.process`` here, for every issuer: Watcher's ``extract``
facts share the stream, so a fact for a command Archiver never issued is acked and
dropped quietly. The group starts at ``$`` and keeps no DLQ (broker#185 (a)).
"""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import patch

import pytest
from co_core.pure.adapters.bus.envelope import to_wire
from co_core.pure.adapters.bus.streams import CONTENT_DERIVED, group_name
from co_core.pure.align.models import ANALYSIS_AUDIO_MEDIA_TYPE, AUDIO_ENVELOPE_MEDIA_TYPE
from co_core.pure.align.spec import FeaturesSpec
from co_core.pure.models.changes import (
    ProcessingCompleteEvent,
    ProcessingFailedEvent,
    SourceRevisionObservedEvent,
)
from fakeredis import aioredis as fakeredis_aio
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.changes import derived_consumer, group_consumer
from src.core.models import InfoSource, ProcessingCommand, ProcessingRequest
from tests.core.changes._fakeredis_xautoclaim import with_redis_cursor

OCCURRED_AT = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
DIGEST = "e" * 64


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
    """These tests commit for real: the consumer opens its own session."""
    statements = (
        "TRUNCATE TABLE information.processing_commands CASCADE",
        "TRUNCATE TABLE information.processing_requests CASCADE",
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
async def open_command(session_factory) -> ProcessingCommand:
    """One ``audio_features`` request with its command open, committed for real."""
    async with session_factory() as s:
        source = InfoSource(url="https://tvw.org/watch/derived", source_specs=[])
        s.add(source)
        await s.flush()
        request = ProcessingRequest(
            processor="audio_features",
            info_source_id=source.info_source_id,
            input_digests=["a" * 64],
            inputs=[{"uri": f"gs://co-gcs-replicator/blobs/{'a' * 64}.bin", "digest": "a" * 64}],
            spec=FeaturesSpec().to_spec(),
            spec_fingerprint=FeaturesSpec().fingerprint(),
            media_type=ANALYSIS_AUDIO_MEDIA_TYPE,
            state="requested",
        )
        s.add(request)
        await s.flush()
        command = ProcessingCommand(
            command_id="pcmd-derived-1", request_id=request.request_id, state="requested"
        )
        s.add(command)
        await s.commit()
        return command


def _complete(command_id: str) -> dict:
    return to_wire(
        ProcessingCompleteEvent(
            occurred_at=OCCURRED_AT,
            command_id=command_id,
            info_source_id="01KTVPAV7WK5Y166600R9K7NJ3",
            empty=False,
            output_digest=f"sha256:{DIGEST}",
            output_uri=f"gs://co-gcs-processor/blobs/{DIGEST}.bin",
            output_size_bytes=512,
            output_media_type=AUDIO_ENVELOPE_MEDIA_TYPE,
            spec_schema_version=1,
            processor_version="0.54.10+1",
            spec_fingerprint=FeaturesSpec().fingerprint(),
        )
    )


def _failed(command_id: str, *, terminal: bool = True) -> dict:
    return to_wire(
        ProcessingFailedEvent(
            occurred_at=OCCURRED_AT,
            command_id=command_id,
            info_source_id="01KTVPAV7WK5Y166600R9K7NJ3",
            reason="input_unreadable" if terminal else "transient",
            terminal=terminal,
            detail="from the processor",
        )
    )


async def _ready(fake_redis, name: str = "derived:1") -> derived_consumer.DerivedConsumer:
    consumer = derived_consumer.build_consumer(fake_redis, consumer_name=name)
    await derived_consumer.ensure_group(consumer)
    return consumer


async def _consume(consumer, session_factory) -> int:
    return await derived_consumer.consume_once(
        session_factory=session_factory, consumer=consumer, block_ms=10
    )


async def _pending(fake_redis) -> int:
    info = await fake_redis.xpending(CONTENT_DERIVED, derived_consumer.CONSUMER_GROUP)
    return info["pending"] if isinstance(info, dict) else info[0]


async def _request(session_factory, command: ProcessingCommand) -> ProcessingRequest:
    async with session_factory() as s:
        return await s.get(ProcessingRequest, command.request_id)


# --- per-message ---


async def test_a_success_stores_the_output_and_acks(fake_redis, session_factory, open_command):
    consumer = await _ready(fake_redis)
    await fake_redis.xadd(CONTENT_DERIVED, _complete(open_command.command_id))

    assert await _consume(consumer, session_factory) == 1
    assert await _pending(fake_redis) == 0
    request = await _request(session_factory, open_command)
    assert request.state == "stored"
    assert request.output_digest == f"sha256:{DIGEST}"


async def test_a_terminal_failure_fails_the_request_and_acks(
    fake_redis, session_factory, open_command
):
    consumer = await _ready(fake_redis)
    await fake_redis.xadd(CONTENT_DERIVED, _failed(open_command.command_id))

    assert await _consume(consumer, session_factory) == 1
    assert await _pending(fake_redis) == 0
    request = await _request(session_factory, open_command)
    assert (request.state, request.reason) == ("failed", "input_unreadable")


async def test_another_issuers_fact_is_dropped_quietly(fake_redis, session_factory, open_command):
    """Watcher's ``extract`` facts share the stream: no WARNING per foreign fact."""
    consumer = await _ready(fake_redis)
    await fake_redis.xadd(CONTENT_DERIVED, _complete("watcher-extract-1"))
    await fake_redis.xadd(CONTENT_DERIVED, _failed("watcher-extract-2"))

    with patch.object(derived_consumer.logger, "warning") as warning:
        assert await _consume(consumer, session_factory) == 1  # READ_COUNT is 1
        assert await _consume(consumer, session_factory) == 1

    warning.assert_not_called()
    assert await _pending(fake_redis) == 0
    assert (await _request(session_factory, open_command)).state == "requested"


async def test_a_database_failure_leaves_the_message_pending(
    fake_redis, session_factory, open_command
):
    consumer = await _ready(fake_redis)
    await fake_redis.xadd(CONTENT_DERIVED, _complete(open_command.command_id))

    with patch(
        "src.core.changes.derived_consumer.apply_processing_complete",
        side_effect=RuntimeError("database is down"),
    ):
        assert await _consume(consumer, session_factory) == 0

    assert await _pending(fake_redis) == 1


async def test_a_foreign_event_type_is_acked_and_ignored(fake_redis, session_factory):
    consumer = await _ready(fake_redis)
    event = SourceRevisionObservedEvent(
        occurred_at=OCCURRED_AT,
        info_source_id="01KTVPAV7WK5Y166600R9K7NJ3",
        extracted_fingerprint="sha256:" + "d" * 64,
        captured_at=OCCURRED_AT,
        content_size_bytes=1024,
        content_media_type="text/plain",
        source_media_type="text/html",
        blob_uri="file:///blobs/d.bin",
        command_id="cmd-observed",
    )
    await fake_redis.xadd(CONTENT_DERIVED, to_wire(event))

    assert await _consume(consumer, session_factory) == 1
    assert await _pending(fake_redis) == 0


# --- around the loop ---


async def test_the_group_starts_at_dollar(fake_redis, session_factory, open_command):
    """The stream's history is other issuers' traffic: Archiver reads from its join."""
    await fake_redis.xadd(CONTENT_DERIVED, _complete(open_command.command_id))
    consumer = await _ready(fake_redis)

    assert await _consume(consumer, session_factory) == 0
    assert (await _request(session_factory, open_command)).state == "requested"


async def test_an_undecodable_frame_is_acked_without_a_dlq(fake_redis, session_factory):
    consumer = await _ready(fake_redis)
    await fake_redis.xadd(CONTENT_DERIVED, {"not": "an envelope"})

    with patch.object(group_consumer.logger, "warning") as warning:
        await _consume(consumer, session_factory)

    assert any("Acking undecodable" in c.args[0] for c in warning.call_args_list)
    assert await _pending(fake_redis) == 0
    assert await fake_redis.exists(f"{CONTENT_DERIVED}.dlq") == 0


def test_the_group_is_archivers_derived_group() -> None:
    assert derived_consumer.CONSUMER_GROUP == group_name(CONTENT_DERIVED, "archiver")
    assert derived_consumer.CONSUMER_GROUP == "archiver.derived"
