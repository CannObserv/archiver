"""Check-now on the Watcher panel (archiver#370, epic #359 A11).

Covers:
  POST /dashboard/info-items/{id}/check-now
  GET  /dashboard/info-items/{id}/watch-check   (the block's poll)
  the #watch-check block inside GET /watcher-section

1. Switch off (D6): no button, both routes 404, nothing enqueued
2. Switch on: the button, the shared Watcher-POST contract, one command +
   one outbox row, requested_by the operator
3. One open command per item (D4): pending disables the button; a POST while
   pending writes nothing and flashes
4. The header (#485): Check now beside Pause/Resume, Restore or the suspended
   note, and alone in no_status; no label, readout or second badge
5. Each rung (D2) through Health and the poll (#485): pending badges Health and
   polls; a poll on the same rung is a 204; a changed rung of the same command
   toasts once, refreshes the section and lands an inert block; no answer keeps
   watching slowly (D5); nothing else ever toasts
6. Not offered on an item outside the announced set
"""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    AppUser,
    ChangesOutboxRow,
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    Retrieval,
    WatchCheckCommand,
    WatchStatus,
)
from src.core.services.watch_check import DEFAULT_TIMEOUT, ENABLED_ENV
from tests.dashboard.conftest import poll_sync_violations, read_flash

_HEADERS = {"X-ExeDev-UserID": "ext-check-now", "X-ExeDev-Email": "check@example.com"}


@pytest.fixture
def check_on(monkeypatch):
    monkeypatch.setenv(ENABLED_ENV, "1")


@pytest.fixture
def check_off(monkeypatch):
    monkeypatch.delenv(ENABLED_ENV, raising=False)


async def _watched(session, bind_source, *, last_full_fetch_at=None, **status) -> InfoItem:
    item = InfoItem(name="check-now item")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=f"check-{item.info_item_id}")
    values = dict(
        info_item_id=item.info_item_id,
        applied_generation=item.announcement_generation,
        applied_active=True,
        health="ok",
        last_full_fetch_at=last_full_fetch_at,
        occurred_at=datetime.now(UTC),
    )
    values.update(status)
    session.add(WatchStatus(**values))
    await session.flush()
    return item


def _command(item: InfoItem, *, ago: timedelta = timedelta(seconds=5), **fields):
    return WatchCheckCommand(
        command_id=str(ULID()),
        info_item_id=item.info_item_id,
        requested_at=datetime.now(UTC) - ago,
        **fields,
    )


async def _retrieval_command(session, item, **command) -> WatchCheckCommand:
    """A command sent for a retrieval of the item's source, not for a click (archiver#714)."""
    row = _command(item, **command)
    session.add(row)
    await session.flush()
    source_id = await session.scalar(
        select(InfoItemSource.info_source_id).where(
            InfoItemSource.info_item_id == item.info_item_id
        )
    )
    session.add(
        Retrieval(
            info_item_id=item.info_item_id,
            info_source_id=source_id,
            state="requested",
            command_id=row.command_id,
            issued_at=row.requested_at,
        )
    )
    await session.flush()
    return row


async def _section(client, item):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watcher-section", headers=_HEADERS
    )


async def _block(client, item):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watch-check", headers=_HEADERS
    )


async def _check_now(client, item):
    return await client.post(
        f"/dashboard/info-items/{item.info_item_id}/check-now", headers=_HEADERS
    )


async def _count(session, column) -> int:
    return (await session.execute(select(func.count(column)))).scalar_one()


# ---------------------------------------------------------------------------
# Switch off: dark (D6)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_switch_off_offers_no_button(client, session, bind_source, check_off):
    item = await _watched(session, bind_source)

    r = await _section(client, item)

    assert r.status_code == 200
    assert "check-now" not in r.text
    assert 'id="watch-check"' not in r.text


@pytest.mark.asyncio
async def test_switch_off_post_is_404_and_enqueues_nothing(client, session, bind_source, check_off):
    item = await _watched(session, bind_source)

    r = await _check_now(client, item)

    assert r.status_code == 404
    assert await _count(session, WatchCheckCommand.command_id) == 0
    assert await _count(session, ChangesOutboxRow.id) == 0


