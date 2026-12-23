"""InfoItem detail's Retrieval block readings (archiver#714). Pure.

Each reading rests on what ``retrievals.dispatch`` and its reaper read: the
switch, the holds, the refusal's ``next_attempt_at`` and the horizon.
"""

from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from src.core.models import Retrieval
from src.core.services.retrievals import RetrievalView
from src.core.services.revision_file import RevisionFile
from src.dashboard import retrieval_view as rv

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
HORIZON = timedelta(hours=3)


def _view(state: str, *, file: RevisionFile | None = None, **kw) -> RetrievalView:
    values = dict(
        retrieval_id=ULID(),
        info_item_id=ULID(),
        info_source_id=ULID(),
        created_at=NOW - timedelta(hours=5),
        state=state,
    )
    values.update(kw)
    return RetrievalView(Retrieval(**values), file)


def _row(view: RetrievalView, **kw) -> rv.RetrievalRow:
    values = dict(
        issuance_on=True,
        archived=False,
        suspended_by=None,
        fetchable=True,
        horizon=HORIZON,
        now=NOW,
    )
    values.update(kw)
    return rv.retrieval_row(view, **values)


def test_a_queued_one_waits_its_turn():
    assert _row(_view("queued")).reading == rv.WAITING


def test_with_sending_off_a_queue_is_the_switch_whatever_else_holds_it():
    row = _row(_view("queued"), issuance_on=False, archived=True, suspended_by="a.example")
    assert row.reading == rv.ISSUANCE_OFF


@pytest.mark.parametrize(
    ("held", "by"),
    [
        ({"archived": True}, rv.HELD_ARCHIVED),
        ({"suspended_by": "a.example"}, rv.HELD_HOST),
        ({"fetchable": False}, rv.HELD_SPECS),
        ({"archived": True, "suspended_by": "a.example"}, rv.HELD_ARCHIVED),
    ],
)
def test_a_queued_one_names_what_holds_it(held, by):
    """dispatch skips these three, so no slot will ever free it."""
    assert _row(_view("queued"), **held).reading == by


def test_a_refused_one_waits_until_its_next_attempt():
    refused = _view("queued", reason="fetch_open", next_attempt_at=NOW + timedelta(minutes=2))
    assert _row(refused).reading == rv.REFUSED


def test_a_refusal_whose_wait_is_over_is_back_in_line():
    """dispatch's own comparison: ``next_attempt_at <= now`` may go."""
    due = _view("queued", reason="fetch_open", next_attempt_at=NOW)
    assert _row(due).reading == rv.WAITING


@pytest.mark.parametrize(
    ("ago", "reading"),
    [
        (HORIZON - timedelta(seconds=1), "requested"),
        (HORIZON, rv.STALLED),
    ],
)
def test_a_sent_one_stalls_when_the_reaper_would_take_it(ago, reading):
    assert _row(_view("requested", issued_at=NOW - ago)).reading == reading


@pytest.mark.parametrize("state", ["retrieved", "kept", "failed", "abandoned", "superseded"])
def test_every_other_state_reads_as_recorded(state):
    """Whatever holds the item now says nothing about one that already left the queue."""
    row = _row(_view(state), issuance_on=False, archived=True, suspended_by="a.example")
    assert row.reading == state


def test_the_row_carries_the_file_and_the_host():
    file = RevisionFile("ab" * 32, "gs://b/x", 10, "application/pdf", None)
    row = _row(_view("kept", file=file), suspended_by="a.example")
    assert (row.file, row.suspended_by, row.horizon_text) == (file, "a.example", "3 h")
