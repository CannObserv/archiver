"""Retrievals: keep the bytes of every registered item, watched or not (archiver#714 slice B).

Registering an item asks for one fetch of its active source. That ask is a
``retrievals`` row, and it is separate from watching: ``watch_active`` only says
whether Watcher checks on a schedule. Design:
``docs/plans/2026-12-22-714-item-retrieval-design.md`` (D3).

**What queues a row.** An item's active source becoming fetchable for the first
time: a new binding, or ``[]`` specs becoming real ones. Both are asked for inside
the one tool that does it (``bind_info_source``, ``update_info_source_specs``), so
no path can forget. A spec edit alone queues nothing. A caller can also ask
(:func:`request_retrieval`, the API), and ``refresh`` asks past a kept answer. An ask
is answered by the source's newest kept file, whoever fetched it, through a row that is
``kept`` from the start if the item has none for it; else by the item's unfinished
retrieval of that source. Neither fetches.

**What sends it** (:func:`dispatch`). One ``info.watch-check`` command, the one an
operator's Check now sends, under the same one-open-command-per-item rule. At most
``ARCHIVER_RETRIEVAL_MAX_OPEN`` are open, and at most ``ARCHIVER_RETRIEVAL_MAX_PER_HOST``
on one host, so a dead host can't hold every slot. Oldest first, under an advisory
lock. A row waits, taking no slot, while:

- **Watcher hasn't applied the item's announcement.** The command and the
  announcement travel on different streams, and a command that overtook a swap
  would fetch the *old* URL, whose answer names the old source. Watcher's
  ``info.watch-status`` ack releases the row at once; past ``ANNOUNCE_GRACE`` it
  goes anyway;
- its host is suspended, its item archived, or its source's specs emptied;
- an operator's check of the item is open;
- a refusal set ``next_attempt_at``, or Watcher itself suspended the host.

**What answers it** (:func:`on_observation`). Any observation of that source whose
fetch was *issued* at or after the ask, read from its ``command_id``
(``fetch_discontinuity.issued_at``). Not ``captured_at``: for unchanged text Watcher
re-announces the old revision with its original one. So a scheduled check that gets
there first answers it, and a revision posted over HTTP, which names no fetch,
doesn't. Two hosts' clocks are compared, as check-now's are. ``kept`` follows when
the revision's bytes are persisted (:func:`on_persisted`).

**A failure is a level** on ``info.watch-status`` (:func:`on_status`): ``error``, with
an attempt after the command was sent. That attempt can belong to a scheduled fetch
that was already open, so a fetch issued before the row closed still answers it. A
later one doesn't: the caller has been told, and asks again.

**A refusal** (:func:`on_rejection`): ``fetch_open`` and ``unknown_item`` pass, so the row
is queued again, up to ``MAX_REQUEUES`` times, spaced to outlast the two hours
Watcher spends re-issuing a silent fetch. ``domain_suspended`` is Watcher's own
break-glass, which Archiver can't see: it holds every row on the host for
``HOST_HOLD``. Anything else fails the row.

**Off unless switched on.** ``ARCHIVER_RETRIEVAL_ISSUANCE``, set only in
``deploy/archiver.service``. Off, rows queue and scheduled checks still answer them.

**A defect here never costs the fact.** Every ``on_*`` runs inside a transaction
that records something else (a revision, a persist, a status, a rejection), so each
is contained in a savepoint: an error is logged and that write stands. The dispatch
that follows has its own (:func:`_fill_slots`), so failing to send the next row never
undoes the answer; the reaper sends it. The reaper also catches up a missed persist,
but not a missed answer: that row is abandoned at the horizon. A request's dispatch is
contained the same way: it sends any item's rows, so a failure may not be the caller's.
Queueing is not contained: a registration that silently kept nothing is the defect this exists to
remove.

**Locks.** Facts lock their rows in id order, then :func:`dispatch` takes the advisory
lock last and waits on nothing after it: rows and items another transaction holds
are skipped until the next pass. Queueing holds the item's lock, taken in id order
when a source backs several. The caller always commits.
"""

from __future__ import annotations

import functools
import os
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from co_core.pure.models.changes import CheckRejectedEvent, WatchStatusState
from sqlalchemy import Select, and_, func, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased
from ulid import ULID