@pytest.mark.asyncio
async def test_switch_off_poll_is_404(client, session, bind_source, check_off):
    item = await _watched(session, bind_source)
    assert (await _block(client, item)).status_code == 404


# ---------------------------------------------------------------------------
# Switch on: the button and the POST
# ---------------------------------------------------------------------------


def _check_button(html: str) -> str:
    """The Check now button's opening tag, up to (not including) its ``>``."""
    return html.split('id="watch-check"')[1].split("<button")[1].split(">")[0]


def _header(html: str) -> str:
    """The panel header's markup: from its start to the first status row."""
    start = html.index("watch-panel__header")
    return html[start : html.index('class="detail-row"', start)]


@pytest.mark.asyncio
async def test_the_button_follows_the_watcher_post_contract(client, session, bind_source, check_on):
    item = await _watched(session, bind_source)

    r = await _section(client, item)

    assert 'id="watch-check"' in r.text
    assert f'hx-post="/dashboard/info-items/{item.info_item_id}/check-now"' in r.text
    block = r.text[r.text.index('id="watch-check"') :]
    assert 'hx-swap="none"' in block
    assert "watcher-heading" in block
    assert "Check now" in block
    # Never checked: no poll.
    assert "every " not in block
    # #watcher-section is the live region; a region inserted fresh is not
    # reliably announced (#370 CR 4). The toasts are the announcement (#485).
    assert "aria-live" not in block[: block.index("</form>")]


@pytest.mark.asyncio
async def test_check_now_sits_in_the_header_beside_pause(client, session, bind_source, check_on):
    """#485: the same kind of action as Pause/Resume, so the same place (#181)."""
    item = await _watched(session, bind_source)

    header = _header((await _section(client, item)).text)

    assert "toggle-watch-active" in header
    assert 'id="watch-check"' in header
    assert header.index("toggle-watch-active") < header.index('id="watch-check"')


@pytest.mark.asyncio
async def test_no_label_readout_or_second_badge(client, session, bind_source, check_on):
    """#485: Health carries the outcome; the block is a button and nothing else."""
    item = await _watched(session, bind_source, last_full_fetch_at=datetime.now(UTC))
    session.add(_command(item, ago=timedelta(minutes=1)))
    await session.flush()

    html = (await _section(client, item)).text

    assert ">Check now</span>" not in html
    assert "Checked " not in html
    assert html.count("badge--success") == 1  # Health's own OK, once


@pytest.mark.asyncio
async def test_no_status_has_a_header_holding_check_now_alone(
    client, session, bind_source, check_on
):
    """Announced, never reported: no toggle (it cannot name its effect), but a
    check is exactly how to get Watcher's first report."""
    item = InfoItem(name="check-now no status")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=f"check-nostatus-{item.info_item_id}")
    await session.flush()

    html = (await _section(client, item)).text

    assert "NO STATUS YET" in html
    header = _header(html)
    assert 'id="watch-check"' in header
    assert "toggle-watch-active" not in header


@pytest.mark.asyncio
async def test_a_check_in_flight_holds_the_first_report_poll_back(
    client, session, bind_source, check_on
):
    """archiver#613 CR 1: both polls wait on Watcher's first frame. Had the report
    poll's swap landed first, Check now would re-render already done and its
    "Checked" toast - the outcome the operator asked for - would never fire."""
    item = InfoItem(name="check-now beside the report poll", watch_active=True)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=f"check-report-poll-{item.info_item_id}")
    item.announced_at = datetime.now(UTC) - timedelta(seconds=5)
    session.add(_command(item))
    await session.flush()

    html = (await _section(client, item)).text

    assert "NO STATUS YET" in html
    assert "Check pending" in html
    assert 'id="watch-report-poll"' not in html


