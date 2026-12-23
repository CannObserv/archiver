"""Periodic sweep for replication commands that produced no fact (archiver#170).

MUST-6's obligation, and the reason it is a *timer* rather than something the
``content.artifacts`` consumer does on the side: the condition it detects is the
**absence** of a message. A sweep driven by arrivals would never fire in exactly
the case it exists for — Replicator retrying a provider 5xx unboundedly, silently,
publishing nothing at all while it does.

Shaped after ``registry_snapshot``: its own task, sharing the publisher's stop
event, failing without touching anything else. For replication it publishes
nothing and re-issues nothing — see ``reap_open_commands`` for why an automatic
retry into a permanent store is the wrong default.

**Persist commands ride the same timer** (archiver#276): their silence is the
same absence, and the persist contract's P3 asks for a reaper. There the answer
is to re-issue, capped, because a duplicate persist is a no-op success on a
content-addressed key — see ``persist_issuance.reap_open_persists``. A re-issue
is an outbox row, so the publisher still does the publishing.

**Capture commands ride it too** (archiver#380), past their own one-hour
horizon (``capture.DEFAULT_REAP_HORIZON``). Each is abandoned and, in the same
transaction, re-issued with what it sent, up to ``capture.MAX_CAPTURE_REISSUES``
times (slice C; C2 asks for it). The same half runs slice B's catch-up
(``persist_issuance.persist_missing_captures``): a stored capture still owed a
``content.persist`` gets one, after the persist half above has abandoned any
silent one.

**Media commands ride it too** (archiver#662), past their own 24 h horizon
(``ARCHIVER_MEDIA_REAP_HORIZON``, ``media_preservation.DEFAULT_REAP_HORIZON``),
past Replicator's restart (~8 h) and transient (~12 h) cases and broker's
21 h 10 m pending-entry age, so broker's warning fires first. Each
silent command is abandoned and re-issued once with what it sent. The pass then
sends queued preservations into any slot it freed.

**Processing commands ride it too** (archiver#662 slice C), past a fixed 24 h
(``processing_requests.DEFAULT_REAP_HORIZON``). The reaper only abandons: a
silent command is re-issued when a later one is answered, by the fact path. The
pass then sends queued requests into any slot it freed.

**Retrievals ride it too** (archiver#714 slice B), past their own 3 h
(``ARCHIVER_RETRIEVAL_REAP_HORIZON``, ``retrievals.DEFAULT_REAP_HORIZON``). The
reaper only abandons: Watcher re-issues a silent fetch itself. The same pass
closes rows whose bytes were kept or expired without a fact reaching them, then
sends queued rows, which is what retries a refused one.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.core.changes.backoff import ERROR_BACKOFF_BASE_SECONDS, error_backoff_seconds
from src.core.logging import get_logger
from src.core.services import (
    capture,
    media_preservation,
    persist_issuance,
    processing_requests,
    retrievals,
)
from src.core.services.replication_writeback import DEFAULT_REAP_HORIZON, reap_open_commands

logger = get_logger(__name__)

# How often to sweep. Well under the horizon so a command crosses it in one
# period rather than one-and-a-bit, and far too rare to matter as load.
DEFAULT_INTERVAL_SECONDS = 900.0

_MIN_INTERVAL_SECONDS = 60.0
_MIN_HORIZON_SECONDS = 300.0


def resolve_interval(raw: str | None, default: float = DEFAULT_INTERVAL_SECONDS) -> float:
    """Parse ``ARCHIVER_REPLICATION_REAP_INTERVAL`` defensively.

    A malformed knob degrades to the default rather than killing the task — the
    ``resolve_stream_maxlen`` precedent: an operator typo must not silently
    disable a safety net.
    """
    return _positive_float(raw, default, _MIN_INTERVAL_SECONDS, "reap interval")


def resolve_horizon(raw: str | None, default: timedelta = DEFAULT_REAP_HORIZON) -> timedelta:
    """Parse ``ARCHIVER_REPLICATION_REAP_HORIZON`` (seconds) defensively.

    Floored well above a plausible provider retry burst: abandoning a command
    Replicator is still working on turns a slow success into a permanent-looking
    failure in the dashboard.
    """
    seconds = _positive_float(raw, default.total_seconds(), _MIN_HORIZON_SECONDS, "reap horizon")
    return timedelta(seconds=seconds)


# Replicator's bound (#662 issuecomment-7863909611, replicator#370): more than three
# 4 h deadlines plus the 4 h 10 m reclaim idle, 16 h 10 m. A horizon under it could
# abandon, and re-issue, a command still being worked.
_MIN_MEDIA_HORIZON_SECONDS = 3 * 4 * 3600 + (4 * 3600 + 10 * 60)


def resolve_media_horizon(
    raw: str | None, default: timedelta = media_preservation.DEFAULT_REAP_HORIZON
) -> timedelta:
    """Parse ``ARCHIVER_MEDIA_REAP_HORIZON`` (seconds) defensively, floored at 16 h 10 m."""
    seconds = _positive_float(
        raw, default.total_seconds(), _MIN_MEDIA_HORIZON_SECONDS, "media reap horizon"
    )
    return timedelta(seconds=seconds)


def _positive_float(raw: str | None, default: float, minimum: float, label: str) -> float:
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError:
        logger.warning("Ignoring malformed %s; using default", label, extra={"value": raw})
        return default
    if value < minimum:
        logger.warning(
            "Clamping %s to its floor",
            label,
            extra={"value": value, "minimum": minimum},
        )
        return minimum
    return value


async def sweep_once(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    horizon: timedelta,
    persist_horizon: timedelta = persist_issuance.DEFAULT_REAP_HORIZON,
    capture_horizon: timedelta = capture.DEFAULT_REAP_HORIZON,
    media_horizon: timedelta = media_preservation.DEFAULT_REAP_HORIZON,
) -> int:
    """One pass over every command family. Returns how many *replication*
    commands were abandoned; the persist and capture halves log their own counts.

    One session and transaction each: a defect in a newer half must not roll
    back, or block, replication's reaping, which is MUST-6's safety net. The
    persist and capture failures are logged and contained; replication's still
    raises into ``run``'s backoff (CR 10).
    """
    async with session_factory() as session:
        reaped = await reap_open_commands(session, horizon=horizon)
        if reaped:
            await session.commit()
    try:
        await _sweep_persists(session_factory, horizon=persist_horizon)
    except Exception:
        logger.exception("Persist reaper sweep failed; replication reaping unaffected")
    try:
        await _sweep_captures(session_factory, horizon=capture_horizon)
    except Exception:
        logger.exception("Capture reaper sweep failed; replication reaping unaffected")
    try:
        await _sweep_media(session_factory, horizon=media_horizon)
    except Exception:
        logger.exception("Media reaper sweep failed; replication reaping unaffected")
    try:
        await _sweep_processing(session_factory)
    except Exception:
        logger.exception("Processing reaper sweep failed; replication reaping unaffected")
    try:
        await _sweep_retrievals(session_factory)
    except Exception:
        logger.exception("Retrieval reaper sweep failed; replication reaping unaffected")
    return reaped


async def _sweep_retrievals(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Abandon silent retrievals, settle unreported ones, then send what is queued."""
    async with session_factory() as session:
        abandoned = await retrievals.reap_open_retrievals(session)
        await session.commit()
    if abandoned:
        logger.warning(
            "Abandoned silent retrievals past the horizon", extra={"abandoned": abandoned}
        )


