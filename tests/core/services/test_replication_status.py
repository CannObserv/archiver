"""The dashboard's read of replication state (archiver#171).

`public_url` acquires an automated writer in #170, so the assignment views need
to say *why* a URL is what it is — or why there is none. That answer is the
**latest occasion** per assignment, and the awkward part is that a refusal is an
occasion too: #169 persists `state="skipped"` rows precisely so that a
replication which silently did not happen stops rendering as "not replicated
yet" forever.
"""

from datetime import UTC, datetime, timedelta

import pytest

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.services.replication_issuance import (
    SKIP_BLOB_EXPIRED,
    STATE_REQUESTED,
    STATE_SKIPPED,
)
from src.core.services.replication_status import (
    command_view,
    commands_before,
    latest_commands_by_assignment,
    public_urls_by_revision,
    recent_commands_by_assignment,
)
from src.core.services.replication_writeback import STATE_COMPLETE

ISSUED_AT = datetime(2026, 8, 18, 10, 0, tzinfo=UTC)


@pytest.fixture
async def assignment(session) -> InfoItemRepSpec:
    source = InfoSource(url="https://example.com/status", source_specs=[])
    item = InfoItem(name="status-item", rep_fields={})
    spec = RepSpec(provider="gcs", name="status-spec", schema_version=1, document={})
    session.add_all([source, item, spec])
    await session.flush()
    row = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime.now(UTC),
    )
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + "c" * 64,
        captured_at=ISSUED_AT,
    )
    session.add_all([row, revision])
    await session.flush()
    row._revision = revision  # carried for the helper below
    return row


def _command(assignment, *, command_id: str, state: str, issued_at: datetime, **kw):
    revision = assignment._revision
    return ReplicationCommand(
        command_id=command_id,
        info_item_rep_spec_id=assignment.id,
        source_revision_id=revision.source_revision_id,
        info_source_id=revision.info_source_id,
        provider="gcs",
        credentials_alias="alias",
        media_type="text/html",
        state=state,
        issued_at=issued_at,
        **kw,
    )


@pytest.mark.asyncio
async def test_returns_the_newest_occasion_per_assignment(session, assignment):
    session.add(_command(assignment, command_id="old", state=STATE_COMPLETE, issued_at=ISSUED_AT))
    session.add(
        _command(
            assignment,
            command_id="new",
            state=STATE_REQUESTED,
            issued_at=ISSUED_AT + timedelta(hours=1),
        )
    )
    await session.flush()

    latest = await latest_commands_by_assignment(session, [assignment.id])

    assert latest[assignment.id].command_id == "new"


@pytest.mark.asyncio
async def test_a_skip_is_an_occasion_and_wins_when_it_is_newest(session, assignment):
    """The reason the skip rows exist: invisible refusals read as 'pending'."""
    session.add(_command(assignment, command_id="done", state=STATE_COMPLETE, issued_at=ISSUED_AT))
    session.add(
        _command(
            assignment,
            command_id="skip",
            state=STATE_SKIPPED,
            reason=SKIP_BLOB_EXPIRED,
            issued_at=ISSUED_AT + timedelta(hours=1),
        )
    )
    await session.flush()

    latest = await latest_commands_by_assignment(session, [assignment.id])

    assert latest[assignment.id].command_id == "skip"
    assert latest[assignment.id].reason == SKIP_BLOB_EXPIRED


@pytest.mark.asyncio
async def test_ties_break_on_command_id(session, assignment):
    """Two occasions minted in the same instant still order deterministically —
    the same ULID-monotonicity argument `_is_newest_occasion` leans on."""
    session.add(_command(assignment, command_id="aaa", state=STATE_REQUESTED, issued_at=ISSUED_AT))
    session.add(_command(assignment, command_id="bbb", state=STATE_REQUESTED, issued_at=ISSUED_AT))
    await session.flush()

    latest = await latest_commands_by_assignment(session, [assignment.id])

    assert latest[assignment.id].command_id == "bbb"


@pytest.mark.asyncio
async def test_an_assignment_with_no_occasion_is_absent_not_none(session, assignment):
    latest = await latest_commands_by_assignment(session, [assignment.id])

    assert latest == {}


@pytest.mark.asyncio
async def test_no_ids_issues_no_query(session):
    assert await latest_commands_by_assignment(session, []) == {}


