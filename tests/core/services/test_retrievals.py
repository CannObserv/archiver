"""Retrievals: one fetch of an item's active source, tracked to kept bytes (archiver#714 slice B).

Covers, in the design's order (D3):
1. Queueing: what queues, what is answered at once, what supersedes
2. The hooks: the bind tool, the swap, the specs tool
3. Dispatch: the switch, the throttle, and what holds a row
4. The answer rule, then ``kept``
5. Watcher's refusals, its errors, and the reaper
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.models.changes import CheckRejectedEvent, WatchStatusState
from sqlalchemy import select
from ulid import ULID

from src.core.models import (
    ChangesOutboxRow,
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PersistCommand,
    Retrieval,
    SourceRevision,
    WatchCheckCommand,
    WatchStatus,
)
from src.core.services import retrievals as rt
from src.core.services.persist_writeback import apply_persisted
from src.core.services.registry_announcement import announce_info_item
from src.core.services.source_revision import RevisionFacts, record_revision
from src.core.services.watch_check import record_rejection
from src.core.services.watch_status import apply_watch_status
from src.core.tools.bind_info_source import bind_info_source
from src.core.tools.deactivate_info_item_source_binding import deactivate_info_item_source_binding
from src.core.tools.swap_primary_source import swap_primary_source
from src.core.tools.update_info_source_specs import update_info_source_specs

pytestmark = pytest.mark.asyncio

ON = {rt.ISSUANCE_ENV: "1"}
SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
DIGEST = "d" * 64


def _now() -> datetime:
    return datetime.now(UTC)


async def _domain(session, host: str) -> Domain | None:
    return (await session.execute(select(Domain).where(Domain.name == host))).scalar_one_or_none()


async def _source(session, *, host: str = "a.example", specs: list | None = None) -> InfoSource:
    if await _domain(session, host) is None:
        session.add(Domain(name=host))
        await session.flush()
    source = InfoSource(
        url=f"https://{host}/{ULID()}.pdf",
        source_specs=[SPEC] if specs is None else specs,
        domain_name=host,
    )
    session.add(source)
    await session.flush()
    return source


async def _item(session, **values) -> InfoItem:
    item = InfoItem(name="A filing", **values)
    session.add(item)
    await session.flush()
    return item


async def _applied(session, item: InfoItem) -> None:
    """Watcher has applied the item's current announcement."""
    await session.refresh(item)
    status = await session.get(WatchStatus, item.info_item_id)
    if status is None:
        status = WatchStatus(info_item_id=item.info_item_id, health="unknown", occurred_at=_now())
        session.add(status)
    status.applied_generation = item.announcement_generation
    await session.flush()


async def _bound(session, *, host: str = "a.example", specs: list | None = None, **values):
    """An item registered on a fresh source, announced, and applied by Watcher."""
    source = await _source(session, host=host, specs=specs)
    item = await _item(session, **values)
    await bind_info_source(
        session, info_item_id=item.info_item_id, info_source_id=source.info_source_id
    )
    await announce_info_item(session, item.info_item_id)
    await _applied(session, item)
    return item, source


async def _rows(session, item: InfoItem) -> list[Retrieval]:
    return list(
        (
            await session.execute(
                select(Retrieval)
                .where(Retrieval.info_item_id == item.info_item_id)
                .order_by(Retrieval.created_at, Retrieval.retrieval_id)
                .execution_options(populate_existing=True)
            )
        ).scalars()
    )


async def _row(session, item: InfoItem) -> Retrieval:
    [row] = await _rows(session, item)
    return row


async def _outbox(session) -> list[dict]:
    rows = await session.execute(
        select(ChangesOutboxRow)
        .where(ChangesOutboxRow.topic == "info.watch-check")
        .order_by(ChangesOutboxRow.id)
    )
    return [row.payload for row in rows.scalars()]


async def _requested(session, monkeypatch, **values):
    """A registered item whose retrieval has been sent, with issuance left on."""
    monkeypatch.setenv(rt.ISSUANCE_ENV, "1")
    item, source = await _bound(session, **values)
    await rt.dispatch(session)
    row = await _row(session, item)
    assert row.state == "requested"
    return item, source, row


