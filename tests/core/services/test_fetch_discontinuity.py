"""The fetch discontinuity record and its read-time rules (archiver#567).

1. ``record_fetch_discontinuities`` writes one row per source moved, with the actor (D1, D5, D6).
2. A revision's position is its fetch's issue time: ``command_id``'s ULID time,
   else ``captured_at`` (D2).
3. A revision is "first after" a change when the change sits between it and its
   predecessor, in position order (D2).
4. A ``change_detected`` fact spans a change when the change sits between the
   fact's lower bound and its ``occurred_at`` (D3).
"""

from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.models.changes import ChangeDetectedEvent
from sqlalchemy import select
from ulid import ULID

from src.core.models import AppUser, FetchDiscontinuityRow, InfoSource, SourceRevision
from src.core.services.fetch_discontinuity import (
    Actor,
    FetchDiscontinuity,
    RevisionPosition,
    changes_spanning_fact,
    first_after,
    issued_at,
    load_source_fetch_changes,
    place_changes,
    record_fetch_discontinuities,
)

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
FP_A = "sha256:" + "a" * 64
FP_B = "sha256:" + "b" * 64
FP_C = "sha256:" + "c" * 64


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


def _command_at(when: datetime) -> str:
    return str(ULID.from_datetime(when))


async def _source(session) -> InfoSource:
    source = InfoSource(url="https://example.test/567", source_specs=[])
    session.add(source)
    await session.flush()
    return source


async def _change(session, source: InfoSource, at: datetime, **overrides) -> FetchDiscontinuityRow:
    values = {
        "info_source_id": source.info_source_id,
        "field": "render",
        "before_value": "http",
        "after_value": "browser",
        "surface": "dashboard",
        "changed_at": at,
    }
    row = FetchDiscontinuityRow(**(values | overrides))
    session.add(row)
    await session.flush()
    return row


async def _revision(
    session, source: InfoSource, fingerprint: str, *, issued: datetime | None, captured: datetime
) -> SourceRevision:
    row = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint=fingerprint,
        captured_at=captured,
        command_id=None if issued is None else _command_at(issued),
    )
    session.add(row)
    await session.flush()
    return row


# --- 1. Recording -----------------------------------------------------------


@pytest.mark.asyncio
async def test_record_writes_one_row_per_source_with_the_actor(session):
    first, second = await _source(session), await _source(session)
    user = AppUser(external_id="ext-567-rec", email="op@example.com")
    session.add(user)
    await session.flush()

    rows = await record_fetch_discontinuities(
        session,
        [
            FetchDiscontinuity(first.info_source_id, "user_agent", None, "Bot/1", "example.test"),
            FetchDiscontinuity(second.info_source_id, "user_agent", None, "Bot/1", "example.test"),
        ],
        Actor.dashboard(user.id),
    )

    assert [r.info_source_id for r in rows] == [first.info_source_id, second.info_source_id]
    stored = (await session.execute(select(FetchDiscontinuityRow))).scalars().all()
    assert len(stored) == 2
    for row in stored:
        assert (row.surface, row.changed_by, row.changed_by_key) == ("dashboard", user.id, None)
        assert (row.field, row.before_value, row.after_value) == ("user_agent", None, "Bot/1")
        assert row.domain_name == "example.test"
    # One save, one transaction, one now(): the rows share changed_at (D6).
    assert len({r.changed_at for r in stored}) == 1


@pytest.mark.asyncio
async def test_record_of_nothing_writes_nothing(session):
    assert await record_fetch_discontinuities(session, [], Actor.dashboard(None)) == []


def test_an_api_actor_carries_the_key_and_its_owner():
    user_id, key_id = ULID(), ULID()
    assert Actor.api(user_id, key_id) == Actor(surface="api", user_id=user_id, key_id=key_id)
    assert Actor.dashboard(user_id) == Actor(surface="dashboard", user_id=user_id, key_id=None)


# --- 2. Position --------------------------------------------------------------


def test_a_revision_is_placed_at_its_commands_issue_time():
    issued = datetime(2026, 12, 1, 11, 59, 58, 500000, tzinfo=UTC)
    assert issued_at(_command_at(issued), captured_at=_at(0)) == issued


@pytest.mark.parametrize("command_id", [None, "", "not-a-ulid", "cmd-12345"])
def test_without_a_ulid_command_the_capture_time_stands_in(command_id):
    assert issued_at(command_id, captured_at=_at(0)) == _at(0)


# --- 3. First after (pure) -------------------------------------------------------


class _Change:
    def __init__(self, at: datetime) -> None:
        self.changed_at = at


def _positions(*minutes: float) -> list[RevisionPosition]:
    return [RevisionPosition(ULID.from_datetime(_at(m)), _at(m)) for m in minutes]


def test_the_revision_after_the_change_is_first_after():
    before, after, later = _positions(-60, 30, 90)
    change = _Change(_at(0))

    labels = first_after([later, before, after], [change])

    assert labels == {after.source_revision_id: [change]}


def test_a_change_exactly_at_a_revisions_issue_time_labels_that_revision():
    before, at = _positions(-60, 0)
    change = _Change(_at(0))

    assert first_after([before, at], [change]) == {at.source_revision_id: [change]}


def test_several_changes_in_one_gap_are_all_named():
    before, after = _positions(-60, 60)
    flip, flip_back = _Change(_at(0)), _Change(_at(10))

    assert first_after([before, after], [flip_back, flip]) == {
        after.source_revision_id: [flip, flip_back]
    }


def test_a_sources_first_revision_is_never_labelled():
    (only,) = _positions(30)

    assert first_after([only], [_Change(_at(0))]) == {}


