"""Issue ``content.persist`` for an observed revision (archiver#276, replicator#114).

A persist asks Replicator to copy a revision's raw bytes out of its seven-day
temp store into its permanent, content-addressed one. Once ``blob_persisted``
comes back (``persist_writeback``), replication publishes from the permanent
URI with no expiry, so a revision missed inside the temp window is no longer
lost for good. The normative obligations are Replicator's
``content-persist-issuer-contract.md`` (P1-P5).

**Off unless switched on.** ``ARCHIVER_PERSIST_ISSUANCE`` gates issuance and the
reaper's re-issue. The go-live order is broker, then Replicator's
``REPLICATOR_PERSIST_ENABLED``, then Archiver (broker#64): Replicator creates
``replicator.persist`` at ``$``, so a command sent before that group existed is
never delivered. A switch lets the code ship on its own schedule.

**When a command is issued** (decision 3):

- on a new revision (P1: issue on receipt, inside the temp window), and
- on a re-observation that refreshed the blob reference, while the revision is
  unpersisted and no command for its bytes is open. This is the retry path
  after any terminal ``persist_failed`` or a lost command. Every refusal token
  gets the same answer, so ``reason`` stays opaque (P3): ``blob_expired`` and
  ``source_corrupt`` need a fresh fetch, which only Watcher makes (#142) and
  which arrives as exactly such a re-observation; ``store_refused`` needs the
  operator, after which the next re-observation re-issues.

**One open command per digest.** The stored object belongs to the digest, and a
success stamps ``persisted_at`` on every revision carrying it, so a second open
command for identical bytes buys nothing. **Bytes already kept are adopted, not
re-sent:** a revision whose digest another revision has persisted takes that
``persisted_at`` and issues nothing.

**The pair is sent as recorded (P4).** ``blob_fingerprint`` and
``content_cache_uri`` come from the same observation (decision 2, enforced in
``source_revision._refresh_cache_reference``); the URI is never rebuilt.

**The reaper re-issues (P3).** A store 5xx is retried by Replicator with no fact
at all, so silence means "still trying" or "lost". Unlike ``replicate`` - whose
reaper only abandons, because a re-issue can write a second artefact into a
store nothing may delete from - a duplicate persist is a no-op success on a
content-addressed key, so re-issuing is safe. It is capped per digest.

**Captures persist too** (archiver#380 slice B, Replicator's capture contract
C3). A stored viewport capture lives in the same temp store, so keeping it is a
``content.persist`` with the ``capture_stored`` fact's ``content_fingerprint``,
``blob_uri`` and ``media_type`` verbatim, issued when the fact is applied
(``issue_capture_persist``) under the same switch and the same one-open-per-digest
rule. A capture has no re-observation to re-arm it, so the reaper's timer runs a
catch-up instead (``persist_missing_captures``): a stored, unpersisted, unexpired
capture with no open persist for its digest gets one, up to ``1 + MAX_REISSUES``
commands per digest. That one rule covers a lost or failed persist, a capture
stored while issuance was off, and every capture stored before slice B. It
re-issues after *any* terminal ``persist_failed``, including ``invalid_source``
that a retry cannot fix: ``reason`` is opaque (P3), and the cap bounds the waste
at ``MAX_REISSUES`` commands per digest (archiver#380 CR 15).
``reap_open_persists`` abandons a silent capture persist like any other and finds
no revision to re-issue from; the catch-up re-issues it from the capture's own
``blob_uri``.

Nothing here commits: rows are added to the caller's session, so "revision
recorded" and "persist requested" land in one transaction, through the outbox.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

from co_core.pure.adapters.bus.streams import CONTENT_PERSIST
from co_core.pure.models.changes import ContentPersistCommandEmit
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.logging import get_logger
from src.core.models import CaptureCommand, ChangesOutboxRow, PersistCommand, SourceRevision
from src.core.replication.permanent_store import (
    in_captures_store,
    stored_in_captures_bucket,
    stored_outside_captures_bucket,
)
from src.core.services.persist_writeback import STATE_ABANDONED, STATE_REQUESTED

# capture.STATE_STORED, spelled here: capture.py imports this module.
CAPTURE_STORED = "stored"

logger = get_logger(__name__)

ISSUANCE_ENV = "ARCHIVER_PERSIST_ISSUANCE"
_TRUTHY = frozenset({"1", "true", "yes", "on"})

# Matches replication_issuance.DEFAULT_MEDIA_TYPE: Replicator stores the type as
# object metadata on the first write and cannot recover it from bytes.
DEFAULT_MEDIA_TYPE = "application/octet-stream"

# The reaper's local reason, replication's token for the same observation.
REASON_NO_FACT = "no_fact_before_horizon"

# How long a command may stay open before the reaper calls it silent. A persist
# is a single same-cloud copy, normally seconds; the margin covers Replicator
# retrying a store 5xx. Six hours leaves a temp blob (>= 7 days) many retries.
DEFAULT_REAP_HORIZON = timedelta(hours=6)

# Re-issues per digest after the original. Past it, the digest stays abandoned
# until a re-observation re-arms it: something is wrong that retrying on a
# timer will not fix, and the WARNING says so.
MAX_REISSUES = 3

# The capture catch-up's cap WARNING fires only when the digest's newest command
# closed within this window, so it is logged on the sweep after the last attempt
# closes rather than on every sweep until expiry (CR 12). Matches the reaper's
# default interval; a later sweep logs at DEBUG.
CAP_WARN_WINDOW = timedelta(minutes=15)


def issuance_enabled(raw: str | None = None) -> bool:
    """Whether ``ARCHIVER_PERSIST_ISSUANCE`` switches issuance on.

    Read per call rather than at import, so a test can set it per case. A
    running service sees a change on its next restart.
    """
    value = os.environ.get(ISSUANCE_ENV) if raw is None else raw
    return (value or "").strip().lower() in _TRUTHY


def is_persistable(revision: SourceRevision) -> bool:
    """Whether a persist could be issued for these bytes: a digest, a blob, not yet kept."""
    return (
        revision.blob_fingerprint is not None
        and bool(revision.content_cache_uri)
        and revision.persisted_at is None
    )


async def _adopt_known_persist(session: AsyncSession, revision: SourceRevision) -> bool:
    """Stamp ``persisted_at`` from another revision with these bytes, if one has it.

    ``persisted_at`` is the minimum ``occurred_at`` over every ``blob_persisted``
    fact for the digest, and ``persist_writeback`` writes that minimum onto every
    revision carrying the digest when the fact lands. A revision arriving later
    with the same bytes missed that write; the existing minimum is the same
    answer, so it is adopted and no round trip is spent. Not gated by the
    switch: it records what is known, and issues nothing (CR 11). A capture with
    the same bytes counts too, if it is in the revisions' store: the digest owns
    the object within a store (archiver#380 CR 14, D4).
    """
    known = await _known_persisted_at(session, revision.blob_fingerprint, captures_store=False)
    if known is None:
        return False
    revision.persisted_at = known
    logger.info(
        "Bytes already kept; adopting the digest's persisted_at",
        extra={
            "source_revision_id": str(revision.source_revision_id),
            "content_fingerprint": revision.blob_fingerprint,
            "persisted_at": known.isoformat(),
        },
    )
    return True


async def _open_command_for(
    session: AsyncSession, digest: str, *, captures_store: bool = False
) -> bool:
    """Whether a persist of ``digest`` into the same store is still open (#380 D4)."""
    result = await session.execute(
        select(PersistCommand.command_id)
        .where(
            PersistCommand.content_fingerprint == digest,
            PersistCommand.state == STATE_REQUESTED,
            PersistCommand.closed_at.is_(None),
            _store_filter(PersistCommand.blob_uri, captures_store),
        )
        .limit(1)
    )
    return result.first() is not None


def _store_filter(column, captures_store: bool):
    """Rows whose ``column`` URI is in the captures bucket, or in the revisions' store."""
    return (
        stored_in_captures_bucket(column)
        if captures_store
        else stored_outside_captures_bucket(column)
    )


async def issue_persist(session: AsyncSession, revision: SourceRevision) -> PersistCommand | None:
    """Enqueue one persist for ``revision``'s bytes, or ``None`` when not warranted.

    ``None`` covers: no digest or no blob reference, already persisted, bytes
    already kept (adopted, see ``_adopt_known_persist``), switched off, or a
    command for these bytes already open. Does not commit.
    """
    if not is_persistable(revision):
        return None
    if await _adopt_known_persist(session, revision):
        return None
    if not issuance_enabled():
        return None
    digest = revision.blob_fingerprint
    if await _open_command_for(session, digest):
        logger.debug(
            "A persist for these bytes is already open; not issuing another",
            extra={
                "source_revision_id": str(revision.source_revision_id),
                "content_fingerprint": digest,
            },
        )
        return None

    command_id = str(ULID())
    media_type = revision.source_media_type or DEFAULT_MEDIA_TYPE
    try:
        emit = ContentPersistCommandEmit(
            occurred_at=datetime.now(UTC),
            command_id=command_id,
            content_fingerprint=digest,
            blob_uri=revision.content_cache_uri,
            media_type=media_type,
        )
    except ValidationError as e:
        # The consumer validated the digest on ingest, so this is unreachable
        # today. Logged and skipped rather than raised: it runs inside the
        # content.revisions transaction, and a persist must not cost the revision.
        logger.error(
            "Revision does not produce a valid content.persist command; not issuing",
            extra={"source_revision_id": str(revision.source_revision_id), "error": str(e)},
        )
        return None

    command = PersistCommand(
        command_id=command_id,
        source_revision_id=revision.source_revision_id,
        content_fingerprint=digest,
        blob_uri=revision.content_cache_uri,
        media_type=media_type,
        state=STATE_REQUESTED,
    )
    session.add(command)
    session.add(ChangesOutboxRow(topic=CONTENT_PERSIST, payload=emit.model_dump(mode="json")))
    logger.info(
        "Persist requested",
        extra={
            "command_id": command_id,
            "source_revision_id": str(revision.source_revision_id),
            "content_fingerprint": digest,
        },
    )
    return command


async def revision_store_commands(session: AsyncSession, digest: str) -> list[PersistCommand]:
    """Every persist of ``digest`` into the revisions' store, newest first (archiver#299).

    The rows the reaper judges and counts for a revision's bytes: keyed on the
    digest, because a re-issue may come from another carrier
    (``_freshest_carrier``), and outside the captures bucket (#380 D4). Read-only.
    """
    return (await revision_store_commands_by_digest(session, [digest])).get(digest, [])


async def revision_store_commands_by_digest(
    session: AsyncSession, digests: Iterable[str]
) -> dict[str, list[PersistCommand]]:
    """``revision_store_commands`` for many digests in one read (archiver#652).

    Each digest that has rows maps to them, newest first; one with none is
    absent. No digests, no read. Revision History's Persisted column calls it
    once for every listed revision.
    """
    wanted = sorted(set(digests))
    if not wanted:
        return {}
    by_digest: dict[str, list[PersistCommand]] = {}
    for command in (
        await session.execute(
            select(PersistCommand)
            .where(
                PersistCommand.content_fingerprint.in_(wanted),
                _store_filter(PersistCommand.blob_uri, captures_store=False),
            )
            .order_by(PersistCommand.issued_at.desc(), PersistCommand.command_id.desc())
        )
    ).scalars():
        by_digest.setdefault(command.content_fingerprint, []).append(command)
    return by_digest


async def reap_open_persists(
    session: AsyncSession, *, horizon: timedelta = DEFAULT_REAP_HORIZON
) -> tuple[int, int]:
    """Abandon silent commands and re-issue for their bytes. Returns ``(abandoned, reissued)``.

    Re-issues once per **digest**, not per occasioning revision: decision 2 may
    have moved that revision to new bytes (which then got a command of their
    own), while other revisions still carry the abandoned digest. The re-issue
    comes from an eligible revision carrying it, the one with the latest
    horizon, so the freshest temp blob is read. Only while switched on, no other
    command for the digest is open, and the digest has been abandoned no more
    than ``MAX_REISSUES`` times - all within the revisions' store: a silent
    persist from the captures bucket is abandoned here and re-issued by
    ``persist_missing_captures`` (#380 D4). Does not commit.
    """
    cutoff = datetime.now(UTC) - horizon
    stale = list(
        (
            await session.execute(
                select(PersistCommand)
                .where(
                    PersistCommand.state == STATE_REQUESTED,
                    PersistCommand.closed_at.is_(None),
                    PersistCommand.issued_at <= cutoff,
                )
                .order_by(PersistCommand.issued_at, PersistCommand.command_id)
                # A row the consumer is writing is skipped this tick and judged
                # on its committed state next tick; a plain read would wait,
                # then overwrite a fresh ``persisted`` with ``abandoned`` and
                # re-issue its digest (#496, as #380 CR 1 for captures).
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for command in stale:
        command.state = STATE_ABANDONED
        command.reason = REASON_NO_FACT
        command.closed_at = now
        logger.warning(
            "Persist command produced no fact before the horizon; abandoning",
            extra={
                "command_id": command.command_id,
                "content_fingerprint": command.content_fingerprint,
                "issued_at": command.issued_at.isoformat(),
                "horizon_hours": horizon.total_seconds() / 3600,
            },
        )
    await session.flush()

    reissued = 0
    if not issuance_enabled():
        return len(stale), reissued
    seen: set[str] = set()
    for command in stale:
        digest = command.content_fingerprint
        # Only into the revisions' store (#380 D4): a persist from the captures
        # bucket is the capture catch-up's to re-issue, from that bucket.
        if digest in seen or in_captures_store(command.blob_uri):
            continue
        seen.add(digest)
        abandoned = (
            await session.execute(
                select(func.count())
                .select_from(PersistCommand)
                .where(
                    PersistCommand.content_fingerprint == digest,
                    PersistCommand.state == STATE_ABANDONED,
                    _store_filter(PersistCommand.blob_uri, captures_store=False),
                )
            )
        ).scalar_one()
        if abandoned > MAX_REISSUES:
            logger.warning(
                "Persist re-issue cap reached; leaving the digest to a re-observation",
                extra={
                    "content_fingerprint": digest,
                    "abandoned": abandoned,
                    "max_reissues": MAX_REISSUES,
                },
            )
            continue
        revision = await _freshest_carrier(session, digest)
        if revision is not None and await issue_persist(session, revision) is not None:
            reissued += 1
    return len(stale), reissued


async def _freshest_carrier(session: AsyncSession, digest: str) -> SourceRevision | None:
    """An unpersisted revision still carrying ``digest``, latest horizon first.

    A NULL horizon (unknown) sorts last: a known live blob beats a guess.
    """
    result = await session.execute(
        select(SourceRevision)
        .where(
            SourceRevision.blob_fingerprint == digest,
            SourceRevision.persisted_at.is_(None),
            SourceRevision.content_cache_uri.is_not(None),
        )
        .order_by(
            SourceRevision.content_cache_expires_at.desc().nulls_last(),
            SourceRevision.source_revision_id.desc(),
        )
        .limit(1)
    )
    return result.scalar_one_or_none()


def _capture_eligible(capture: CaptureCommand, now: datetime) -> bool:
    return (
        capture.state == CAPTURE_STORED
        and capture.content_fingerprint is not None
        and bool(capture.blob_uri)
        and capture.persisted_at is None
        and (capture.blob_expires_at is None or capture.blob_expires_at > now)
    )


async def _known_persisted_at(
    session: AsyncSession, digest: str, *, captures_store: bool
) -> datetime | None:
    """The digest's persisted_at minimum within one store (#380 D4).

    The captures bucket holds captures only; the revisions' store holds the
    revisions and the captures stored before the split.
    """
    queries = [
        select(func.min(CaptureCommand.persisted_at)).where(
            CaptureCommand.content_fingerprint == digest,
            _store_filter(CaptureCommand.blob_uri, captures_store),
        )
    ]
    if not captures_store:
        queries.append(
            select(func.min(SourceRevision.persisted_at)).where(
                SourceRevision.blob_fingerprint == digest
            )
        )
    known = [value for query in queries if (value := (await session.execute(query)).scalar_one())]
    return min(known) if known else None


async def issue_capture_persist(
    session: AsyncSession, capture: CaptureCommand
) -> PersistCommand | None:
    """Enqueue one persist for a stored capture's image (C3), or ``None``.

    ``None`` covers: not stored, no digest or URI, already persisted, past
    ``blob_expires_at``, bytes already kept (adopted), switched off, or a command
    for these bytes already open. Does not commit.
    """
    now = datetime.now(UTC)
    if not _capture_eligible(capture, now):
        return None
    digest = capture.content_fingerprint
    own_bucket = in_captures_store(capture.blob_uri)
    known = await _known_persisted_at(session, digest, captures_store=own_bucket)
    if known is not None:
        capture.persisted_at = known
        logger.info(
            "Capture bytes already kept; adopting the digest's persisted_at",
            extra={"capture_command_id": capture.command_id, "content_fingerprint": digest},
        )
        return None
    if not issuance_enabled() or await _open_command_for(
        session, digest, captures_store=own_bucket
    ):
        return None

    command_id = str(ULID())
    try:
        emit = ContentPersistCommandEmit(
            occurred_at=now,
            command_id=command_id,
            content_fingerprint=digest,
            blob_uri=capture.blob_uri,
            media_type=capture.media_type or DEFAULT_MEDIA_TYPE,
        )
    except ValidationError as e:
        # A malformed digest on capture_stored; logged and skipped, so a persist
        # never costs the transaction that recorded the capture.
        logger.error(
            "Capture does not produce a valid content.persist command; not issuing",
            extra={"capture_command_id": capture.command_id, "error": str(e)},
        )
        return None

    command = PersistCommand(
        command_id=command_id,
        capture_command_id=capture.command_id,
        content_fingerprint=digest,
        blob_uri=capture.blob_uri,
        media_type=emit.media_type,
        state=STATE_REQUESTED,
    )
    session.add(command)
    session.add(ChangesOutboxRow(topic=CONTENT_PERSIST, payload=emit.model_dump(mode="json")))
    await session.flush()
    logger.info(
        "Capture persist requested",
        extra={
            "command_id": command_id,
            "capture_command_id": capture.command_id,
            "content_fingerprint": digest,
        },
    )
    return command


async def persist_missing_captures(session: AsyncSession) -> int:
    """The capture catch-up: issue for every stored capture still owed a persist.

    Once per digest, while switched on, at most ``1 + MAX_REISSUES`` commands per
    digest over its life. Returns how many were issued. Does not commit.
    """
    if not issuance_enabled():
        return 0
    now = datetime.now(UTC)
    owed = list(
        (
            await session.execute(
                select(CaptureCommand)
                .where(
                    CaptureCommand.state == CAPTURE_STORED,
                    CaptureCommand.persisted_at.is_(None),
                    CaptureCommand.content_fingerprint.is_not(None),
                    CaptureCommand.blob_uri.is_not(None),
                    (CaptureCommand.blob_expires_at.is_(None))
                    | (CaptureCommand.blob_expires_at > now),
                )
                .order_by(CaptureCommand.captured_at, CaptureCommand.command_id)
            )
        )
        .scalars()
        .all()
    )
    issued = 0
    # Per digest *and store* (#380 D4): a static page re-captured after the split
    # can render the very same PNG, which is then owed a copy in the new bucket.
    seen: set[tuple[str, bool]] = set()
    for capture in owed:
        digest = capture.content_fingerprint
        store = in_captures_store(capture.blob_uri)
        if (digest, store) in seen:
            continue
        seen.add((digest, store))
        sent = await _count_commands_for(session, digest, captures_store=store)
        if sent > MAX_REISSUES:
            last_closed = await _last_closed_for(session, digest, captures_store=store)
            fresh = last_closed is not None and now - last_closed <= CAP_WARN_WINDOW
            logger.log(
                logging.WARNING if fresh else logging.DEBUG,
                "Capture persist cap reached; the capture expires with the temp store",
                extra={
                    "capture_command_id": capture.command_id,
                    "content_fingerprint": digest,
                    "commands": sent,
                    "blob_expires_at": capture.blob_expires_at.isoformat()
                    if capture.blob_expires_at
                    else None,
                },
            )
            continue
        if await issue_capture_persist(session, capture) is not None:
            issued += 1
    return issued


async def _count_commands_for(session: AsyncSession, digest: str, *, captures_store: bool) -> int:
    return (
        await session.execute(
            select(func.count())
            .select_from(PersistCommand)
            .where(
                PersistCommand.content_fingerprint == digest,
                _store_filter(PersistCommand.blob_uri, captures_store),
            )
        )
    ).scalar_one()


async def _last_closed_for(
    session: AsyncSession, digest: str, *, captures_store: bool
) -> datetime | None:
    return (
        await session.execute(
            select(func.max(PersistCommand.closed_at)).where(
                PersistCommand.content_fingerprint == digest,
                _store_filter(PersistCommand.blob_uri, captures_store),
            )
        )
    ).scalar_one()
