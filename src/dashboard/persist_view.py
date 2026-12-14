"""InfoItem detail's persist readings: the Persistence block and Revision History (#299, #652).

Pure. ``persist_view`` takes one revision - the block's is the one *Replicate
now* would read, the column's each listed one - and its digest's ledger rows
(``persist_issuance.revision_store_commands``, or ``..._by_digest`` for the
column's one batched read; newest first), and decides which reading applies.
Every rule it rests on is the service's own predicate, called rather than
restated, so neither view can drift from what issuance, the reaper and
replication do:

- **persisted** is ``replication_issuance.is_persisted``, which is also what
  makes ``_source_blob_uri`` read the permanent store. It comes from the
  revision's ``persisted_at``, not the ledger: an adopted digest has no row.
- **no_blob** is ``persist_issuance.is_persistable`` failing on an unpersisted
  revision: no digest or no cache URI, so nothing to keep. Not a fault.
- **not_issued**: persistable, with no row for the digest (issuance off, or
  bytes from before it went on).
- The newest row's state otherwise. A ``requested`` row is **stalled** once
  the reaper would take it (``issued_at <= now - DEFAULT_REAP_HORIZON``), and
  **retrying** while it carries a non-terminal failure's ``reason``. An
  ``abandoned`` one is **capped** once the digest's abandons pass
  ``MAX_REISSUES``, where the reaper stops re-issuing. A ``persisted`` row on
  a revision without ``persisted_at`` is **unstamped**.

``attempts`` is the digest's ``abandoned`` row count, the number the reaper
compares against ``MAX_REISSUES``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from ulid import ULID

from src.core.models import PersistCommand, SourceRevision
from src.core.services.persist_issuance import (
    DEFAULT_REAP_HORIZON,
    MAX_REISSUES,
    is_persistable,
)
from src.core.services.persist_writeback import (
    STATE_ABANDONED,
    STATE_FAILED,
    STATE_REQUESTED,
)
from src.core.services.replication_issuance import blob_skip_reason, is_persisted

PERSISTED = "persisted"
NO_BLOB = "no_blob"
NOT_ISSUED = "not_issued"
REQUESTED = "requested"
RETRYING = "retrying"
STALLED = "stalled"
FAILED = "failed"
ABANDONED = "abandoned"
CAPPED = "capped"
UNSTAMPED = "unstamped"

# Which copy the next *Replicate now* reads.
READ_PERMANENT = "permanent"
READ_TEMP = "temp"
READ_SKIP = "skip"


@dataclass(frozen=True)
class PersistView:
    """What ``info_items/_persist_state.html`` renders for one revision."""

    revision_id: ULID
    reading: str
    persisted_at: datetime | None
    command: PersistCommand | None
    """The digest's newest ledger row, or ``None`` (persisted, no blob, none issued)."""
    attempts: int
    max_attempts: int
    horizon_hours: int
    next_read: str
    skip_reason: str | None
    cache_expires_at: datetime | None


def persist_view(
    revision: SourceRevision, commands: list[PersistCommand], *, now: datetime
) -> PersistView:
    """The reading for ``revision``, given its digest's ``commands`` newest first."""
    attempts = sum(1 for c in commands if c.state == STATE_ABANDONED)
    latest = commands[0] if commands else None
    skip = blob_skip_reason(revision, now=now)
    if is_persisted(revision):
        next_read = READ_PERMANENT
    else:
        next_read = READ_SKIP if skip else READ_TEMP
    return PersistView(
        revision_id=revision.source_revision_id,
        reading=_reading(revision, latest, attempts, now),
        persisted_at=revision.persisted_at,
        command=None if is_persisted(revision) else latest,
        attempts=attempts,
        max_attempts=1 + MAX_REISSUES,
        horizon_hours=int(DEFAULT_REAP_HORIZON.total_seconds() // 3600),
        next_read=next_read,
        skip_reason=skip,
        cache_expires_at=revision.content_cache_expires_at,
    )


def _reading(
    revision: SourceRevision, latest: PersistCommand | None, attempts: int, now: datetime
) -> str:
    if is_persisted(revision):
        return PERSISTED
    if not is_persistable(revision):
        return NO_BLOB
    if latest is None:
        return NOT_ISSUED
    if latest.state == STATE_REQUESTED:
        if latest.issued_at <= now - DEFAULT_REAP_HORIZON:
            return STALLED
        return RETRYING if latest.reason else REQUESTED
    if latest.state == STATE_FAILED:
        return FAILED
    if latest.state == STATE_ABANDONED:
        return CAPPED if attempts > MAX_REISSUES else ABANDONED
    # A ``persisted`` row (the ledger's only other state) on a revision that
    # never got the stamp: writeback stamps every carrier and issuance adopts, so
    # this needs a revision written past both. Replication still reads its temp
    # copy, so it must not read "persisted".
    return UNSTAMPED