def _facts(source: InfoSource, *, fetched: datetime, text: str = "a", **values) -> RevisionFacts:
    values = {
        "blob_fingerprint": DIGEST,
        "content_cache_uri": f"gs://co-gcs-blobs/blobs/{DIGEST}.bin",
        "content_cache_expires_at": _now() + timedelta(days=7),
        "captured_at": fetched,
        "command_id": str(ULID.from_datetime(fetched)),
        **values,
    }
    return RevisionFacts(
        info_source_id=source.info_source_id, content_fingerprint=f"sha256:{text * 64}", **values
    )


def _status(item: InfoItem, *, health: str = "error", **values) -> WatchStatusState:
    values = {
        "occurred_at": _now(),
        "applied_generation": item.announcement_generation,
        "applied_active": True,
        **values,
    }
    return WatchStatusState(info_item_id=str(item.info_item_id), health=health, **values)


async def _reject(session, row: Retrieval, reason: str) -> None:
    fact = CheckRejectedEvent(
        occurred_at=_now(),
        event_id=str(ULID()),
        info_item_id=str(row.info_item_id),
        info_source_id=None if reason == "unknown_item" else str(row.info_source_id),
        command_id=row.command_id,
        reason=reason,
    )
    assert await record_rejection(session, fact) == "recorded"
    await rt.on_rejection(session, fact)


# --- 1. queueing ---


async def test_binding_a_fetchable_source_queues_a_retrieval(session):
    item, source = await _bound(session)

    row = await _row(session, item)
    assert (row.state, row.info_source_id) == ("queued", source.info_source_id)
    assert row.command_id is None
    assert await _outbox(session) == []


async def test_an_unwatched_item_queues_like_a_watched_one(session):
    item, _ = await _bound(session, watch_active=False)

    assert (await _row(session, item)).state == "queued"


async def test_a_source_that_is_never_extracted_queues_nothing(session):
    item, _ = await _bound(session, specs=[])

    assert await _rows(session, item) == []


async def test_a_source_already_kept_is_answered_at_once(session):
    source = await _source(session)
    older = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + "1" * 64,
        captured_at=_now() - timedelta(days=2),
        blob_fingerprint="1" * 64,
        persisted_at=_now() - timedelta(days=2),
    )
    newest = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + "2" * 64,
        captured_at=_now() - timedelta(days=1),
        blob_fingerprint="2" * 64,
        persisted_at=_now() - timedelta(days=1),
    )
    session.add_all([older, newest])
    item = await _item(session)
    await bind_info_source(
        session, info_item_id=item.info_item_id, info_source_id=source.info_source_id
    )

    row = await _row(session, item)
    assert (row.state, row.source_revision_id) == ("kept", newest.source_revision_id)
    assert row.closed_at is not None


async def test_a_second_ask_returns_the_open_one(session):
    item, _ = await _bound(session)
    first = await _row(session, item)

    again = await rt.queue_retrieval(session, item.info_item_id)

    assert again.retrieval_id == first.retrieval_id
    assert len(await _rows(session, item)) == 1


async def test_a_failed_retrieval_does_not_answer_a_new_ask(session):
    item, _ = await _bound(session)
    first = await _row(session, item)
    first.state = "failed"
    await session.flush()

    again = await rt.queue_retrieval(session, item.info_item_id)

    assert again.retrieval_id != first.retrieval_id
    assert again.state == "queued"


# --- 2. the hooks ---


async def test_a_swap_supersedes_the_open_retrieval_and_queues_the_new_source(session):
    item, _ = await _bound(session)
    other = await _source(session)

    await swap_primary_source(
        session, info_item_id=item.info_item_id, info_source_id=other.info_source_id
    )

    first, second = await _rows(session, item)
    assert first.state == "superseded"
    assert first.closed_at is not None
    assert (second.state, second.info_source_id) == ("queued", other.info_source_id)


async def test_a_swap_leaves_a_retrieved_row_to_be_kept(session):
    item, _ = await _bound(session)
    (await _row(session, item)).state = "retrieved"
    other = await _source(session)

    await swap_primary_source(
        session, info_item_id=item.info_item_id, info_source_id=other.info_source_id
    )

    assert [r.state for r in await _rows(session, item)] == ["retrieved", "queued"]