from src.core.logging import get_logger
from src.core.models import (
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PersistCommand,
    Retrieval,
    SourceRevision,
    WatchStatus,
)
from src.core.services.fetch_discontinuity import issued_at as fetch_issued_at
from src.core.services.registry_announcement import (
    announceable_specs_clause,
    source_is_announceable,
    suspended_clause,
)
from src.core.services.revision_file import RevisionFile, load_revision_files
from src.core.services.watch_check import check_timeout, current_state, issue_check

logger = get_logger(__name__)

ISSUANCE_ENV = "ARCHIVER_RETRIEVAL_ISSUANCE"
"""The switch. Set only in ``deploy/archiver.service``; never in an env file."""
MAX_OPEN_ENV = "ARCHIVER_RETRIEVAL_MAX_OPEN"
MAX_PER_HOST_ENV = "ARCHIVER_RETRIEVAL_MAX_PER_HOST"
HORIZON_ENV = "ARCHIVER_RETRIEVAL_REAP_HORIZON"

DEFAULT_MAX_OPEN = 4
DEFAULT_MAX_PER_HOST = 2
# Past Watcher's own patience: it re-issues a silent fetch 3 times, 30 min apart,
# before it reports an error (about 2 h). A fetch that works takes a minute.
DEFAULT_REAP_HORIZON = timedelta(hours=3)
MIN_REAP_HORIZON = timedelta(hours=2)

ANNOUNCE_GRACE = timedelta(minutes=15)
MAX_REQUEUES = 10
_MAX_RETRY_DELAY = timedelta(minutes=20)
HOST_HOLD = timedelta(minutes=20)
# Replicator's temp store keeps a blob at least this long after its last reference.
# Used only when an observation reported no expiry of its own.
_TEMP_TTL = timedelta(days=7)

STATE_QUEUED = "queued"
STATE_REQUESTED = "requested"
STATE_RETRIEVED = "retrieved"
STATE_KEPT = "kept"
STATE_FAILED = "failed"
STATE_ABANDONED = "abandoned"
STATE_SUPERSEDED = "superseded"
OPEN_STATES = (STATE_QUEUED, STATE_REQUESTED)

REASON_NO_FACT = "no_fact_before_horizon"
REASON_BYTES_EXPIRED = "bytes_expired"
REASON_DOMAIN_SUSPENDED = "domain_suspended"
_PASSING_REFUSALS = frozenset({"fetch_open", "unknown_item"})

# pg_advisory_xact_lock's key for every write that reads the open count or the queue.
_LOCK_KEY = 714_000_001

# A command id carries its issue time cut to whole milliseconds; ``created_at`` keeps more.
_COMMAND_ID_PRECISION = timedelta(milliseconds=1)

# Queued rows one dispatch looks at. A row that can't go yet for a reason the query
# doesn't see (its item locked, a check open) must not hide the ones behind it.
_CANDIDATES = 100
_CANDIDATES_PER_HOST = 10

_TRUTHY = frozenset({"1", "true", "yes", "on"})
# Unusable settings already warned about: they are read on every dispatch.
_REPORTED: set[tuple[str, str]] = set()


def issuance_enabled(environ: Mapping[str, str] = os.environ) -> bool:
    """Whether a retrieval may be sent. Read per call, so a test flips it."""
    return (environ.get(ISSUANCE_ENV) or "").strip().lower() in _TRUTHY


def max_open(environ: Mapping[str, str] = os.environ) -> int:
    """Commands open at once; malformed or below 1 keeps the default."""
    return _setting(MAX_OPEN_ENV, environ.get(MAX_OPEN_ENV), DEFAULT_MAX_OPEN, minimum=1)


def max_per_host(environ: Mapping[str, str] = os.environ) -> int:
    """Commands open at once on one host; malformed or below 1 keeps the default."""
    return _setting(
        MAX_PER_HOST_ENV, environ.get(MAX_PER_HOST_ENV), DEFAULT_MAX_PER_HOST, minimum=1
    )


def reap_horizon(environ: Mapping[str, str] = os.environ) -> timedelta:
    """How long a sent row may stay silent (seconds); under two hours keeps the default."""
    seconds = _setting(
        HORIZON_ENV,
        environ.get(HORIZON_ENV),
        int(DEFAULT_REAP_HORIZON.total_seconds()),
        minimum=int(MIN_REAP_HORIZON.total_seconds()),
    )
    return timedelta(seconds=seconds)


