"""``content.derived`` ingest: the return leg of ``content.process`` (archiver#662 slice C).

Processor answers every issuer's ``content.process`` command here:
``processing_complete`` and ``processing_failed``, applied by
``src.core.services.processing_requests``.

What is specific to this stream:

- **Most of it is not Archiver's.** Watcher issues ``extract`` on the same
  command stream, and its facts land here too. A fact for a command Archiver
  never issued is acked and dropped at DEBUG, not WARNING: it is the stream's
  normal traffic, not an anomaly.
- **The group starts at ``$``.** The stream's history is other issuers'
  answers; Archiver has nothing to learn from it, and reading it from ``0``
  would apply nothing and cost a backlog. The group is created at startup
  whatever ``ARCHIVER_PROCESSING_ISSUANCE`` says, so it exists before the first
  command is sent.
- **No DLQ** (broker#185 (a)). An undecodable frame is acked with a WARNING. The
  broker grants Archiver nothing on ``content.derived.dlq``, and a request whose
  answer is lost is closed by the reaper, then asked again.

The delivery machinery is ``src.core.changes.group_consumer``. The silent case
(no fact at all) is ``replication_reaper``'s processing sweep.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TYPE_CHECKING

from co_core.pure.adapters.bus.streams import CONTENT_DERIVED, group_name
from co_core.pure.models.changes import ProcessingCompleteEvent, ProcessingFailedEvent
from co_core_aio.bus import BusMessage
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.core.changes import group_consumer
from src.core.changes.backoff import ERROR_BACKOFF_BASE_SECONDS
from src.core.liveness import LoopProgress
from src.core.logging import get_logger
from src.core.services.processing_requests import (
    apply_processing_complete,
    apply_processing_failed,
)
from src.core.services.replication_writeback import UnknownCommandError

if TYPE_CHECKING:
    from redis.asyncio import Redis

logger = get_logger(__name__)

# ``archiver.derived``, derived rather than spelled (cannobserv#384).
CONSUMER_GROUP = group_name(CONTENT_DERIVED, "archiver")

# The stream's history is other issuers' traffic: start from the join.
START_ID = "$"

consumer_enabled = group_consumer.consumer_enabled
DerivedConsumer = group_consumer.GroupConsumer


def build_consumer(client: Redis, *, consumer_name: str | None = None) -> DerivedConsumer:
    """Build the group reader for ``content.derived``: from ``$``, with no DLQ."""
    return group_consumer.build_group_consumer(
        client,
        topic=CONTENT_DERIVED,
        group=CONSUMER_GROUP,
        consumer_name=consumer_name,
        start_id=START_ID,
        dead_letters=False,
    )


async def ensure_group(consumer: DerivedConsumer) -> None:
    """Create the group at ``$``: see ``group_consumer.ensure_group``."""
    await group_consumer.ensure_group(consumer)


async def handle_message(
    session_factory: async_sessionmaker[AsyncSession], message: BusMessage
) -> bool:
    """Apply one processing fact. Returns ``True``: every decoded fact may be acked.

    A failure a retry could fix (the database being down) raises instead,
    leaving the entry pending.
    """
    payload = message.payload

    if isinstance(payload, ProcessingCompleteEvent):
        return await _apply(
            session_factory,
            message,
            lambda session: apply_processing_complete(session, payload),
            command_id=payload.command_id,
        )

    if isinstance(payload, ProcessingFailedEvent):
        return await _apply(
            session_factory,
            message,
            lambda session: apply_processing_failed(session, payload),
            command_id=payload.command_id,
        )

    logger.info(
        "Ignoring a non-processing event on content.derived",
        extra={"event_type": getattr(payload, "event_type", None)},
    )
    return True


async def _apply(
    session_factory: async_sessionmaker[AsyncSession],
    message: BusMessage,
    write: Callable[[AsyncSession], Awaitable[object]],
    *,
    command_id: str,
) -> bool:
    """Run one writeback in its own transaction, committing before the ack."""
    async with session_factory() as session:
        try:
            await write(session)
        except UnknownCommandError:
            # Another issuer's command (Watcher's extract): the stream's normal traffic.
            logger.debug(
                "Dropping a processing fact for another issuer's command",
                extra={"command_id": command_id, "message_id": message.message_id},
            )
            return True
        await session.commit()
    return True


def _handler(session_factory: async_sessionmaker[AsyncSession]) -> group_consumer.MessageHandler:
    async def _handle(message: BusMessage) -> bool:
        return await handle_message(session_factory, message)

    return _handle


async def consume_once(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    consumer: DerivedConsumer,
    count: int = group_consumer.READ_COUNT,
    block_ms: int | None = None,
) -> int:
    """Read and process up to ``count`` facts. Returns how many settled."""
    return await group_consumer.consume_once(
        consumer=consumer, handle=_handler(session_factory), count=count, block_ms=block_ms
    )


async def run(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    consumer: DerivedConsumer,
    stop_event: asyncio.Event | None = None,
    block_ms: int = group_consumer.READ_BLOCK_MS,
    claim_interval_iterations: int = group_consumer.CLAIM_INTERVAL_ITERATIONS,
    claim_min_idle_ms: int = group_consumer.CLAIM_MIN_IDLE_MS,
    error_backoff_base: float = ERROR_BACKOFF_BASE_SECONDS,
    progress: LoopProgress | None = None,
) -> None:
    """Apply processing facts until ``stop_event`` is set."""
    await group_consumer.run(
        consumer=consumer,
        handle=_handler(session_factory),
        stop_event=stop_event,
        block_ms=block_ms,
        claim_interval_iterations=claim_interval_iterations,
        claim_min_idle_ms=claim_min_idle_ms,
        error_backoff_base=error_backoff_base,
        progress=progress,
    )