async def test_unbinding_supersedes_the_open_retrieval(session):
    item, source = await _bound(session)

    await deactivate_info_item_source_binding(
        session, info_item_id=item.info_item_id, info_source_id=source.info_source_id
    )

    assert (await _row(session, item)).state == "superseded"


async def test_empty_specs_becoming_real_queue_every_item_on_the_source(session):
    first, source = await _bound(session, specs=[])
    second = await _item(session)
    await bind_info_source(
        session, info_item_id=second.info_item_id, info_source_id=source.info_source_id
    )

    await update_info_source_specs(
        session, info_source_id=source.info_source_id, source_specs=[SPEC]
    )

    assert (await _row(session, first)).state == "queued"
    assert (await _row(session, second)).state == "queued"


async def test_a_spec_edit_alone_queues_nothing(session):
    item, source = await _bound(session)
    (await _row(session, item)).state = "failed"

    await update_info_source_specs(
        session,
        info_source_id=source.info_source_id,
        source_specs=[{**SPEC, "extraction": {"algorithm": "css", "selector": "main"}}],
    )

    assert len(await _rows(session, item)) == 1


# --- 3. dispatch ---


async def test_nothing_is_sent_while_the_switch_is_off(session):
    item, _ = await _bound(session)

    assert await rt.dispatch(session, environ={}) == []
    assert (await _row(session, item)).state == "queued"
    assert await _outbox(session) == []


async def test_dispatch_sends_one_check_command_like_check_now(session):
    item, _ = await _bound(session)

    [sent] = await rt.dispatch(session, environ=ON)

    [wire] = await _outbox(session)
    assert wire["info_item_id"] == str(item.info_item_id)
    assert wire["command_id"] == sent.command_id
    command = await session.get(WatchCheckCommand, sent.command_id)
    assert command.requested_by is None
    row = await _row(session, item)
    assert (row.state, row.issued_at) == ("requested", command.requested_at)


async def test_the_throttle_is_four_open_and_two_per_host_oldest_first(session):
    a = [await _bound(session, host="a.example") for _ in range(3)]
    b = [await _bound(session, host="b.example") for _ in range(1)]
    c = [await _bound(session, host="c.example") for _ in range(2)]

    await rt.dispatch(session, environ=ON)

    states = [(await _row(session, item)).state for item, _ in [*a, *b, *c]]
    assert states == ["requested", "requested", "queued", "requested", "requested", "queued"]
    assert await rt.dispatch(session, environ=ON) == []


async def test_the_limits_are_settings_and_a_typo_keeps_the_default(session):
    assert (rt.max_open({}), rt.max_per_host({})) == (4, 2)
    assert rt.max_open({rt.MAX_OPEN_ENV: "9"}) == 9
    assert rt.max_per_host({rt.MAX_PER_HOST_ENV: "0"}) == 2
    assert rt.max_open({rt.MAX_OPEN_ENV: "lots"}) == 4
    assert rt.reap_horizon({}) == timedelta(hours=3)
    assert rt.reap_horizon({rt.HORIZON_ENV: "14400"}) == timedelta(hours=4)
    # Below Watcher's own two hours of re-issues, a live fetch would be abandoned.
    assert rt.reap_horizon({rt.HORIZON_ENV: "60"}) == timedelta(hours=3)


async def test_a_row_waits_until_watcher_has_applied_the_announcement(session):
    """A command that overtook a swap's announcement would fetch the old URL."""
    item, _ = await _bound(session)
    await announce_info_item(session, item.info_item_id)  # one generation ahead of Watcher

    assert await rt.dispatch(session, environ=ON) == []

    await _applied(session, item)
    assert len(await rt.dispatch(session, environ=ON)) == 1


async def test_an_announcement_never_acknowledged_stops_holding_the_row(session):
    item, _ = await _bound(session)
    await announce_info_item(session, item.info_item_id)
    await session.refresh(item)
    item.announced_at = _now() - rt.ANNOUNCE_GRACE - timedelta(seconds=1)
    await session.flush()

    assert len(await rt.dispatch(session, environ=ON)) == 1


async def test_a_suspended_host_waits_without_taking_a_slot(session):
    held, _ = await _bound(session, host="a.example")
    behind, _ = await _bound(session, host="b.example")
    domain = await _domain(session, "a.example")
    domain.is_active = False
    await session.flush()

    await rt.dispatch(session, environ={**ON, rt.MAX_OPEN_ENV: "1"})

    assert (await _row(session, held)).state == "queued"
    assert (await _row(session, behind)).state == "requested"

    domain.is_active = True
    await session.flush()
    assert len(await rt.dispatch(session, environ=ON)) == 1