# ---------------------------------------------------------------------------
# History (archiver#654): every occasion an assignment had, newest first
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_recent_commands_are_newest_first_and_capped_per_assignment(session, assignment):
    for i in range(5):
        session.add(
            _command(
                assignment,
                command_id=f"c{i}",
                state=STATE_COMPLETE,
                issued_at=ISSUED_AT + timedelta(minutes=i),
            )
        )
    await session.flush()

    recent = await recent_commands_by_assignment(session, [assignment.id], limit=3)

    assert [c.command_id for c in recent[assignment.id]] == ["c4", "c3", "c2"]


@pytest.mark.asyncio
async def test_recent_commands_break_an_issued_at_tie_by_command_id(session, assignment):
    for cid in ("01A", "01C", "01B"):
        session.add(_command(assignment, command_id=cid, state=STATE_COMPLETE, issued_at=ISSUED_AT))
    await session.flush()

    recent = await recent_commands_by_assignment(session, [assignment.id], limit=10)

    assert [c.command_id for c in recent[assignment.id]] == ["01C", "01B", "01A"]


@pytest.mark.asyncio
async def test_an_assignment_with_no_occasion_is_absent_from_recent(session, assignment):
    assert await recent_commands_by_assignment(session, [assignment.id], limit=3) == {}
    assert await recent_commands_by_assignment(session, [], limit=3) == {}


@pytest.mark.asyncio
async def test_commands_before_pages_on_from_a_command(session, assignment):
    for i in range(6):
        session.add(
            _command(
                assignment,
                command_id=f"c{i}",
                state=STATE_COMPLETE,
                issued_at=ISSUED_AT + timedelta(minutes=i),
            )
        )
    await session.flush()

    page = await commands_before(session, assignment.id, before="c4", limit=2)
    rest = await commands_before(session, assignment.id, before="c2", limit=10)

    assert [c.command_id for c in page] == ["c3", "c2"]
    assert [c.command_id for c in rest] == ["c1", "c0"]


@pytest.mark.asyncio
async def test_commands_before_an_unknown_command_is_empty(session, assignment):
    session.add(_command(assignment, command_id="c0", state=STATE_COMPLETE, issued_at=ISSUED_AT))
    await session.flush()

    assert await commands_before(session, assignment.id, before="nope", limit=5) == []


# --- one command, read back for the API (archiver#748) ---


@pytest.mark.asyncio
async def test_command_view_is_the_latest_with_its_versions_capture_time(session, assignment):
    session.add(_command(assignment, command_id="a", state=STATE_COMPLETE, issued_at=ISSUED_AT))
    later = ISSUED_AT + timedelta(hours=1)
    session.add(_command(assignment, command_id="b", state=STATE_REQUESTED, issued_at=later))
    await session.flush()

    view = await command_view(session, assignment.id)

    assert (view.command.command_id, view.captured_at) == ("b", ISSUED_AT)
    assert (await command_view(session, assignment.id, command_id="a")).command.command_id == "a"


@pytest.mark.asyncio
async def test_command_view_is_none_for_no_command_or_another_assignments(session, assignment):
    assert await command_view(session, assignment.id) is None
    session.add(_command(assignment, command_id="a", state=STATE_COMPLETE, issued_at=ISSUED_AT))
    other = InfoItemRepSpec(
        info_item_id=assignment.info_item_id,
        rep_spec_id=assignment.rep_spec_id,
        activated_at=ISSUED_AT,
        deactivated_at=ISSUED_AT,
    )
    session.add(other)
    await session.flush()

    assert await command_view(session, other.id, command_id="a") is None


@pytest.mark.asyncio
async def test_public_urls_are_first_copied_first_without_repeats(session, assignment):
    """What a version's copies are read from: ``complete`` commands only (archiver#745)."""
    for n, (state, url) in enumerate(
        [
            (STATE_COMPLETE, "https://pub.example/b"),
            (STATE_COMPLETE, "https://pub.example/a"),
            (STATE_COMPLETE, "https://pub.example/b"),
            (STATE_REQUESTED, "https://pub.example/not-yet"),
            (STATE_COMPLETE, None),
        ]
    ):
        issued_at = ISSUED_AT + timedelta(hours=n)
        session.add(
            _command(
                assignment, command_id=f"c{n}", state=state, issued_at=issued_at, public_url=url
            )
        )
    await session.flush()
    revision_id = assignment._revision.source_revision_id

    assert await public_urls_by_revision(session, [revision_id]) == {
        revision_id: ["https://pub.example/b", "https://pub.example/a"]
    }
    assert await public_urls_by_revision(session, []) == {}
