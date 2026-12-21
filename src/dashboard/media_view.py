"""InfoItem detail's Media section: preservations and processing requests (archiver#687).

Pure, as ``persist_view`` is. It takes the services' own views
(``media_preservation.item_views``, ``processing_requests.source_views``) and a
``Throttle`` that holds each service's own numbers, and decides which reading
applies. Nothing is restated:

- **issuance_off**: ``queued``, and the service's ``issuance_enabled`` is false.
  Nothing is sent until the switch goes on. This is production's state while
  both families ship dark, so a queue there never reads as the throttle.
- **held**: ``queued`` on a suspended host (archiver#697): ``dispatch`` skips it
  until the host resumes, so it waits on the host, not on a slot. The view's
  ``held_by`` names the host.
- **waiting**: ``queued`` with issuance on. The request waits on the per-stream
  cap: ``open_command_count`` against ``max_in_flight``, as ``dispatch`` reads
  them. A backfill of hundreds reads as a queue, not as hundreds stuck.
- **requested**: the latest command is open. It is **retrying** while it carries
  a non-terminal failure's ``reason`` (``media_failed``/``processing_failed``
  that wasn't terminal), and **stalled** once the reaper would take it:
  ``issued_at <= now - horizon``, the comparison ``reap_open_media`` and
  ``reap_open_processing`` make, with the horizon each reaper is run with.
- ``stored``, ``failed``, ``abandoned`` otherwise, as the service recorded them.

Beside the reading, ``kind_mismatch`` (archiver#699) is the service's own verdict
on the caller's ``kind`` against the stored outputs; the row shows it under the
reading whatever the state.

Static by design: no poll. These states move over hours, and a read on each
render keeps the section out of the poll-sync rules (#212, #220), as
``_capture_summary.html`` is. No GCS read either: a stored output shows its
digest and type, never its bytes.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from src.core.models import MediaCommand, MediaPreservation, ProcessingCommand, ProcessingRequest
from src.core.services.media_preservation import (
    STATE_QUEUED,
    STATE_REQUESTED,
    PreservationView,
)
from src.core.services.processing_requests import RequestView

ISSUANCE_OFF = "issuance_off"
HELD = "held"
WAITING = "waiting"
REQUESTED = "requested"
RETRYING = "retrying"
STALLED = "stalled"
STORED = "stored"


@dataclass(frozen=True)
class Throttle:
    """One family's dispatch numbers, as its service reports them."""

    issuance_on: bool
    open_commands: int
    max_in_flight: int
    horizon: timedelta

    @property
    def horizon_text(self) -> str:
        """The reaper's horizon, for a sentence."""
        return duration_text(self.horizon)


@dataclass(frozen=True)
class OutputLine:
    """One requested output and what a fact reported of it (``None`` until one does)."""

    name: str
    status: str | None
    reason: str | None
    detail: str | None
    #: The permanent copy Replicator reported (archiver#700), else ``None``.
    kept_uri: str | None = None


@dataclass(frozen=True)
class PreservationRow:
    """One preservation, as the Media block lists it."""

    preservation: MediaPreservation
    reading: str
    outputs: tuple[OutputLine, ...]
    command: MediaCommand | None
    throttle: Throttle
    #: The suspended host a ``held`` row waits on (archiver#697), else ``None``.
    held_by: str | None = None
    #: How the stored outputs contradict the caller's ``kind`` (archiver#699), else ``None``.
    kind_mismatch: str | None = None


@dataclass(frozen=True)
class RequestRow:
    """One processing request, as the Processing block lists it."""

    request: ProcessingRequest
    reading: str
    command: ProcessingCommand | None
    throttle: Throttle


def preservation_row(
    view: PreservationView, throttle: Throttle, *, now: datetime
) -> PreservationRow:
    """The reading for one preservation, and its outputs in the order they were asked."""
    preservation = view.preservation
    outputs = tuple(
        OutputLine(
            name=name,
            status=reported.status if reported else None,
            reason=reported.reason if reported else None,
            detail=reported.detail if reported else None,
            kept_uri=reported.kept_uri if reported else None,
        )
        for name in preservation.outputs
        for reported in (view.outputs.get(name),)
    )
    reading = _reading(preservation.state, view.latest, throttle, now)
    if reading == WAITING and view.held_by is not None:
        reading = HELD
    return PreservationRow(
        preservation=preservation,
        reading=reading,
        outputs=outputs,
        command=view.latest,
        throttle=throttle,
        held_by=view.held_by,
        kind_mismatch=view.kind_mismatch,
    )


def request_row(view: RequestView, throttle: Throttle, *, now: datetime) -> RequestRow:
    """The reading for one processing request."""
    return RequestRow(
        request=view.request,
        reading=_reading(view.request.state, view.latest, throttle, now),
        command=view.latest,
        throttle=throttle,
    )


def _reading(
    state: str,
    latest: MediaCommand | ProcessingCommand | None,
    throttle: Throttle,
    now: datetime,
) -> str:
    # The two families share one state vocabulary (MEDIA.md, PROCESSING.md).
    if state == STATE_QUEUED:
        return WAITING if throttle.issuance_on else ISSUANCE_OFF
    if state == STATE_REQUESTED:
        if latest is None or latest.closed_at is not None:
            return REQUESTED
        if latest.issued_at <= now - throttle.horizon:
            return STALLED
        return RETRYING if latest.reason else REQUESTED
    return state


def duration_text(span: timedelta) -> str:
    """``24 h``, ``16 h 10 min``: a horizon as a sentence reads it."""
    minutes = int(span.total_seconds() // 60)
    hours, rest = divmod(minutes, 60)
    if not rest:
        return f"{hours} h"
    return f"{hours} h {rest} min" if hours else f"{rest} min"