async def test_an_archived_item_waits(session):
    item, _ = await _bound(session)
    item.archived_at = _now()
    await session.flush()

    assert await rt.dispatch(session, environ=ON) == []


async def test_a_source_whose_specs_were_emptied_waits(session):
    item, source = await _bound(session)
    source.source_specs = []
    await session.flush()

    assert await rt.dispatch(session, environ=ON) == []
    assert (await _row(session, item)).state == "queued"


async def test_an_open_check_now_holds_the_row(session):
    item, _ = await _bound(session)
    session.add(
        WatchCheckCommand(
            command_id=str(ULID()), info_item_id=item.info_item_id, requested_at=_now()
        )
    )
    await session.flush()

    assert await rt.dispatch(session, environ=ON) == []


async def test_a_failed_retrieval_does_not_hold_the_next_one(session, monkeypatch):
    """A dead link delivers no bytes: its command must not stay open to the timeout."""
    item, _, first = await _requested(session, monkeypatch)
    await apply_watch_status(
        session,
        _status(item, last_attempt_at=first.issued_at + timedelta(seconds=1), health_reason="x"),
    )
    assert (await _row(session, item)).state == "failed"

    retrieval, _ = await rt.request_retrieval(session, item.info_item_id)

    assert retrieval.retrieval_id != first.retrieval_id
    assert retrieval.state == "requested"


# --- 4. the answer rule ---


async def test_a_fetch_issued_after_the_request_answers_it(session, monkeypatch):
    item, source, row = await _requested(session, monkeypatch)

    revision, _ = await record_revision(session, _facts(source, fetched=_now()))

    row = await _row(session, item)
    assert (row.state, row.source_revision_id) == ("retrieved", revision.source_revision_id)
    assert row.retrieved_at is not None
    assert row.closed_at is None


async def test_a_fetch_issued_before_the_request_does_not(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)

    await record_revision(session, _facts(source, fetched=_now() - timedelta(minutes=5)))

    assert (await _row(session, item)).state == "requested"


async def test_unchanged_text_answers_despite_its_old_captured_at(session, monkeypatch):
    """Watcher re-announces the old revision, with its original ``captured_at``."""
    item, source, _ = await _requested(session, monkeypatch)
    old = _now() - timedelta(days=3)
    await record_revision(session, _facts(source, fetched=old))
    assert (await _row(session, item)).state == "requested"

    _, inserted = await record_revision(session, _facts(source, fetched=_now(), captured_at=old))

    assert inserted is False
    assert (await _row(session, item)).state == "retrieved"


async def test_a_scheduled_check_answers_a_queued_row_with_no_command(session):
    item, source = await _bound(session)

    await record_revision(session, _facts(source, fetched=_now()))

    row = await _row(session, item)
    assert (row.state, row.command_id) == ("retrieved", None)


async def test_a_revision_posted_over_http_answers_nothing(session, monkeypatch):
    """It names no fetch and carries no bytes to keep."""
    item, source, _ = await _requested(session, monkeypatch)

    await record_revision(
        session,
        _facts(
            source,
            fetched=_now(),
            command_id=None,
            blob_fingerprint=None,
            content_cache_uri=None,
            content_cache_expires_at=None,
        ),
    )

    assert (await _row(session, item)).state == "requested"


async def test_an_answer_frees_its_slot_for_the_next_row(session, monkeypatch):
    monkeypatch.setenv(rt.MAX_OPEN_ENV, "1")
    _, source, _ = await _requested(session, monkeypatch)
    waiting, _ = await _bound(session, host="b.example")

    await record_revision(session, _facts(source, fetched=_now()))

    assert (await _row(session, waiting)).state == "requested"