@pytest.mark.asyncio
async def test_a_check_in_flight_holds_the_adoption_poll_back(
    client, session, bind_source, check_on
):
    """archiver#618, on #613 CR 1's terms: a swap landing as the check's answer
    does would render the check already done, and its "Checked" toast never fires."""
    item = await _watched(session, bind_source)
    item.announcement_generation, item.announced_at = 2, datetime.now(UTC) - timedelta(seconds=5)
    status = await session.get(WatchStatus, item.info_item_id)
    status.applied_generation = 1
    session.add(_command(item))
    await session.flush()

    html = (await _section(client, item)).text

    assert "Check pending" in html
    assert "drift" in html
    assert 'id="watch-adoption-poll"' not in html


@pytest.mark.asyncio
async def test_no_status_with_the_switch_off_renders_no_empty_header(
    client, session, bind_source, check_off
):
    item = InfoItem(name="check-off no status")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=f"check-off-nostatus-{item.info_item_id}")
    await session.flush()

    assert "watch-panel__header" not in (await _section(client, item)).text


@pytest.mark.asyncio
async def test_an_archived_item_keeps_check_now_beside_restore(
    client, session, bind_source, check_on
):
    """The gates are #370's, unchanged: has_active_source, not archive state."""
    item = await _watched(session, bind_source)
    item.archived_at = datetime.now(UTC)
    await session.flush()

    header = _header((await _section(client, item)).text)

    assert "/restore" in header
    assert 'id="watch-check"' in header
    # archiver#603: beside Restore, but disabled - Watcher refuses an archived item.
    assert _check_button(header).endswith(" disabled")


@pytest.mark.asyncio
async def test_a_suspended_host_keeps_check_now_beside_its_note(
    client, session, bind_source, check_on
):
    host = "check-suspended.example.test"
    session.add(Domain(name=host, is_active=False))
    item = InfoItem(name="check-suspended")
    session.add(item)
    await session.flush()
    src = await bind_source(session, item, slug=f"check-suspended-{item.info_item_id}")
    src.domain_name = host
    session.add(
        WatchStatus(
            info_item_id=item.info_item_id,
            applied_generation=item.announcement_generation,
            applied_active=False,
            health="ok",
            occurred_at=datetime.now(UTC),
        )
    )
    await session.flush()

    header = _header((await _section(client, item)).text)

    assert "is suspended" in header
    assert 'id="watch-check"' in header
    assert _check_button(header).endswith(" disabled")


@pytest.mark.asyncio
async def test_post_enqueues_one_command_for_the_operator(client, session, bind_source, check_on):
    item = await _watched(session, bind_source)

    r = await _check_now(client, item)

    assert r.status_code == 200
    assert "watcherUpdated" in json.loads(r.headers["HX-Trigger"])
    [command] = (await session.execute(select(WatchCheckCommand))).scalars().all()
    [outbox] = (await session.execute(select(ChangesOutboxRow))).scalars().all()
    assert outbox.topic == "info.watch-check"
    assert outbox.payload["command_id"] == command.command_id
    user = (
        await session.execute(select(AppUser).where(AppUser.external_id == "ext-check-now"))
    ).scalar_one()
    assert command.requested_by == user.id


@pytest.mark.asyncio
async def test_post_toasts_check_requested(client, session, bind_source, check_on):
    """#485: the first toast of the unwinding; transient, as a request is no outcome."""
    item = await _watched(session, bind_source)

    r = await _check_now(client, item)

    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "info"
    assert "Check requested" in flash["body"]
    assert r.text == ""


@pytest.mark.asyncio
async def test_post_while_pending_writes_nothing_and_flashes(
    client, session, bind_source, check_on
):
    item = await _watched(session, bind_source)
    session.add(_command(item))
    await session.flush()

    r = await _check_now(client, item)

    assert r.status_code == 200
    assert await _count(session, WatchCheckCommand.command_id) == 1
    assert await _count(session, ChangesOutboxRow.id) == 0
    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "warning"
    assert "already pending" in flash["body"]


@pytest.mark.asyncio
async def test_post_for_an_unknown_item_is_404(client, check_on):
    r = await client.post(f"/dashboard/info-items/{ULID()}/check-now", headers=_HEADERS)
    assert r.status_code == 404