def test_a_change_no_revision_follows_labels_nothing():
    before, older = _positions(-60, -120)

    assert first_after([before, older], [_Change(_at(0))]) == {}


def test_a_change_is_placed_at_its_next_revision_even_the_first():
    (only,) = _positions(30)
    change = _Change(_at(0))

    assert place_changes([only], [change]) == ({only.source_revision_id: [change]}, [])


def test_a_change_no_revision_follows_is_unfollowed():
    (before,) = _positions(-60)
    change = _Change(_at(0))

    assert place_changes([before], [change]) == ({}, [change])


# --- 3. First after (stored) ------------------------------------------------------


@pytest.mark.asyncio
async def test_a_fetch_in_flight_across_the_change_is_not_first_after(session):
    source = await _source(session)
    await _revision(session, source, FP_A, issued=_at(-60), captured=_at(-60))
    # Issued a second before the save, landed a minute after it.
    in_flight = await _revision(session, source, FP_B, issued=_at(-1 / 60), captured=_at(1))
    after = await _revision(session, source, FP_C, issued=_at(30), captured=_at(30))
    change = await _change(session, source, _at(0))

    loaded = await load_source_fetch_changes(session, source.info_source_id)

    assert loaded.changes == [change]
    assert loaded.first_after == {after.source_revision_id: [change]}
    assert loaded.following == {after.source_revision_id: [change]}
    assert in_flight.source_revision_id not in loaded.first_after


@pytest.mark.asyncio
async def test_without_commands_capture_time_places_the_revisions(session):
    source = await _source(session)
    await _revision(session, source, FP_A, issued=None, captured=_at(-60))
    after = await _revision(session, source, FP_B, issued=None, captured=_at(30))
    change = await _change(session, source, _at(0))

    loaded = await load_source_fetch_changes(session, source.info_source_id)

    assert loaded.first_after == {after.source_revision_id: [change]}


@pytest.mark.asyncio
async def test_a_source_never_changed_reads_no_revisions(session):
    source = await _source(session)
    await _revision(session, source, FP_A, issued=_at(-60), captured=_at(-60))

    loaded = await load_source_fetch_changes(session, source.info_source_id)

    assert (loaded.changes, loaded.following, loaded.unfollowed, loaded.first_after) == (
        [],
        {},
        [],
        {},
    )


@pytest.mark.asyncio
async def test_changes_come_newest_first(session):
    source = await _source(session)
    older = await _change(session, source, _at(0))
    newer = await _change(session, source, _at(10), before_value="browser", after_value="http")

    loaded = await load_source_fetch_changes(session, source.info_source_id)

    assert loaded.changes == [newer, older]
    assert loaded.unfollowed == [older, newer]


# --- 4. Spanning a change_detected fact ------------------------------------------------


def _fact(
    source: InfoSource, *, occurred: datetime, previous_changed_at: datetime | None
) -> ChangeDetectedEvent:
    return ChangeDetectedEvent(
        occurred_at=occurred,
        event_id=str(ULID()),
        info_item_id=str(ULID()),
        info_source_id=str(source.info_source_id),
        previous_fingerprint=FP_A,
        current_fingerprint=FP_B,
        previous_text_uri=None,
        current_text_uri="gs://bucket/b",
        previous_changed_at=previous_changed_at,
    )


@pytest.mark.asyncio
async def test_a_fact_whose_previous_change_predates_the_change_spans_it(session):
    source = await _source(session)
    change = await _change(session, source, _at(0))

    spanned = await changes_spanning_fact(
        session, _fact(source, occurred=_at(30), previous_changed_at=_at(-60))
    )

    assert spanned == [change]


@pytest.mark.asyncio
async def test_a_fact_after_the_first_change_since_does_not_span_it(session):
    source = await _source(session)
    await _change(session, source, _at(0))

    spanned = await changes_spanning_fact(
        session, _fact(source, occurred=_at(90), previous_changed_at=_at(30))
    )

    assert spanned == []


@pytest.mark.asyncio
async def test_a_fact_before_the_change_does_not_span_it(session):
    source = await _source(session)
    await _change(session, source, _at(0))

    spanned = await changes_spanning_fact(
        session, _fact(source, occurred=_at(-1), previous_changed_at=_at(-60))
    )

    assert spanned == []


@pytest.mark.asyncio
async def test_an_items_first_change_falls_back_to_the_previous_revision(session):
    source = await _source(session)
    await _revision(session, source, FP_A, issued=_at(-60), captured=_at(-60))
    change = await _change(session, source, _at(0))

    spanned = await changes_spanning_fact(
        session, _fact(source, occurred=_at(30), previous_changed_at=None)
    )

    assert spanned == [change]


@pytest.mark.asyncio
async def test_with_no_lower_bound_nothing_is_labelled(session):
    source = await _source(session)  # no revision holds the previous fingerprint
    await _change(session, source, _at(0))

    spanned = await changes_spanning_fact(
        session, _fact(source, occurred=_at(30), previous_changed_at=None)
    )

    assert spanned == []


@pytest.mark.asyncio
async def test_another_sources_change_is_not_spanned(session):
    source, other = await _source(session), await _source(session)
    await _change(session, other, _at(0))

    spanned = await changes_spanning_fact(
        session, _fact(source, occurred=_at(30), previous_changed_at=_at(-60))
    )

    assert spanned == []


@pytest.mark.asyncio
async def test_a_malformed_source_id_spans_nothing(session):
    source = await _source(session)
    fact = _fact(source, occurred=_at(30), previous_changed_at=_at(-60)).model_copy(
        update={"info_source_id": "not-a-ulid"}
    )

    assert await changes_spanning_fact(session, fact) == []