def _setting(name: str, value: str | None, default: int, *, minimum: int) -> int:
    """``value`` as an integer. The caller reads it, so the env audit can name each read."""
    raw = (value or "").strip()
    if not raw:
        return default
    try:
        number = int(raw)
    except ValueError:
        number = minimum - 1
    if number >= minimum:
        return number
    if (name, raw) not in _REPORTED:
        _REPORTED.add((name, raw))
        logger.warning(
            "Ignoring an unusable retrieval setting; using the default",
            extra={"setting": name, "value": raw, "minimum": minimum, "default": default},
        )
    return default


def retry_delay(requeues: int) -> timedelta:
    """The wait after the ``requeues``-th passing refusal: 1 min, doubling, at most 20."""
    return min(timedelta(minutes=2 ** (requeues - 1)), _MAX_RETRY_DELAY)


class RetrievalRefused(Exception):
    """A request that would need a fetch nothing will make. ``code`` is the API's."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


# --- queueing ---


async def request_retrieval(
    session: AsyncSession,
    info_item_id: ULID,
    *,
    refresh: bool = False,
    environ: Mapping[str, str] = os.environ,
) -> tuple[Retrieval, bool]:
    """A caller's ask for the item's active source. Caller commits.

    Returns ``(retrieval, queued)``. ``queued`` is ``False`` when no new fetch is
    needed: :func:`queue_retrieval`'s answers, except that ``refresh`` takes only an
    open one, which is fetching anyway. An answer comes before any refusal: a file
    already kept is readable whatever has stopped fetching since.

    Raises:
        LookupError: no such item.
        RetrievalRefused: ``no_source``, ``not_extracted``, ``item_archived`` or
            ``domain_suspended``; nothing is written.
    """
    item = (
        await session.execute(
            select(InfoItem)
            .where(InfoItem.info_item_id == info_item_id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if item is None:
        raise LookupError(f"no InfoItem {info_item_id}")
    source = await _active_source(session, info_item_id)
    if source is None:
        raise RetrievalRefused("no_source", "the item has no active source to retrieve")

    answer = await _answer(session, info_item_id, source.info_source_id, refresh=refresh)
    if answer is not None:
        return answer, False
    await _refuse_unfetchable(session, item, source)

    row = Retrieval(
        info_item_id=info_item_id, info_source_id=source.info_source_id, state=STATE_QUEUED
    )
    session.add(row)
    await session.flush()
    logger.info("Retrieval queued", extra={**_ids(row), "refresh": refresh})
    await _fill_slots(session, environ=environ)
    await session.refresh(row)  # a contained failure expires what it had changed
    return row, True


async def _refuse_unfetchable(session: AsyncSession, item: InfoItem, source: InfoSource) -> None:
    """Raise :class:`RetrievalRefused` if a row queued now would only wait."""
    if not source_is_announceable(source):
        raise RetrievalRefused(
            "not_extracted",
            "the active source has no source_specs, so Watcher never fetches it; "
            "for audio or video, ask for a media preservation",
        )
    if item.archived_at is not None:
        raise RetrievalRefused("item_archived", "the item is archived: restore it to retrieve it")
    host = await session.scalar(
        select(Domain.name).where(Domain.name == source.domain_name, suspended_clause())
    )
    if host is not None:
        raise RetrievalRefused(
            "domain_suspended",
            f"{host} is paused or archived: resume the domain to retrieve from it",
        )


async def queue_retrieval(session: AsyncSession, info_item_id: ULID) -> Retrieval | None:
    """Ask for the item's active source. Queues only; :func:`dispatch` sends it.

    Returns the retrieval that answers the ask: a ``kept`` one for the source's newest
    kept file, the item's unfinished one, or a new ``queued`` one. ``None`` when there
    is nothing to fetch: no active source, or ``[]`` specs. Does not commit.
    """
    source = await _active_source(session, info_item_id)
    if not source_is_announceable(source):
        return None
    info_source_id = source.info_source_id
    answer = await _answer(session, info_item_id, info_source_id)
    if answer is not None:
        return answer

    # Both callers lock the item first. The index decides for one that does not.
    inserted = (
        await session.execute(
            pg_insert(Retrieval)
            .values(info_item_id=info_item_id, info_source_id=info_source_id, state=STATE_QUEUED)
            .on_conflict_do_nothing(
                index_elements=["info_item_id"],
                index_where=text("state IN ('queued', 'requested')"),
            )
            .returning(Retrieval)
        )
    ).scalar_one_or_none()
    if inserted is None:
        return await _answer(session, info_item_id, info_source_id)
    logger.info("Retrieval queued", extra=_ids(inserted))
    return inserted


async def _active_source(session: AsyncSession, info_item_id: ULID) -> InfoSource | None:
    return (
        await session.execute(
            select(InfoSource)
            .join(InfoItemSource, InfoItemSource.info_source_id == InfoSource.info_source_id)
            .where(
                InfoItemSource.info_item_id == info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def _answer(
    session: AsyncSession, info_item_id: ULID, info_source_id: ULID, *, refresh: bool = False
) -> Retrieval | None:
    """What answers an ask with no new fetch.

    The source's newest kept file, if it has one: the item's ``kept`` row for that
    revision, written now if a scheduled check kept it or it predates retrievals.
    Else the item's unfinished row. ``refresh`` takes only an open row.
    """
    mine = (
        select(Retrieval)
        .where(Retrieval.info_item_id == info_item_id, Retrieval.info_source_id == info_source_id)
        .order_by(Retrieval.created_at.desc(), Retrieval.retrieval_id.desc())
        .limit(1)
    )
    newest = None if refresh else await _newest_kept(session, info_source_id)
    if newest is None:
        states = OPEN_STATES if refresh else (*OPEN_STATES, STATE_RETRIEVED)
        return await session.scalar(mine.where(Retrieval.state.in_(states)))

    existing = await session.scalar(
        mine.where(Retrieval.state == STATE_KEPT, Retrieval.source_revision_id == newest)
    )
    if existing is not None:
        return existing
    now = datetime.now(UTC)
    row = Retrieval(
        info_item_id=info_item_id,
        info_source_id=info_source_id,
        state=STATE_KEPT,
        source_revision_id=newest,
        retrieved_at=now,
        closed_at=now,
    )
    session.add(row)
    await session.flush()
    return row


async def _newest_kept(session: AsyncSession, info_source_id: ULID) -> ULID | None:
    """The source's kept revision that was fetched last.

    By the blob's expiry, which every full fetch moves forward. ``captured_at`` stays
    the first capture's, so a file that changed and changed back would lose to the
    version in between. It decides only between revisions with no expiry.
    """
    return await session.scalar(
        select(SourceRevision.source_revision_id)
        .where(
            SourceRevision.info_source_id == info_source_id,
            SourceRevision.blob_fingerprint.is_not(None),
            SourceRevision.persisted_at.is_not(None),
        )
        .order_by(
            SourceRevision.content_cache_expires_at.desc().nulls_last(),
            SourceRevision.captured_at.desc(),
            SourceRevision.source_revision_id.desc(),
        )
        .limit(1)
    )


async def queue_for_source(session: AsyncSession, info_source_id: ULID) -> int:
    """:func:`queue_retrieval` for every item the source actively backs; how many asked.

    Locks the items first, in id order. A swap holds its item's lock and queues too:
    unlocked, the two deadlock on ``uq_retrievals_open``, or leave a row open for the
    source the item just left. Each item's active source is read under the lock.
    """
    item_ids = (
        await session.execute(
            select(InfoItem.info_item_id)
            .join(InfoItemSource, InfoItemSource.info_item_id == InfoItem.info_item_id)
            .where(
                InfoItemSource.info_source_id == info_source_id,
                InfoItemSource.deactivated_at.is_(None),
            )
            .order_by(InfoItem.info_item_id)
            .with_for_update(of=InfoItem, key_share=True)
        )
    ).scalars()
    asked = 0
    for info_item_id in list(item_ids):
        if await queue_retrieval(session, info_item_id) is not None:
            asked += 1
    return asked


async def supersede_open(session: AsyncSession, info_item_id: ULID) -> None:
    """Close the item's open retrieval if its source is no longer the active one.

    A ``retrieved`` row stands: its bytes arrived, and are kept whatever the item
    points at now. Does not commit.
    """
    active = select(InfoItemSource.info_source_id).where(
        InfoItemSource.info_item_id == info_item_id, InfoItemSource.deactivated_at.is_(None)
    )
    row = (
        await session.execute(
            select(Retrieval)
            .where(
                Retrieval.info_item_id == info_item_id,
                Retrieval.state.in_(OPEN_STATES),
                Retrieval.info_source_id.not_in(active),
            )
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if row is not None:
        _close(row, STATE_SUPERSEDED)
        await session.flush()


# --- reading back ---


@dataclass(frozen=True, slots=True)
class RetrievalView:
    """A retrieval and, once ``kept``, the file it kept."""

    retrieval: Retrieval
    file: RevisionFile | None


async def views(session: AsyncSession, rows: Sequence[Retrieval]) -> list[RetrievalView]:
    """Each row with its file. Read-only."""
    files = await load_revision_files(
        session,
        [r.source_revision_id for r in rows if r.state == STATE_KEPT and r.source_revision_id],
    )
    return [
        RetrievalView(r, files.get(r.source_revision_id) if r.state == STATE_KEPT else None)
        for r in rows
    ]


async def find_retrieval(
    session: AsyncSession, info_item_id: ULID, retrieval_id: ULID
) -> Retrieval | None:
    """The item's retrieval ``retrieval_id``, or ``None`` (absent or another item's)."""
    row = await session.get(Retrieval, retrieval_id)
    return row if row is not None and row.info_item_id == info_item_id else None


async def list_retrievals(
    session: AsyncSession, info_item_id: ULID, *, limit: int, offset: int
) -> tuple[list[Retrieval], bool]:
    """One page of the item's retrievals, newest first, and whether more follow.

    Raises:
        LookupError: no such item.
    """
    if await session.get(InfoItem, info_item_id) is None:
        raise LookupError(f"no InfoItem {info_item_id}")
    rows = list(
        (
            await session.execute(
                select(Retrieval)
                .where(Retrieval.info_item_id == info_item_id)
                .order_by(Retrieval.created_at.desc(), Retrieval.retrieval_id.desc())
                .offset(offset)
                .limit(limit + 1)
            )
        ).scalars()
    )
    return rows[:limit], len(rows) > limit


async def latest_for_source(
    session: AsyncSession, info_item_id: ULID, info_source_id: ULID
) -> tuple[Retrieval | None, int]:
    """The item's newest retrieval of one source, and how many it has. Read-only."""
    row = (
        await session.execute(
            select(Retrieval, func.count().over())
            .where(
                Retrieval.info_item_id == info_item_id,
                Retrieval.info_source_id == info_source_id,
            )
            .order_by(Retrieval.created_at.desc(), Retrieval.retrieval_id.desc())
            .limit(1)
        )
    ).first()
    return (row[0], row[1]) if row is not None else (None, 0)


