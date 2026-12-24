"""The check-now view (archiver#485): when the block polls, and when a poll toasts.

Pure: ``CheckState`` in, the block's fields and the poll's answer out. The
ladder itself (D2) is ``src/core/services/watch_check.py``'s and is not
re-tested here.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from src.core.services.watch_check import CheckState
from src.dashboard.watch_check_view import (
    NO_ANSWER_POLL_SECONDS,
    NO_ANSWER_WATCH,
    POLL_SECONDS,
    check_view,
    poll_answer,
)

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)
TIMEOUT = timedelta(minutes=15)


def _view(kind: str, *, ago: timedelta = timedelta(seconds=5), **fields):
    state = CheckState(kind=kind, command_id="C1", requested_at=NOW - ago, **fields)
    return check_view(state, now=NOW, timeout=TIMEOUT)


# ---------------------------------------------------------------------------
# When the block polls
# ---------------------------------------------------------------------------


def test_never_checked_is_none():
    assert check_view(None, now=NOW, timeout=TIMEOUT) is None


def test_pending_polls_fast():
    view = _view("pending")
    assert view["polls"] is True
    assert view["poll_seconds"] == POLL_SECONDS
    assert view["command_id"] == "C1"


def test_no_answer_keeps_watching_slowly_because_it_is_not_a_verdict():
    """D5: a later completion still lands as done, so something must see it."""
    view = _view("no_answer", ago=TIMEOUT + timedelta(minutes=1))
    assert view["polls"] is True
    assert view["poll_seconds"] == NO_ANSWER_POLL_SECONDS
    assert view["open"] is False  # the button is enabled meanwhile (D4)


def test_no_answer_stops_watching_past_watchers_error_horizon():
    view = _view("no_answer", ago=NO_ANSWER_WATCH + timedelta(seconds=1))
    assert view["polls"] is False


def test_a_timeout_past_the_horizon_still_leaves_a_window_to_watch():
    """D5 holds under any configured timeout: no answer always gets a window."""
    long = timedelta(hours=3)
    state = CheckState(
        kind="no_answer", command_id="C1", requested_at=NOW - long - timedelta(minutes=1)
    )
    assert check_view(state, now=NOW, timeout=long)["polls"] is True


def test_terminal_rungs_do_not_poll():
    assert _view("done", completed_at=NOW, health="ok")["polls"] is False
    assert _view("rejected", reason="fetch_open")["polls"] is False


# ---------------------------------------------------------------------------
# The poll's answer: only a changed rung of the same command toasts
# ---------------------------------------------------------------------------


def test_same_command_same_rung_still_polling_is_unchanged():
    answer = poll_answer(_view("pending"), command="C1", shown="pending")
    assert answer.changed is False
    assert answer.flash is None


def test_pending_to_done_ok_toasts_success():
    view = _view("done", completed_at=NOW, health="ok")
    answer = poll_answer(view, command="C1", shown="pending")
    assert answer.changed is True
    level, body = answer.flash
    assert level == "success"
    assert "OK" in body


def test_done_with_a_failing_health_toasts_a_persistent_warning_with_the_reason():
    view = _view(
        "done",
        completed_at=NOW,
        health="error",
        health_reason="http_status",
        health_status_code=503,
    )
    level, body = poll_answer(view, command="C1", shown="pending").flash
    assert level == "warning"
    assert "ERROR" in body
    assert "http_status · 503" in body


def test_done_with_a_failing_health_and_no_reason_says_not_reported():
    view = _view("done", completed_at=NOW, health="error")
    _, body = poll_answer(view, command="C1", shown="pending").flash
    assert "reason not reported" in body


def test_rejected_toasts_a_warning_with_watchers_reason_verbatim():
    view = _view("rejected", reason="some_future_token")
    level, body = poll_answer(view, command="C1", shown="pending").flash
    assert level == "warning"
    assert "some_future_token" in body


def test_no_answer_toasts_a_warning_naming_the_timeout_and_the_dlq():
    view = _view("no_answer", ago=TIMEOUT + timedelta(minutes=1))
    answer = poll_answer(view, command="C1", shown="pending")
    level, body = answer.flash
    assert level == "warning"
    assert "15 min" in body
    assert "info.watch-check.dlq" in body


def test_a_late_completion_after_no_answer_still_toasts():
    view = _view("done", ago=TIMEOUT + timedelta(minutes=5), completed_at=NOW, health="ok")
    assert poll_answer(view, command="C1", shown="no_answer").flash[0] == "success"


def test_no_answer_going_quiet_changes_the_block_without_a_toast():
    view = _view("no_answer", ago=NO_ANSWER_WATCH + timedelta(seconds=1))
    answer = poll_answer(view, command="C1", shown="no_answer")
    assert answer.changed is True
    assert answer.flash is None


def test_a_different_command_rerenders_without_a_toast():
    """Another tab clicked: this page's poll watched C0, not the new one."""
    answer = poll_answer(_view("pending"), command="C0", shown="no_answer")
    assert answer.changed is True
    assert answer.flash is None


def test_a_poll_that_says_nothing_never_toasts():
    """No ``command``/``shown``: not the poll contract - re-render, never replay."""
    answer = poll_answer(_view("done", completed_at=NOW, health="ok"), command=None, shown=None)
    assert answer.flash is None


def test_a_retrievals_command_never_toasts():
    """archiver#714: nobody clicked. The section still refreshes."""
    for kind, fields in (
        ("done", {"completed_at": NOW, "health": "ok"}),
        ("done", {"completed_at": NOW, "health": "error"}),
        ("rejected", {"reason": "fetch_open"}),
        ("no_answer", {"ago": TIMEOUT + timedelta(minutes=1)}),
    ):
        answer = poll_answer(_view(kind, retrieval=True, **fields), command="C1", shown="pending")
        assert answer.changed is True, kind
        assert answer.flash is None, kind


def test_the_view_says_whose_command_it_is():
    assert _view("pending")["retrieval"] is False
    assert _view("pending", retrieval=True)["retrieval"] is True


def test_commands_gone_is_a_change_without_a_toast():
    answer = poll_answer(None, command="C1", shown="pending")
    assert answer.changed is True
    assert answer.flash is None