# ---------------------------------------------------------------------------
# The ladder, rendered: Health carries it (#485), the block only polls
# ---------------------------------------------------------------------------


async def _poll(client, item, *, command, shown):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watch-check",
        params={"command": command, "shown": shown},
        headers=_HEADERS,
    )


def _health_cell(html: str) -> str:
    start = html.index(">Health<")
    return html[start : html.index("detail-grid__item", start)]


@pytest.mark.asyncio
async def test_pending_disables_the_button_and_polls(client, session, bind_source, check_on):
    item = await _watched(session, bind_source)
    command = _command(item)
    session.add(command)
    await session.flush()

    for r in (await _section(client, item), await _block(client, item)):
        assert r.status_code == 200
        block = r.text[r.text.index('id="watch-check"') :]
        assert (
            f'hx-get="/dashboard/info-items/{item.info_item_id}/watch-check'
            f'?command={command.command_id}&amp;shown=pending"'
        ) in block
        assert 'hx-trigger="every 5s"' in block
        assert "disabled" in block
    # The block's own response is the poll fragment the #220 rules hold to.
    assert poll_sync_violations((await _block(client, item)).text, "watch-check") == []


@pytest.mark.asyncio
async def test_health_shows_the_check_in_flight(client, session, bind_source, check_on):
    item = await _watched(session, bind_source)
    session.add(_command(item))
    await session.flush()

    cell = _health_cell((await _section(client, item)).text)

    assert "badge--info" in cell
    assert "Check pending" in cell


@pytest.mark.asyncio
async def test_health_shows_no_pending_badge_once_done(client, session, bind_source, check_on):
    item = await _watched(session, bind_source, last_full_fetch_at=datetime.now(UTC))
    session.add(_command(item, ago=timedelta(minutes=1)))
    await session.flush()

    assert "Check pending" not in (await _section(client, item)).text


@pytest.mark.asyncio
async def test_a_poll_that_finds_the_same_rung_answers_204(client, session, bind_source, check_on):
    """No swap, no trigger: the `every` timer runs on, and nothing toasts."""
    item = await _watched(session, bind_source)
    command = _command(item)
    session.add(command)
    await session.flush()

    r = await _poll(client, item, command=command.command_id, shown="pending")

    assert r.status_code == 204
    assert "HX-Trigger" not in r.headers


@pytest.mark.asyncio
async def test_the_terminal_poll_toasts_refreshes_the_section_and_stops(
    client, session, bind_source, check_on
):
    """#485 observation 1: the swap that lands the rung now refreshes the section."""
    item = await _watched(session, bind_source, last_full_fetch_at=datetime.now(UTC))
    command = _command(item, ago=timedelta(minutes=1))
    session.add(command)
    await session.flush()

    r = await _poll(client, item, command=command.command_id, shown="pending")

    assert r.status_code == 200
    triggers = read_flash(r)
    assert "watcherUpdated" in triggers
    assert triggers["showFlash"]["level"] == "success"
    assert "OK" in triggers["showFlash"]["body"]
    assert 'id="watch-check"' in r.text
    assert "every " not in r.text  # inert on receipt: no second tick sees `pending`
    assert "disabled" not in r.text


@pytest.mark.asyncio
async def test_done_with_an_error_toasts_the_reason_and_code(
    client, session, bind_source, check_on
):
    item = await _watched(
        session,
        bind_source,
        last_full_fetch_at=datetime.now(UTC),
        health="error",
        health_reason="http_status",
        health_status_code=503,
    )
    command = _command(item, ago=timedelta(minutes=1))
    session.add(command)
    await session.flush()

    flash = read_flash(await _poll(client, item, command=command.command_id, shown="pending"))
    assert flash["showFlash"]["level"] == "warning"
    assert "http_status · 503" in flash["showFlash"]["body"]