# --- dispatch ---


async def dispatch(
    session: AsyncSession, *, environ: Mapping[str, str] = os.environ
) -> list[Retrieval]:
    """Send the oldest queued rows into free slots. Caller commits.

    Returns the rows sent; none while the switch is off.
    """
    if not issuance_enabled(environ):
        return []
    await session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))
    open_by_host = await _open_by_host(session)
    slots = max_open(environ) - sum(open_by_host.values())
    if slots <= 0:
        return []
    now = datetime.now(UTC)
    per_host = max_per_host(environ)
    sent: list[Retrieval] = []
    for retrieval_id, host in (await session.execute(_ready_query(now))).tuples().all():
        if len(sent) == slots:
            break
        if open_by_host.get(host, 0) >= per_host:
            continue
        row = await _send(session, retrieval_id, now=now, environ=environ)
        if row is not None:
            open_by_host[host] = open_by_host.get(host, 0) + 1
            sent.append(row)
    return sent


async def _open_by_host(session: AsyncSession) -> dict[str | None, int]:
    """Sent and unanswered rows per host: what the two limits count."""
    rows = await session.execute(
        select(InfoSource.domain_name, func.count())
        .select_from(Retrieval)
        .join(InfoSource, InfoSource.info_source_id == Retrieval.info_source_id)
        .where(Retrieval.state == STATE_REQUESTED)
        .group_by(InfoSource.domain_name)
    )
    return dict(rows.tuples().all())