async def test_persisted_bytes_keep_the_retrieval(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    monkeypatch.setenv("ARCHIVER_PERSIST_ISSUANCE", "1")
    await record_revision(session, _facts(source, fetched=_now()))
    persist = (await session.execute(select(PersistCommand))).scalar_one()

    await apply_persisted(
        session,
        command_id=persist.command_id,
        content_fingerprint=DIGEST,
        size_bytes=10,
        occurred_at=_now(),
    )

    row = await _row(session, item)
    assert row.state == "kept"
    assert row.closed_at is not None


async def test_bytes_already_kept_are_kept_at_once(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    twin = await _source(session, host="b.example")
    session.add(
        SourceRevision(
            info_source_id=twin.info_source_id,
            content_fingerprint="sha256:" + "9" * 64,
            captured_at=_now(),
            blob_fingerprint=DIGEST,
            persisted_at=_now(),
        )
    )
    await session.flush()

    await record_revision(session, _facts(source, fetched=_now()))

    assert (await _row(session, item)).state == "kept"


# --- 5. refusals, errors, the reaper ---


@pytest.mark.parametrize("reason", ["fetch_open", "unknown_item"])
async def test_a_passing_refusal_requeues_for_a_later_try(session, monkeypatch, reason):
    item, _, row = await _requested(session, monkeypatch)

    await _reject(session, row, reason)

    row = await _row(session, item)
    assert (row.state, row.reason, row.requeues) == ("queued", reason, 1)
    assert row.next_attempt_at > _now()
    assert len(await _outbox(session)) == 1  # not re-sent at once

    row.next_attempt_at = _now() - timedelta(seconds=1)
    await session.flush()
    await rt.dispatch(session)
    row = await _row(session, item)
    assert (row.state, row.reason) == ("requested", None)


async def test_the_tenth_requeue_is_the_last(session, monkeypatch):
    item, _, row = await _requested(session, monkeypatch)
    row.requeues = rt.MAX_REQUEUES
    await session.flush()

    await _reject(session, row, "fetch_open")

    row = await _row(session, item)
    assert (row.state, row.reason) == ("failed", "fetch_open")
    assert str(rt.MAX_REQUEUES) in row.detail


async def test_the_retries_outlast_watchers_own_reissues(session):
    """Watcher holds a silent fetch open for about two hours before it errors."""
    total = sum((rt.retry_delay(n) for n in range(1, rt.MAX_REQUEUES + 1)), timedelta())

    assert rt.retry_delay(1) == timedelta(minutes=1)
    assert total > timedelta(hours=2)


async def test_watchers_own_suspension_holds_the_whole_host(session, monkeypatch):
    item, _, row = await _requested(session, monkeypatch, host="a.example")
    same_host, _ = await _bound(session, host="a.example")
    elsewhere, _ = await _bound(session, host="b.example")

    await _reject(session, row, "domain_suspended")

    row = await _row(session, item)
    assert (row.state, row.reason, row.requeues) == ("queued", "domain_suspended", 0)
    assert (await _row(session, same_host)).state == "queued"
    assert (await _row(session, elsewhere)).state == "requested"


@pytest.mark.parametrize("reason", ["paused", "no_url", "something_new"])
async def test_any_other_refusal_fails_with_its_reason(session, monkeypatch, reason):
    item, _, row = await _requested(session, monkeypatch)

    await _reject(session, row, reason)

    row = await _row(session, item)
    assert (row.state, row.reason) == ("failed", reason)
    assert row.closed_at is not None


async def test_an_operators_rejected_check_touches_no_retrieval(session, monkeypatch):
    item, _, _ = await _requested(session, monkeypatch)
    fact = CheckRejectedEvent(
        occurred_at=_now(),
        event_id=str(ULID()),
        info_item_id=str(item.info_item_id),
        info_source_id=str(ULID()),
        command_id=str(ULID()),
        reason="paused",
    )

    await rt.on_rejection(session, fact)

    assert (await _row(session, item)).state == "requested"


async def test_an_error_after_the_command_fails_the_retrieval(session, monkeypatch):
    item, _, row = await _requested(session, monkeypatch)

    await apply_watch_status(
        session,
        _status(
            item,
            last_attempt_at=row.issued_at + timedelta(seconds=5),
            health_reason="http_status",
            health_status_code=404,
        ),
    )

    row = await _row(session, item)
    assert (row.state, row.reason, row.http_status) == ("failed", "http_status", 404)


@pytest.mark.parametrize(
    ("health", "offset"), [("error", -5), ("ok", 5), ("unknown", 5), ("error", None)]
)
async def test_no_other_status_fails_it(session, monkeypatch, health, offset):
    item, _, row = await _requested(session, monkeypatch)
    attempt = None if offset is None else row.issued_at + timedelta(seconds=offset)

    await apply_watch_status(session, _status(item, health=health, last_attempt_at=attempt))

    assert (await _row(session, item)).state == "requested"


async def test_a_reconcile_ack_sends_the_waiting_row(session, monkeypatch):
    monkeypatch.setenv(rt.ISSUANCE_ENV, "1")
    item, _ = await _bound(session)
    await announce_info_item(session, item.info_item_id)
    await session.refresh(item)

    await apply_watch_status(session, _status(item, health="unknown"))

    assert (await _row(session, item)).state == "requested"


async def test_a_fetch_in_flight_when_the_row_failed_still_answers_it(session, monkeypatch):
    item, source, row = await _requested(session, monkeypatch)
    fetched = _now()
    row.state, row.reason, row.http_status = "failed", "http_status", 503
    row.closed_at = _now() + timedelta(seconds=1)
    await session.flush()

    await record_revision(session, _facts(source, fetched=fetched))

    row = await _row(session, item)
    assert (row.state, row.reason, row.http_status, row.closed_at) == (
        "retrieved",
        None,
        None,
        None,
    )


async def test_a_later_scheduled_success_does_not_reopen_a_failed_row(session, monkeypatch):
    item, source, row = await _requested(session, monkeypatch)
    row.state, row.closed_at = "failed", _now()
    await session.flush()

    await record_revision(session, _facts(source, fetched=_now() + timedelta(hours=1)))

    assert (await _row(session, item)).state == "failed"


async def test_the_reaper_abandons_a_silent_row_and_sends_the_next(session, monkeypatch):
    monkeypatch.setenv(rt.MAX_OPEN_ENV, "1")
    item, _, row = await _requested(session, monkeypatch)
    waiting, _ = await _bound(session, host="b.example")
    row.issued_at = _now() - timedelta(hours=3, minutes=1)
    await session.flush()

    assert await rt.reap_open_retrievals(session) == 1

    row = await _row(session, item)
    assert (row.state, row.reason) == ("abandoned", "no_fact_before_horizon")
    assert (await _row(session, waiting)).state == "requested"


async def test_the_reaper_never_abandons_a_queued_row(session):
    item, _ = await _bound(session)
    row = await _row(session, item)
    row.created_at = _now() - timedelta(days=30)
    await session.flush()

    assert await rt.reap_open_retrievals(session) == 0
    assert (await _row(session, item)).state == "queued"


async def test_bytes_that_expire_unpersisted_fail_the_retrieval(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    revision, _ = await record_revision(session, _facts(source, fetched=_now()))
    session.add(
        PersistCommand(
            command_id=str(ULID()),
            source_revision_id=revision.source_revision_id,
            content_fingerprint=DIGEST,
            blob_uri=revision.content_cache_uri,
            media_type="application/pdf",
            state="failed",
            reason="store_refused",
        )
    )
    await rt.reap_open_retrievals(session)
    assert (await _row(session, item)).state == "retrieved"

    revision.content_cache_expires_at = _now() - timedelta(seconds=1)
    await session.flush()
    await rt.reap_open_retrievals(session)

    row = await _row(session, item)
    assert (row.state, row.reason) == ("failed", "bytes_expired")
    assert "store_refused" in row.detail


async def test_the_reaper_catches_up_a_kept_revision(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    revision, _ = await record_revision(session, _facts(source, fetched=_now()))
    revision.persisted_at = _now()
    await session.flush()

    await rt.reap_open_retrievals(session)

    assert (await _row(session, item)).state == "kept"


async def _broken(*_args, **_kwargs):
    raise RuntimeError("defect")


async def test_a_retrieval_defect_never_costs_the_revision(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    monkeypatch.setattr(rt, "_locked", _broken)

    revision, inserted = await record_revision(session, _facts(source, fetched=_now()))
    await session.commit()

    assert inserted is True
    assert await session.get(SourceRevision, revision.source_revision_id) is not None
    assert (await _row(session, item)).state == "requested"


async def test_a_retrieval_defect_never_costs_the_persist(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    monkeypatch.setenv("ARCHIVER_PERSIST_ISSUANCE", "1")
    await record_revision(session, _facts(source, fetched=_now()))
    persist = (await session.execute(select(PersistCommand))).scalar_one()
    monkeypatch.setattr(rt, "_locked", _broken)

    command = await apply_persisted(
        session,
        command_id=persist.command_id,
        content_fingerprint=DIGEST,
        size_bytes=10,
        occurred_at=_now(),
    )
    await session.commit()

    assert command.state == "persisted"
    assert (await _row(session, item)).state == "retrieved"


async def test_a_retrieval_defect_never_costs_the_status(session, monkeypatch):
    item, _, _ = await _requested(session, monkeypatch)
    monkeypatch.setattr(rt, "_locked", _broken)

    assert await apply_watch_status(session, _status(item, last_attempt_at=_now())) == "applied"
    await session.commit()

    status = await session.get(WatchStatus, item.info_item_id, populate_existing=True)
    assert status.health == "error"


async def test_a_retrieval_defect_never_costs_the_rejection(session, monkeypatch):
    _, _, row = await _requested(session, monkeypatch)
    command_id = row.command_id
    monkeypatch.setattr(rt, "_locked", _broken)

    await _reject(session, row, "fetch_open")
    await session.commit()

    command = await session.get(WatchCheckCommand, command_id, populate_existing=True)
    assert command.rejected_reason == "fetch_open"


async def test_a_failed_dispatch_never_costs_the_answer(session, monkeypatch):
    item, source, _ = await _requested(session, monkeypatch)
    monkeypatch.setattr(rt, "dispatch", _broken)

    await record_revision(session, _facts(source, fetched=_now()))

    assert (await _row(session, item)).state == "retrieved"


async def test_a_failed_dispatch_never_costs_the_failure(session, monkeypatch):
    item, _, row = await _requested(session, monkeypatch)
    monkeypatch.setattr(rt, "dispatch", _broken)

    attempt = row.issued_at + timedelta(minutes=1)
    await apply_watch_status(session, _status(item, last_attempt_at=attempt))

    assert (await _row(session, item)).state == "failed"


async def test_a_failed_dispatch_never_costs_the_requeue(session, monkeypatch):
    item, _, row = await _requested(session, monkeypatch)
    monkeypatch.setattr(rt, "dispatch", _broken)

    await _reject(session, row, "fetch_open")

    assert (await _row(session, item)).state == "queued"


async def test_a_fetch_issued_in_the_asks_own_millisecond_answers_it(session):
    """A command id keeps whole milliseconds, ``created_at`` microseconds."""
    item, source = await _bound(session)
    row = await _row(session, item)
    row.created_at = row.created_at.replace(microsecond=500_900)
    await session.flush()

    await record_revision(
        session, _facts(source, fetched=row.created_at + timedelta(microseconds=50))
    )

    assert (await _row(session, item)).state == "retrieved"


async def test_a_fetch_issued_the_millisecond_before_does_not_answer(session):
    item, source = await _bound(session)
    row = await _row(session, item)
    row.created_at = row.created_at.replace(microsecond=500_000)
    await session.flush()

    await record_revision(
        session, _facts(source, fetched=row.created_at - timedelta(microseconds=50))
    )

    assert (await _row(session, item)).state == "queued"


async def test_two_items_on_one_source_are_answered_by_one_fetch(session):
    first, source = await _bound(session)
    second = await _item(session)
    session.add(
        InfoItemSource(info_item_id=second.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    await rt.queue_retrieval(session, second.info_item_id)

    await record_revision(session, _facts(source, fetched=_now()))

    assert (await _row(session, first)).state == "retrieved"
    assert (await _row(session, second)).state == "retrieved"


# --- the dashboard's read ---


async def test_latest_for_source_is_the_newest_of_that_source_with_its_count(session):
    item, source = await _bound(session)
    first = await _row(session, item)
    first.state = rt.STATE_FAILED
    await session.flush()
    second = await rt.queue_retrieval(session, item.info_item_id)
    other = await _source(session, host="b.example")

    latest, total = await rt.latest_for_source(session, item.info_item_id, source.info_source_id)
    assert (latest.retrieval_id, total) == (second.retrieval_id, 2)
    assert await rt.latest_for_source(session, item.info_item_id, other.info_source_id) == (None, 0)