@pytest.mark.asyncio
async def test_a_dead_link_says_why_and_frees_the_button(client, session, bind_source, check_on):
    """archiver#730: no bytes arrive, so only the failed attempt says the check ended."""
    item = await _watched(
        session,
        bind_source,
        last_full_fetch_at=datetime.now(UTC) - timedelta(days=1),
        last_attempt_at=datetime.now(UTC),
        health="error",
        health_reason="http_status",
        health_status_code=404,
    )
    command = _command(item)
    session.add(command)
    await session.flush()

    r = await _poll(client, item, command=command.command_id, shown="pending")

    triggers = read_flash(r)
    assert "watcherUpdated" in triggers
    assert triggers["showFlash"]["level"] == "warning"
    assert "http_status · 404" in triggers["showFlash"]["body"]
    assert "disabled" not in r.text
    assert "every " not in r.text

    html = (await _section(client, item)).text
    assert "Check pending" not in _health_cell(html)
    assert "disabled" not in _check_button(html)


@pytest.mark.asyncio
async def test_a_rejection_after_a_failed_fetch_toasts_nothing_more(
    client, session, bind_source, check_on
):
    """archiver#730: a scheduled fetch open at the click fails, then Watcher's slower
    ``fetch_open`` lands. The page toasted done and stopped polling, so nothing repeats."""
    item = await _watched(
        session,
        bind_source,
        last_attempt_at=datetime.now(UTC),
        health="error",
        health_reason="http_status",
        health_status_code=404,
    )
    command = _command(item)
    session.add(command)
    await session.flush()

    done = await _poll(client, item, command=command.command_id, shown="pending")
    assert read_flash(done)["showFlash"]["body"].startswith("Check done")
    assert "hx-trigger" not in done.text

    command.rejected_reason = "fetch_open"
    command.rejected_at = datetime.now(UTC)
    await session.flush()

    section = await _section(client, item)
    assert "HX-Trigger" not in section.headers
    assert "Check pending" not in _health_cell(section.text)
    assert "disabled" not in _check_button(section.text)
    assert "watch-check?command=" not in section.text


@pytest.mark.asyncio
async def test_rejected_toasts_the_reason_verbatim(client, session, bind_source, check_on):
    item = await _watched(session, bind_source)
    command = _command(item, rejected_reason="some_future_token", rejected_at=datetime.now(UTC))
    session.add(command)
    await session.flush()

    r = await _poll(client, item, command=command.command_id, shown="pending")

    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "warning"
    assert "some_future_token" in flash["body"]
    assert "every " not in r.text
    assert "disabled" not in r.text


@pytest.mark.asyncio
async def test_no_answer_toasts_once_and_keeps_watching_slowly(
    client, session, bind_source, check_on
):
    item = await _watched(session, bind_source)
    command = _command(item, ago=DEFAULT_TIMEOUT + timedelta(minutes=1))
    session.add(command)
    await session.flush()

    r = await _poll(client, item, command=command.command_id, shown="pending")

    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "warning"
    assert "info.watch-check.dlq" in flash["body"]
    assert "shown=no_answer" in r.text
    assert 'hx-trigger="every 30s"' in r.text
    assert "disabled" not in r.text  # a new click is allowed (D4)

    again = await _poll(client, item, command=command.command_id, shown="no_answer")
    assert again.status_code == 204


@pytest.mark.asyncio
async def test_a_late_completion_after_no_answer_still_toasts(
    client, session, bind_source, check_on
):
    """D5: no answer is not a verdict."""
    item = await _watched(session, bind_source, last_full_fetch_at=datetime.now(UTC))
    command = _command(item, ago=DEFAULT_TIMEOUT + timedelta(minutes=5))
    session.add(command)
    await session.flush()

    r = await _poll(client, item, command=command.command_id, shown="no_answer")

    assert read_flash(r)["showFlash"]["level"] == "success"


@pytest.mark.parametrize("render", ["section", "block"])
@pytest.mark.asyncio
async def test_a_render_that_is_not_the_poll_never_toasts(
    client, session, bind_source, check_on, render
):
    """A reload, a watcherUpdated re-render, or a GET without the poll's
    params shows the rung and never replays its toast."""
    item = await _watched(session, bind_source, last_full_fetch_at=datetime.now(UTC))
    session.add(_command(item, ago=timedelta(minutes=1)))
    await session.flush()

    r = await (_section if render == "section" else _block)(client, item)

    assert "showFlash" not in r.headers.get("HX-Trigger", "")


