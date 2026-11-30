"""Fetch discontinuities: the durable record, and the labels readers derive from it (archiver#567).

A render flip (#379) or a resolved user-agent change (#376 D3) moves the bytes
Replicator stores for the same URL, so the next comparison of two observations
may show Archiver's change, not the source's. Design:
``docs/plans/2026-11-30-567-discontinuity-marker-design.md``.

**Recorded at save** (D1, D6). Each producer calls
:func:`record_fetch_discontinuities` in its own transaction, after its locks
and only once the save is acknowledged: one ``fetch_discontinuities`` row per
source moved, with the :class:`Actor` (D5). The insert's foreign keys take
``FOR KEY SHARE`` on the source, user and key rows, which conflicts with
nothing a save holds.

**Labelled at read** (D2, D3); nothing is stored on a revision or a
notification.

- **A revision's position is its fetch's issue time**, the ``command_id``'s
  ULID time, else ``captured_at`` (:func:`issued_at`). ``changed_at`` is the
  save transaction's start, before Watcher can see the new settings, so a fetch
  issued before it used the old ones (up to clock skew between the hosts).
- **"First after"**: a revision whose predecessor, in position order, was
  issued before a change and which was issued at or after it
  (:func:`first_after`). The source page draws its divider below each
  change's next revision (:func:`place_changes`), the same rule.
- **A ``change_detected`` fact spans a change** that sits between its lower
  bound and its ``occurred_at`` (:func:`changes_spanning_fact`). The fact
  carries no ``command_id``, and its revision may not be ingested yet.

Every label says "may": a change always moves the raw bytes, and the extracted
text only sometimes.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from co_core.pure.models.changes import ChangeDetectedEvent
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import FetchDiscontinuityRow, SourceRevision


@dataclass(frozen=True)
class Actor:
    """Who saved a change (D5). Ids only: the read role reads them, and no email."""

    surface: str
    user_id: ULID | None = None
    key_id: ULID | None = None

    @classmethod
    def dashboard(cls, user_id: ULID | None) -> "Actor":
        """A dashboard save, by the signed-in operator."""
        return cls(surface="dashboard", user_id=user_id)

    @classmethod
    def api(cls, user_id: ULID, key_id: ULID) -> "Actor":
        """An API save: the key that called, and its owner (``ApiPrincipal``)."""
        return cls(surface="api", user_id=user_id, key_id=key_id)


@dataclass(frozen=True)
class FetchDiscontinuity:
    """One source's fetch settings moving, as a producer reports it (D6).

    ``field`` is ``render`` or ``user_agent``. For ``user_agent``, ``None`` is
    Watcher's pin. ``domain_name`` names the host whose Domain save moved it.
    """

    info_source_id: ULID
    field: str
    before: str | None
    after: str | None
    domain_name: str | None = None


async def record_fetch_discontinuities(
    session: AsyncSession, changes: Sequence[FetchDiscontinuity], actor: Actor
) -> list[FetchDiscontinuityRow]:
    """Write one row per change, in the caller's transaction; the caller commits.

    Call it after the save's locks and only once the save is acknowledged.
    The rows share one ``changed_at``, the transaction's ``now()``.
    """
    rows = [
        FetchDiscontinuityRow(
            info_source_id=change.info_source_id,
            field=change.field,
            before_value=change.before,
            after_value=change.after,
            domain_name=change.domain_name,
            surface=actor.surface,
            changed_by=actor.user_id,
            changed_by_key=actor.key_id,
        )
        for change in changes
    ]
    if rows:
        session.add_all(rows)
        await session.flush()
    return rows


# --- Position and "first after" (D2) ---------------------------------------------


def issued_at(command_id: str | None, *, captured_at: datetime) -> datetime:
    """When the revision's fetch was issued: ``command_id``'s ULID time, else ``captured_at``.

    Watcher mints ``command_id`` as a ULID at issue. co-core says only
    "issuer-assigned", so anything that isn't a ULID falls back to the capture
    time, which is wrong only for a fetch in flight across a change.
    """
    if command_id:
        try:
            return ULID.from_str(command_id).datetime
        except ValueError:
            pass
    return captured_at


@dataclass(frozen=True)
class RevisionPosition:
    """A revision's id and its position, the issue time of its fetch."""

    source_revision_id: ULID
    issued_at: datetime


class _Changed(Protocol):
    changed_at: datetime