def _ready_query(now: datetime) -> Select:
    """Queued rows nothing holds, oldest first, with their host (the module docstring's list)."""
    held, held_source = aliased(Retrieval), aliased(InfoSource)
    refused_hosts = (
        select(held_source.domain_name)
        .join(held, held.info_source_id == held_source.info_source_id)
        .where(
            held.state == STATE_QUEUED,
            held.reason == REASON_DOMAIN_SUSPENDED,
            held.next_attempt_at > now,
            held_source.domain_name == InfoSource.domain_name,
        )
    )
    ready = (
        select(
            Retrieval.retrieval_id,
            Retrieval.created_at,
            InfoSource.domain_name.label("host"),
            func.row_number()
            .over(
                partition_by=InfoSource.domain_name,
                order_by=(Retrieval.created_at, Retrieval.retrieval_id),
            )
            .label("place"),
        )
        .join(InfoSource, InfoSource.info_source_id == Retrieval.info_source_id)
        .join(InfoItem, InfoItem.info_item_id == Retrieval.info_item_id)
        .outerjoin(Domain, Domain.name == InfoSource.domain_name)
        .outerjoin(WatchStatus, WatchStatus.info_item_id == Retrieval.info_item_id)
        .where(
            Retrieval.state == STATE_QUEUED,
            or_(Retrieval.next_attempt_at.is_(None), Retrieval.next_attempt_at <= now),
            ~suspended_clause(),
            ~refused_hosts.exists(),
            InfoItem.archived_at.is_(None),
            announceable_specs_clause(),
            or_(
                WatchStatus.applied_generation >= InfoItem.announcement_generation,
                InfoItem.announced_at <= now - ANNOUNCE_GRACE,
            ),
        )
        .subquery()
    )
    return (
        select(ready.c.retrieval_id, ready.c.host)
        .where(ready.c.place <= _CANDIDATES_PER_HOST)
        .order_by(ready.c.created_at, ready.c.retrieval_id)
        .limit(_CANDIDATES)
    )