async def _sweep_processing(session_factory: async_sessionmaker[AsyncSession]) -> None:
    """Abandon silent processing commands past their day, then fill any freed slot."""
    async with session_factory() as session:
        abandoned = await processing_requests.reap_open_processing(session)
        await session.commit()
    if abandoned:
        logger.warning(
            "Abandoned silent processing commands past the horizon",
            extra={"abandoned": abandoned},
        )


async def _sweep_media(
    session_factory: async_sessionmaker[AsyncSession], *, horizon: timedelta
) -> None:
    """Abandon and re-issue silent media commands, then fill any freed slot."""
    async with session_factory() as session:
        reaped = await media_preservation.reap_open_media(session, horizon=horizon)
        await session.commit()
    if reaped.abandoned:
        logger.warning(
            "Abandoned silent media commands past the horizon",
            extra={"abandoned": reaped.abandoned, "reissued": reaped.reissued},
        )


async def _sweep_captures(
    session_factory: async_sessionmaker[AsyncSession], *, horizon: timedelta
) -> None:
    async with session_factory() as session:
        reaped = await capture.reap_open_captures(session, horizon=horizon)
        if reaped.abandoned:
            await session.commit()
    if reaped.abandoned:
        logger.warning(
            "Abandoned silent capture commands past the horizon",
            extra={"abandoned": reaped.abandoned, "reissued": reaped.reissued},
        )
    # Slice B's catch-up, in its own transaction: a defect here must not roll
    # back the abandons above (CR 11).
    try:
        async with session_factory() as session:
            persisted = await persist_issuance.persist_missing_captures(session)
            if persisted:
                await session.commit()
    except Exception:
        logger.exception("Capture persist catch-up failed; capture abandons unaffected")
        return
    if persisted:
        logger.info(
            "Issued content.persist for captures still owed one",
            extra={"issued": persisted},
        )


async def _sweep_persists(
    session_factory: async_sessionmaker[AsyncSession], *, horizon: timedelta
) -> None:
    async with session_factory() as session:
        abandoned, reissued = await persist_issuance.reap_open_persists(session, horizon=horizon)
        if abandoned:
            await session.commit()
    if abandoned:
        logger.warning(
            "Abandoned silent persist commands past the horizon",
            extra={"abandoned": abandoned, "reissued": reissued},
        )


async def run(
    *,
    session_factory: async_sessionmaker[AsyncSession],
    stop_event: asyncio.Event,
    interval: float = DEFAULT_INTERVAL_SECONDS,
    horizon: timedelta = DEFAULT_REAP_HORIZON,
    media_horizon: timedelta = media_preservation.DEFAULT_REAP_HORIZON,
    error_backoff_base: float = ERROR_BACKOFF_BASE_SECONDS,
) -> None:
    """Sweep every ``interval`` seconds until ``stop_event`` is set.

    Sweeps once at startup: a process that crashed mid-outage comes back to a
    backlog of commands already past the horizon, and waiting a full period to
    notice serves nobody.
    """
    logger.info(
        "Replication reaper starting",
        extra={"interval_seconds": interval, "horizon_hours": horizon.total_seconds() / 3600},
    )
    consecutive_failures = 0
    while not stop_event.is_set():
        try:
            reaped = await sweep_once(session_factory, horizon=horizon, media_horizon=media_horizon)
            if reaped:
                logger.warning(
                    "Abandoned replication commands past the horizon",
                    extra={"reaped": reaped, "horizon_hours": horizon.total_seconds() / 3600},
                )
            consecutive_failures = 0
            delay = interval
        except asyncio.CancelledError:
            raise
        except Exception:
            consecutive_failures += 1
            logger.exception(
                "Replication reaper sweep failed; backing off",
                extra={"consecutive_failures": consecutive_failures},
            )
            delay = error_backoff_seconds(consecutive_failures, error_backoff_base)

        await asyncio.wait(
            [asyncio.create_task(stop_event.wait())],
            timeout=delay,
            return_when=asyncio.FIRST_COMPLETED,
        )