def place_changes[C: _Changed](
    positions: Sequence[RevisionPosition], changes: Sequence[C]
) -> tuple[dict[ULID, list[C]], list[C]]:
    """Each change's next revision: the earliest whose position is at or after ``changed_at``.

    Returns the changes keyed by that revision's id, oldest first, and the
    changes no revision follows yet. Order is (position, id).
    """
    ordered = sorted(positions, key=lambda p: (p.issued_at, p.source_revision_id))
    following: dict[ULID, list[C]] = defaultdict(list)
    unfollowed: list[C] = []
    for change in sorted(changes, key=lambda c: c.changed_at):
        revision = next((p for p in ordered if p.issued_at >= change.changed_at), None)
        if revision is None:
            unfollowed.append(change)
        else:
            following[revision.source_revision_id].append(change)
    return dict(following), unfollowed


def first_after[C: _Changed](
    positions: Sequence[RevisionPosition], changes: Sequence[C]
) -> dict[ULID, list[C]]:
    """Each revision that is first after one or more changes, and those changes, oldest first.

    ``position(previous) < changed_at <= position(revision)``, in (position, id)
    order: the change's next revision, unless that is the source's first
    revision, which is compared with nothing and so never labelled.
    """
    if not positions:
        return {}
    earliest = min(positions, key=lambda p: (p.issued_at, p.source_revision_id))
    following, _ = place_changes(positions, changes)
    following.pop(earliest.source_revision_id, None)
    return following


@dataclass(frozen=True)
class SourceFetchChanges:
    """A source's changes and where they fall among its revisions (D2, D7)."""

    changes: list[FetchDiscontinuityRow]
    """Newest first."""
    following: dict[ULID, list[FetchDiscontinuityRow]]
    """Each change keyed by its next revision: where the source page draws its divider."""
    unfollowed: list[FetchDiscontinuityRow]
    """Changes no revision follows yet."""
    first_after: dict[ULID, list[FetchDiscontinuityRow]]
    """``following`` without the source's first revision: the revisions labelled "may"."""


_NO_CHANGES = SourceFetchChanges(changes=[], following={}, unfollowed=[], first_after={})


async def changes_for_source(
    session: AsyncSession, info_source_id: ULID
) -> list[FetchDiscontinuityRow]:
    """The source's recorded changes, newest first."""
    rows = await session.execute(
        select(FetchDiscontinuityRow)
        .where(FetchDiscontinuityRow.info_source_id == info_source_id)
        .order_by(
            FetchDiscontinuityRow.changed_at.desc(),
            FetchDiscontinuityRow.fetch_discontinuity_id.desc(),
        )
    )
    return list(rows.scalars())


async def load_source_fetch_changes(
    session: AsyncSession, info_source_id: ULID
) -> SourceFetchChanges:
    """The source's changes and where they fall among its revisions.

    Reads the revisions' positions only when the source has a change: the
    common case is one indexed read that finds none.
    """
    changes = await changes_for_source(session, info_source_id)
    if not changes:
        return _NO_CHANGES
    rows = await session.execute(
        select(
            SourceRevision.source_revision_id,
            SourceRevision.command_id,
            SourceRevision.captured_at,
        ).where(SourceRevision.info_source_id == info_source_id)
    )
    positions = [
        RevisionPosition(rev_id, issued_at(command_id, captured_at=captured))
        for rev_id, command_id, captured in rows
    ]
    following, unfollowed = place_changes(positions, changes)
    return SourceFetchChanges(
        changes=changes,
        following=following,
        unfollowed=unfollowed,
        first_after=first_after(positions, changes),
    )


# --- Spanning a change_detected fact (D3) ------------------------------------------


async def changes_spanning_fact(
    session: AsyncSession, event: ChangeDetectedEvent
) -> list[FetchDiscontinuityRow]:
    """The changes between the fact's lower bound and its ``occurred_at``, oldest first.

    The lower bound is ``previous_changed_at``, else the ``captured_at`` of the
    revision holding ``previous_fingerprint``. With neither, the comparison's
    start is unknown and nothing is labelled. One indexed read, two on an
    item's first change.
    """
    try:
        info_source_id = ULID.from_str(event.info_source_id)
    except ValueError:
        return []
    lower = event.previous_changed_at
    if lower is None:
        lower = await session.scalar(
            select(SourceRevision.captured_at).where(
                SourceRevision.info_source_id == info_source_id,
                SourceRevision.content_fingerprint == event.previous_fingerprint,
            )
        )
    if lower is None:
        return []
    rows = await session.execute(
        select(FetchDiscontinuityRow)
        .where(
            FetchDiscontinuityRow.info_source_id == info_source_id,
            FetchDiscontinuityRow.changed_at > lower,
            FetchDiscontinuityRow.changed_at <= event.occurred_at,
        )
        .order_by(FetchDiscontinuityRow.changed_at, FetchDiscontinuityRow.fetch_discontinuity_id)
    )
    return list(rows.scalars())