async def _send(
    session: AsyncSession, retrieval_id: ULID, *, now: datetime, environ: Mapping[str, str]
) -> Retrieval | None:
    """Send one row, or ``None`` if it can't go now: it stays queued for the next pass."""
    row = (
        await session.execute(
            select(Retrieval)
            .where(Retrieval.retrieval_id == retrieval_id, Retrieval.state == STATE_QUEUED)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if row is None:
        return None
    # Check-now's lock on the item, so a click and a dispatch can't both find it free.
    item = (
        await session.execute(
            select(InfoItem.info_item_id)
            .where(InfoItem.info_item_id == row.info_item_id)
            .with_for_update(skip_locked=True, key_share=True)
        )
    ).scalar_one_or_none()
    if item is None:
        return None
    check = await current_state(session, row.info_item_id, now=now, timeout=check_timeout(environ))
    if check is not None and check.open:
        return None

    command = issue_check(session, row.info_item_id, requested_by=None, now=now)
    await session.flush()  # the command row, before the row that references it
    row.state = STATE_REQUESTED
    row.command_id = command.command_id
    row.issued_at = now
    row.next_attempt_at = None
    row.reason = None
    row.detail = None
    await session.flush()
    logger.info(
        "Retrieval sent",
        extra={**_ids(row), "command_id": command.command_id, "requeues": row.requeues},
    )
    return row


# --- the facts ---


def _contained[**P](
    handler: Callable[P, Awaitable[None]],
) -> Callable[P, Awaitable[None]]:
    """Run ``handler`` in a savepoint; log a failure and let the caller's write stand."""

    @functools.wraps(handler)
    async def wrapper(*args: P.args, **kwargs: P.kwargs) -> None:
        session: AsyncSession = args[0]
        # The caller's own pending writes fail here, as themselves, not inside ours.
        await session.flush()
        try:
            async with session.begin_nested():
                await handler(*args, **kwargs)
        except Exception:  # noqa: BLE001 - any defect is logged; the caller's write stands
            logger.exception("Retrieval bookkeeping failed", extra={"handler": handler.__name__})

    return wrapper


@_contained
async def _fill_slots(session: AsyncSession, *, environ: Mapping[str, str] = os.environ) -> None:
    """:func:`dispatch` after a fact or a request, contained apart from what that wrote."""
    await dispatch(session, environ=environ)


@_contained
async def on_observation(
    session: AsyncSession,
    revision: SourceRevision,
    *,
    command_id: str | None,
    captured_at: datetime,
) -> None:
    """Answer the retrievals this observation's fetch came after. Does not commit.

    ``command_id`` is the observation's own, not the revision row's: an unchanged
    re-observation returns the row the first one wrote.
    """
    if command_id is None:
        return
    fetched_at = fetch_issued_at(command_id, captured_at=captured_at)
    rows = await _locked(
        session,
        select(Retrieval).where(
            Retrieval.info_source_id == revision.info_source_id,
            Retrieval.created_at < fetched_at + _COMMAND_ID_PRECISION,
            or_(
                Retrieval.state.in_(OPEN_STATES),
                and_(
                    Retrieval.state.in_([STATE_FAILED, STATE_ABANDONED]),
                    Retrieval.closed_at >= fetched_at,
                ),
            ),
        ),
    )
    if not rows:
        return
    now = datetime.now(UTC)
    freed = False
    for row in rows:
        freed = freed or row.state == STATE_REQUESTED
        row.state = STATE_RETRIEVED
        row.source_revision_id = revision.source_revision_id
        row.retrieved_at = now
        row.closed_at = None
        row.next_attempt_at = None
        row.reason = None
        row.detail = None
        row.http_status = None
        logger.info(
            "Retrieval answered",
            extra={**_ids(row), "source_revision_id": str(revision.source_revision_id)},
        )
        if revision.persisted_at is not None:
            _close(row, STATE_KEPT)
    await session.flush()
    if freed:
        await _fill_slots(session)


@_contained
async def on_persisted(session: AsyncSession, digest: str) -> None:
    """Mark ``kept`` every retrieval whose revision's bytes are ``digest``. Does not commit."""
    rows = await _locked(
        session,
        select(Retrieval).where(
            Retrieval.state == STATE_RETRIEVED,
            Retrieval.source_revision_id.in_(
                select(SourceRevision.source_revision_id).where(
                    SourceRevision.blob_fingerprint == digest,
                    SourceRevision.persisted_at.is_not(None),
                )
            ),
        ),
    )
    for row in rows:
        _close(row, STATE_KEPT)
    await session.flush()


@_contained
async def on_status(
    session: AsyncSession, info_item_id: ULID, state: WatchStatusState, *, newly_applied: bool
) -> None:
    """Fail a sent row on an error after its command; release a queued one on an ack.

    Only ``error`` fails: ``unknown`` is an item not yet checked. ``newly_applied`` says
    the frame acknowledges a newer announcement than the last one did; without it the
    hourly full set would run a dispatch per item. Does not commit.
    """
    [row] = await _locked(
        session,
        select(Retrieval).where(
            Retrieval.info_item_id == info_item_id, Retrieval.state.in_(OPEN_STATES)
        ),
    ) or [None]
    if row is None:
        return
    if row.state == STATE_QUEUED:
        if newly_applied:
            await _fill_slots(session)
        return
    if (
        state.health != "error"
        or state.last_attempt_at is None
        or state.last_attempt_at <= row.issued_at
    ):
        return
    row.http_status = state.health_status_code
    _fail(row, state.health_reason or "error")
    await session.flush()
    await _fill_slots(session)


@_contained
async def on_rejection(session: AsyncSession, fact: CheckRejectedEvent) -> None:
    """Requeue, hold or fail the retrieval whose command Watcher refused. Does not commit.

    A command that isn't a retrieval's (an operator's click) matches nothing.
    """
    [row] = await _locked(
        session,
        select(Retrieval).where(
            Retrieval.command_id == fact.command_id, Retrieval.state == STATE_REQUESTED
        ),
    ) or [None]
    if row is None:
        return
    now = datetime.now(UTC)
    if fact.reason == REASON_DOMAIN_SUSPENDED:
        _requeue(row, fact.reason, until=now + HOST_HOLD)
    elif fact.reason not in _PASSING_REFUSALS:
        _fail(row, fact.reason)
    elif row.requeues >= MAX_REQUEUES:
        _fail(row, fact.reason, detail=f"still refused after {MAX_REQUEUES} retries")
    else:
        row.requeues += 1
        _requeue(row, fact.reason, until=now + retry_delay(row.requeues))
    await session.flush()
    await _fill_slots(session)


# --- the reaper ---


async def reap_open_retrievals(
    session: AsyncSession, *, environ: Mapping[str, str] = os.environ
) -> int:
    """Abandon silent rows, settle answered ones no fact closed, then dispatch.

    Returns how many were abandoned. A ``queued`` row is never abandoned: it waits
    for a slot, a host or the switch. Rows another transaction holds are left for
    the next tick. Does not commit.
    """
    now = datetime.now(UTC)
    horizon = reap_horizon(environ)
    silent = await _locked(
        session,
        select(Retrieval).where(
            Retrieval.state == STATE_REQUESTED, Retrieval.issued_at <= now - horizon
        ),
        skip_locked=True,
    )
    for row in silent:
        row.reason = REASON_NO_FACT
        _close(row, STATE_ABANDONED)
        logger.warning(
            "Retrieval got no answer before the horizon; abandoning",
            extra={**_ids(row), "horizon_hours": horizon.total_seconds() / 3600},
        )
    for row in await _locked(
        session, select(Retrieval).where(Retrieval.state == STATE_RETRIEVED), skip_locked=True
    ):
        await _settle(session, row, now)
    await session.flush()
    await dispatch(session, environ=environ)
    return len(silent)


async def _settle(session: AsyncSession, row: Retrieval, now: datetime) -> None:
    """Close a ``retrieved`` row whose bytes are kept, or can no longer be."""
    revision = (
        await session.get(SourceRevision, row.source_revision_id, populate_existing=True)
        if row.source_revision_id is not None
        else None
    )
    if revision is not None and revision.persisted_at is not None:
        _close(row, STATE_KEPT)
        return
    expires_at = revision.content_cache_expires_at if revision is not None else None
    if (expires_at or row.retrieved_at + _TEMP_TTL) > now:
        return
    digest = revision.blob_fingerprint if revision is not None else None
    _fail(row, REASON_BYTES_EXPIRED, detail=await _last_persist_outcome(session, digest))


async def _last_persist_outcome(session: AsyncSession, digest: str | None) -> str:
    """Why the bytes were never kept, as far as the persist commands say."""
    if digest is None:
        return "the observation named no bytes to keep"
    last = (
        await session.execute(
            select(PersistCommand.state, PersistCommand.reason)
            .where(PersistCommand.content_fingerprint == digest)
            .order_by(PersistCommand.issued_at.desc(), PersistCommand.command_id.desc())
            .limit(1)
        )
    ).one_or_none()
    if last is None:
        return "no persist was sent"
    return f"last persist: {last.state}" + (f" ({last.reason})" if last.reason else "")


# --- helpers ---


async def _locked(
    session: AsyncSession, query: Select, *, skip_locked: bool = False
) -> list[Retrieval]:
    """``query``'s rows, locked in id order and read as they stand under the lock."""
    rows = await session.execute(
        query.order_by(Retrieval.retrieval_id)
        .with_for_update(skip_locked=skip_locked)
        .execution_options(populate_existing=True)
    )
    return list(rows.scalars())


def _requeue(row: Retrieval, reason: str, *, until: datetime) -> None:
    row.state = STATE_QUEUED
    row.reason = reason
    row.next_attempt_at = until
    logger.info(
        "Retrieval refused for now; queued again",
        extra={**_ids(row), "reason": reason, "until": until.isoformat()},
    )


def _fail(row: Retrieval, reason: str, *, detail: str | None = None) -> None:
    row.reason = reason
    row.detail = detail
    _close(row, STATE_FAILED)
    logger.warning(
        "Retrieval failed",
        extra={**_ids(row), "reason": reason, "detail": detail, "http_status": row.http_status},
    )


def _close(row: Retrieval, state: str) -> None:
    row.state = state
    row.closed_at = datetime.now(UTC)
    logger.info("Retrieval closed", extra={**_ids(row), "state": state})


def _ids(row: Retrieval) -> dict[str, str]:
    return {
        "retrieval_id": str(row.retrieval_id),
        "info_item_id": str(row.info_item_id),
        "info_source_id": str(row.info_source_id),
    }
