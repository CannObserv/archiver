"""InfoItem detail's Retrieval block: the active source's latest retrieval (archiver#714).

Pure, as ``media_view`` is. It takes the service's own view
(``retrievals.views``) and what ``retrievals.dispatch`` reads, and decides which
reading applies. Only a ``queued`` or ``requested`` row needs one; every other
state reads as the service recorded it.

- **issuance_off**: ``queued``, and ``issuance_enabled`` is false. First, so a queue
  on a server that sends nothing never reads as a hold or a wait.
- **held_archived**, **held_host**, **held_specs**: ``queued``, and ``dispatch`` skips
  it until the item is restored, the host resumes, or the source has specs again.
- **refused**: ``queued`` until ``next_attempt_at``, for the ``reason`` Watcher gave.
- **waiting**: ``queued`` with none of those. It waits for a free slot, another check
  of the item, Watcher to apply its latest announcement, or the end of a hold Watcher
  put on the host by refusing another row there; the row can't tell which.
- **stalled**: ``requested``, and ``issued_at <= now - horizon``, the comparison
  ``reap_open_retrievals`` makes. Its next sweep abandons the row.

Static by design: no poll. A retrieval settles in about a minute or waits for
hours, and a read on each render keeps the block out of the poll-sync rules
(#212, #220), as ``_capture_summary.html`` is.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from src.core.models import Retrieval
from src.core.services.retrievals import STATE_QUEUED, STATE_REQUESTED, RetrievalView
from src.core.services.revision_file import RevisionFile
from src.dashboard.media_view import duration_text

ISSUANCE_OFF = "issuance_off"
HELD_ARCHIVED = "held_archived"
HELD_HOST = "held_host"
HELD_SPECS = "held_specs"
REFUSED = "refused"
WAITING = "waiting"
STALLED = "stalled"


@dataclass(frozen=True)
class RetrievalRow:
    """One retrieval, as the block shows it."""

    retrieval: Retrieval
    reading: str
    #: The file it kept, once ``kept``, else ``None``.
    file: RevisionFile | None
    #: The source's host while it is suspended, else ``None``.
    suspended_by: str | None
    #: The reaper's horizon, for a sentence.
    horizon_text: str


def retrieval_row(
    view: RetrievalView,
    *,
    issuance_on: bool,
    archived: bool,
    suspended_by: str | None,
    fetchable: bool,
    horizon: timedelta,
    now: datetime,
) -> RetrievalRow:
    """The reading for one retrieval of the item's active source."""
    row = view.retrieval
    reading = row.state
    if row.state == STATE_QUEUED:
        if not issuance_on:
            reading = ISSUANCE_OFF
        elif archived:
            reading = HELD_ARCHIVED
        elif suspended_by is not None:
            reading = HELD_HOST
        elif not fetchable:
            reading = HELD_SPECS
        elif row.next_attempt_at is not None and row.next_attempt_at > now:
            reading = REFUSED
        else:
            reading = WAITING
    elif row.state == STATE_REQUESTED and row.issued_at is not None:
        if row.issued_at <= now - horizon:
            reading = STALLED
    return RetrievalRow(
        retrieval=row,
        reading=reading,
        file=view.file,
        suspended_by=suspended_by,
        horizon_text=duration_text(horizon),
    )
