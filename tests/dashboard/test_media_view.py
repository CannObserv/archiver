"""InfoItem detail's Media section readings (archiver#687). Pure.

Every reading rests on the service's own state and the throttle the service
reports: its issuance switch, its open-command count against its cap, and the
horizon its reaper sweeps with.
"""

from datetime import UTC, datetime, timedelta

from ulid import ULID

from src.core.models import (
    MediaCommand,
    MediaOutput,
    MediaPreservation,
    ProcessingCommand,
    ProcessingRequest,
)
from src.core.services.media_preservation import PreservationView
from src.core.services.processing_requests import RequestView
from src.dashboard import media_view as mv

NOW = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
DAY = timedelta(hours=24)
ON = mv.Throttle(issuance_on=True, open_commands=2, max_in_flight=2, horizon=DAY)
OFF = mv.Throttle(issuance_on=False, open_commands=0, max_in_flight=2, horizon=DAY)


def _preservation(state: str, **kw) -> MediaPreservation:
    values = dict(
        preservation_id=ULID(),
        info_item_id=ULID(),
        info_source_id=ULID(),
        url="https://tvw.org/watch/x",
        outputs=["full", "analysis-audio/1"],
        kind="video",
        state=state,
        created_at=NOW - timedelta(hours=30),
    )
    values.update(kw)
    return MediaPreservation(**values)


def _media_command(issued_ago: timedelta, state="requested", **kw) -> MediaCommand:
    return MediaCommand(
        command_id=str(ULID()), attempt=1, issued_at=NOW - issued_ago, state=state, **kw
    )


def _row(preservation, latest=None, outputs=None, throttle=ON):
    return mv.preservation_row(
        PreservationView(preservation, outputs or {}, latest), throttle, now=NOW
    )


def test_a_queued_preservation_with_issuance_off_says_so_not_the_cap():
    """Production holds both switches off: a queue there is the switch, never the throttle."""
    assert _row(_preservation("queued"), throttle=OFF).reading == mv.ISSUANCE_OFF


def test_a_queued_preservation_with_issuance_on_waits_on_the_cap_it_reports():
    row = _row(_preservation("queued"))

    assert row.reading == mv.WAITING
    assert (row.throttle.open_commands, row.throttle.max_in_flight) == (2, 2)


def test_a_queued_preservation_held_by_a_suspended_host_says_so_not_the_cap():
    """archiver#697: dispatch skips it until the host resumes, so it is not waiting on a slot."""
    row = mv.preservation_row(
        PreservationView(_preservation("queued"), {}, None, held_by="tvw.org"), ON, now=NOW
    )
    assert row.reading == mv.HELD
    assert row.held_by == "tvw.org"


def test_a_requested_preservation_inside_the_horizon_is_in_flight():
    assert _row(_preservation("requested"), _media_command(timedelta(hours=2))).reading == (
        mv.REQUESTED
    )


def test_a_non_terminal_failure_on_an_open_command_is_retrying():
    command = _media_command(timedelta(hours=2), reason="origin_timeout")

    assert _row(_preservation("requested"), command).reading == mv.RETRYING


def test_a_requested_preservation_is_stalled_once_the_reaper_would_take_it():
    """At the horizon exactly: ``reap_open_media`` takes ``issued_at <= now - horizon``."""
    at = _row(_preservation("requested"), _media_command(DAY))
    short = mv.Throttle(issuance_on=True, open_commands=1, max_in_flight=2, horizon=DAY / 2)
    inside = _row(_preservation("requested"), _media_command(DAY / 2 - timedelta(seconds=1)))

    assert at.reading == mv.STALLED
    assert _row(_preservation("requested"), _media_command(DAY / 2), throttle=short).reading == (
        mv.STALLED
    )
    assert inside.reading == mv.REQUESTED


def test_terminal_states_read_as_themselves():
    for state in ("stored", "failed", "abandoned"):
        assert _row(_preservation(state, closed_at=NOW)).reading == state


def test_outputs_follow_the_request_order_with_the_status_a_fact_reported():
    preservation = _preservation("failed")
    full = MediaOutput(output="full", status="failed", reason="no_video", detail="audio only")

    row = _row(preservation, outputs={"full": full})

    assert [(o.name, o.status, o.reason) for o in row.outputs] == [
        ("full", "failed", "no_video"),
        ("analysis-audio/1", None, None),
    ]


def _request(state: str, **kw) -> ProcessingRequest:
    values = dict(
        request_id=ULID(),
        processor="audio_features",
        info_source_id=ULID(),
        input_digests=["a" * 64],
        inputs=[],
        spec={},
        spec_fingerprint="fp",
        state=state,
        created_at=NOW - timedelta(hours=30),
    )
    values.update(kw)
    return ProcessingRequest(**values)


def _process_command(issued_ago: timedelta, **kw) -> ProcessingCommand:
    return ProcessingCommand(
        command_id=str(ULID()), attempt=1, issued_at=NOW - issued_ago, state="requested", **kw
    )


def test_a_processing_request_reads_by_the_same_rules():
    def reading(request, latest=None, throttle=ON):
        return mv.request_row(RequestView(request, latest), throttle, now=NOW).reading

    assert reading(_request("queued"), throttle=OFF) == mv.ISSUANCE_OFF
    assert reading(_request("queued")) == mv.WAITING
    assert reading(_request("requested"), _process_command(timedelta(hours=1))) == mv.REQUESTED
    assert reading(_request("requested"), _process_command(DAY)) == mv.STALLED
    assert reading(_request("stored", empty=True)) == mv.STORED


def test_a_horizon_reads_in_hours_and_minutes():
    assert mv.duration_text(timedelta(hours=24)) == "24 h"
    assert mv.duration_text(timedelta(hours=16, minutes=10)) == "16 h 10 min"