@pytest.mark.asyncio
async def test_a_poll_for_a_superseded_command_refreshes_without_a_toast(
    client, session, bind_source, check_on
):
    """Another tab clicked after this one's no answer: the new command is not
    the one this page watched, so it says nothing and re-reads."""
    item = await _watched(session, bind_source)
    session.add(_command(item))
    await session.flush()

    r = await _poll(client, item, command=str(ULID()), shown="no_answer")

    assert r.status_code == 200
    triggers = read_flash(r)
    assert "watcherUpdated" in triggers
    assert "showFlash" not in triggers


@pytest.mark.asyncio
async def test_not_offered_outside_the_announced_set(client, session, check_on):
    item = InfoItem(name="unbound")
    session.add(item)
    await session.flush()

    r = await _section(client, item)

    assert "Nothing to fetch" in r.text
    assert 'id="watch-check"' not in r.text


# ---------------------------------------------------------------------------
# archiver#714 D2 - watching has no say; archived and a suspended host stop it
# ---------------------------------------------------------------------------


async def _stop(session, item, by: str) -> str:
    """Archive the item or suspend its host; return the refusal the operator reads."""
    if by == "archived":
        item.archived_at = datetime.now(UTC)
        reason = "Archived: restore the item to check it."
    else:
        source = (
            await session.execute(
                select(InfoSource)
                .join(InfoItemSource, InfoItemSource.info_source_id == InfoSource.info_source_id)
                .where(InfoItemSource.info_item_id == item.info_item_id)
            )
        ).scalar_one()
        source.domain_name = "suspended.example.test"
        session.add(Domain(name="suspended.example.test", is_active=False))
        reason = "Host suspended: resume the host to check it."
    await session.flush()
    return reason


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("watch_active", "applied_active"),
    [(True, True), (False, False), (False, True), (True, False)],
)
async def test_an_item_can_be_checked_watched_or_not(
    client, session, bind_source, check_on, watch_active, applied_active
):
    item = await _watched(session, bind_source, applied_active=applied_active)
    item.watch_active = watch_active
    await session.flush()

    header = _header((await _section(client, item)).text)
    r = await _check_now(client, item)

    assert "disabled" not in _check_button(header)
    assert read_flash(r)["showFlash"]["body"].startswith("Check requested")
    assert await _count(session, WatchCheckCommand.command_id) == 1
    assert item.watch_active is watch_active, "a check never starts or stops watching"


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["archived", "suspended"])
async def test_a_stopped_item_is_disabled_without_a_stated_reason(
    client, session, bind_source, check_on, by
):
    """The state beside it says why; the operator found the line redundant (#603)."""
    item = await _watched(session, bind_source, applied_active=False)
    reason = await _stop(session, item, by)

    header = _header((await _section(client, item)).text)

    button = _check_button(header)
    assert button.endswith(" disabled")
    assert "aria-describedby" not in button
    assert reason not in header


@pytest.mark.asyncio
@pytest.mark.parametrize("by", ["archived", "suspended"])
async def test_post_on_a_stopped_item_sends_nothing_and_says_why(
    client, session, bind_source, check_on, by
):
    """A stale tab or a script. Only Archiver knows either fact: Watcher would run it."""
    item = await _watched(session, bind_source, applied_active=False)
    reason = await _stop(session, item, by)

    r = await _check_now(client, item)

    assert r.status_code == 200
    assert await _count(session, WatchCheckCommand.command_id) == 0
    assert await _count(session, ChangesOutboxRow.id) == 0
    assert read_flash(r)["showFlash"] == {"level": "warning", "body": reason}
    assert "watcherUpdated" in json.loads(r.headers["HX-Trigger"])


