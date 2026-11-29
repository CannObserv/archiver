"""The Viewport Capture card's poll (archiver#491): when a poll toasts, and what.

Pure: a ``CaptureCommand`` in, the card's fields and the poll's toast out. One
toast per request, from the poll that sees it close (docs/HTMX.md § Flash
messages); a render that merely shows the outcome never toasts.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from src.core.models import CaptureCommand
from src.dashboard.capture_view import DLQ, REQUESTED_FLASH, capture_view, poll_flash

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
HORIZON = timedelta(hours=1)
SOURCE = ULID()


def _view(state: str = "requested", *, command_id: str = "C1", **fields):
    command = CaptureCommand(
        command_id=command_id,
        info_source_id=SOURCE,
        url="https://example.com/",
        viewport_width=1280,
        viewport_height=800,
        full_page=True,
        issued_at=NOW - timedelta(minutes=2),
        state=state,
        attempt=fields.pop("attempt", 1),
        **fields,
    )
    return capture_view(command, now=NOW, horizon=HORIZON)


def test_the_view_names_its_command_and_what_it_reissues():
    view = _view(command_id="C2", reissue_of="C1", attempt=2)
    assert view["command_id"] == "C2"
    assert view["reissue_of"] == "C1"


# ---------------------------------------------------------------------------
# Nothing to say
# ---------------------------------------------------------------------------


def test_a_render_without_params_never_toasts():
    """A reload, the detail page, a policy save: the outcome merely shows."""
    assert (
        poll_flash(_view("stored", image_width=1, image_height=1), command=None, shown=None) is None
    )


def test_a_source_never_captured_never_toasts():
    assert poll_flash(None, command="C1", shown="requested") is None


def test_still_pending_says_nothing():
    assert poll_flash(_view(), command="C1", shown="requested") is None


def test_the_rung_already_shown_says_nothing():
    view = _view("failed", reason="http_error", terminal=True)
    assert poll_flash(view, command="C1", shown="failed") is None


def test_another_command_says_nothing():
    """Not this page's request: a revision's capture, issued after it closed."""
    view = _view("stored", command_id="C9", image_width=1, image_height=1)
    assert poll_flash(view, command="C1", shown="requested") is None


def test_a_reissue_still_pending_says_nothing():
    """The reaper re-issued the silent command; the request is still open."""
    view = _view(command_id="C2", reissue_of="C1", attempt=2)
    assert poll_flash(view, command="C1", shown="requested") is None


# ---------------------------------------------------------------------------
# The closing transition: one toast, by level
# ---------------------------------------------------------------------------


def test_stored_is_a_success_naming_the_size():
    view = _view("stored", image_width=1280, image_height=4210)
    assert poll_flash(view, command="C1", shown="requested") == (
        "success",
        "Capture stored: 1280×4210 px.",
    )


def test_failed_is_a_warning_with_the_reason_and_code():
    view = _view("failed", reason="http_error", status_code=404, terminal=True)
    assert poll_flash(view, command="C1", shown="requested") == (
        "warning",
        "Capture failed: http_error · HTTP 404.",
    )


def test_failed_without_a_code_omits_it():
    view = _view("failed", reason="wait_timeout", terminal=True)
    assert poll_flash(view, command="C1", shown="requested") == (
        "warning",
        "Capture failed: wait_timeout.",
    )


@pytest.mark.parametrize(
    ("attempt", "tail"),
    [(1, ""), (3, " (attempt 3 of 3)")],
)
def test_no_answer_is_a_warning_naming_the_horizon_and_the_dlq(attempt, tail):
    view = _view("abandoned", reason="no_fact_before_horizon", attempt=attempt)
    level, body = poll_flash(view, command="C1", shown="requested")
    assert level == "warning"
    assert body.startswith(f"No answer to the capture after 60 min{tail}.")
    assert DLQ in body


def test_a_reissue_that_closed_between_ticks_still_toasts():
    """The request is the chain: its re-issue closing is this page's outcome."""
    view = _view(
        "stored", command_id="C2", reissue_of="C1", attempt=2, image_width=1, image_height=1
    )
    assert poll_flash(view, command="C1", shown="requested") == (
        "success",
        "Capture stored: 1×1 px.",
    )


def test_the_request_toast_is_transient():
    level, body = REQUESTED_FLASH
    assert level == "info"
    assert body.startswith("Capture requested")