@pytest.mark.asyncio
async def test_the_controls_own_poll_renders_it_disabled_while_archived(
    client, session, bind_source, check_on
):
    """The poll re-renders the control alone: it must not re-enable a blocked button."""
    item = await _watched(session, bind_source, applied_active=False)
    session.add(_command(item, rejected_reason="fetch_open", rejected_at=datetime.now(UTC)))
    await _stop(session, item, "archived")

    r = await _block(client, item)

    assert r.status_code == 200, "an unparameterised read always answers the control"
    assert _check_button(r.text).endswith(" disabled")


# ---------------------------------------------------------------------------
# A retrieval's command: labelled as one, no toast, Check now still held (#714)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_retrieval_in_flight_is_named_and_holds_check_now(
    client, session, bind_source, check_on
):
    item = await _watched(session, bind_source)
    command = await _retrieval_command(session, item)

    html = (await _section(client, item)).text

    assert "Retrieval in flight" in _health_cell(html)
    assert "Check pending" not in html
    block = html[html.index('id="watch-check"') :]
    assert f"?command={command.command_id}&amp;shown=pending" in block
    assert "disabled" in block[: block.index("Check now")]


@pytest.mark.asyncio
async def test_a_retrieval_in_flight_is_named_before_the_first_report(
    client, session, bind_source, check_on
):
    item = InfoItem(name="retrieval before the first report", watch_active=True)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=f"retrieval-first-{item.info_item_id}")
    item.announced_at = datetime.now(UTC) - timedelta(seconds=5)
    await _retrieval_command(session, item)

    html = (await _section(client, item)).text

    assert "NO STATUS YET" in html
    assert "Retrieval in flight" in html
    assert "Check pending" not in html
    # Nothing to toast, so nothing for the report poll to cost.
    assert 'id="watch-report-poll"' in html


@pytest.mark.asyncio
async def test_a_retrieval_in_flight_leaves_the_adoption_poll_running(
    client, session, bind_source, check_on
):
    item = await _watched(session, bind_source)
    item.announcement_generation, item.announced_at = 2, datetime.now(UTC) - timedelta(seconds=5)
    status = await session.get(WatchStatus, item.info_item_id)
    status.applied_generation = 1
    await _retrieval_command(session, item)

    assert 'id="watch-adoption-poll"' in (await _section(client, item)).text


@pytest.mark.asyncio
async def test_a_finished_retrieval_refreshes_the_section_without_a_toast(
    client, session, bind_source, check_on
):
    item = await _watched(session, bind_source, last_full_fetch_at=datetime.now(UTC))
    command = await _retrieval_command(session, item, ago=timedelta(minutes=1))

    r = await _poll(client, item, command=command.command_id, shown="pending")

    triggers = read_flash(r)
    assert "watcherUpdated" in triggers
    assert "showFlash" not in triggers
    assert "every " not in r.text
    assert "disabled" not in r.text


@pytest.mark.asyncio
async def test_a_failed_retrieval_frees_check_now_at_once(client, session, bind_source, check_on):
    """A dead link delivers no bytes, so ``last_full_fetch_at`` never moves."""
    item = await _watched(session, bind_source, health="error", health_reason="http_status")
    command = await _retrieval_command(session, item, ago=timedelta(minutes=1))
    retrieval = await session.scalar(
        select(Retrieval).where(Retrieval.command_id == command.command_id)
    )
    retrieval.state, retrieval.closed_at = "failed", datetime.now(UTC)
    await session.flush()

    html = (await _section(client, item)).text
    assert "Retrieval in flight" not in html
    assert "disabled" not in html[html.index('id="watch-check"') : html.index("Check now")]

    r = await _poll(client, item, command=command.command_id, shown="pending")
    assert "watcherUpdated" in read_flash(r)
    assert "every " not in r.text


@pytest.mark.asyncio
async def test_check_now_during_a_retrieval_says_so(client, session, bind_source, check_on):
    """A stale tab: the button was live when it rendered."""
    item = await _watched(session, bind_source)
    await _retrieval_command(session, item)

    flash = read_flash(await _check_now(client, item))["showFlash"]

    assert await _count(session, WatchCheckCommand.command_id) == 1
    assert await _count(session, ChangesOutboxRow.id) == 0
    assert flash["level"] == "warning"
    assert "retrieval" in flash["body"]
