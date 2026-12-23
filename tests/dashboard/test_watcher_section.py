"""Tests for the Section 3 Watcher panel (GET /watcher-section).

Covers:
  GET  /dashboard/info-items/{id}/watcher-section
  HX-Trigger: watcherUpdated on the surviving control-plane actions

The panel's *render* went local in archiver#151; archiver#142 removed the SDK
its action buttons still rode, so nothing here mocks a Watcher client any more.
The state key moved with it: a panel is `watching` because the item is in the
announced set (an active binding whose source carries non-empty specs), not
because a `watcher_item_id` was once written. Hence `bind_source` on every test
that expects a watched state - an unbound item is `not_watching` by definition.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    SourceRevision,
    WatchStatus,
)
from src.dashboard.routes import info_items as info_items_routes
from tests.dashboard.conftest import read_flash

_HEADERS = {"X-ExeDev-UserID": "ext-section", "X-ExeDev-Email": "section@example.com"}
_STATUS_TS = datetime(2026, 6, 11, 11, 0, tzinfo=UTC)


def _seed_status(session, item: InfoItem, **overrides) -> None:
    """Seed the local watch_status cache the panel renders from (archiver#151)."""
    defaults = dict(
        info_item_id=item.info_item_id,
        applied_generation=item.announcement_generation,
        applied_active=True,
        applied_interval=None,
        last_attempt_at=_STATUS_TS,
        last_observed_at=_STATUS_TS,
        health="ok",
        occurred_at=_STATUS_TS,
    )
    defaults.update(overrides)
    session.add(WatchStatus(**defaults))


async def _section(client, item: InfoItem):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watcher-section",
        headers=_HEADERS,
    )


# ---------------------------------------------------------------------------
# GET /watcher-section - not watching (outside the announced set)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_watcher_section_not_watching_when_unbound(client, session):
    """No active binding → not in the announced set → not watched.

    Before archiver#142 this keyed on `watcher_item_id`. The distinction matters:
    an unbound item never reaches Watcher at all, so `not_watching` is now a
    statement about the registry rather than about a remote row.
    """
    item = InfoItem(name="section-not-watching")
    session.add(item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "watcher-section" in r.text
    assert "Nothing to fetch" in r.text
    # The provisioning affordance is gone - watching is a consequence, not an action.
    assert "begin-watching" not in r.text
    # ...replaced by a statement of what would close the gap.
    assert "bind an active source" in r.text


@pytest.mark.asyncio
async def test_watcher_section_not_watching_when_bound_source_has_no_specs(
    client, session, bind_source
):
    """Bound but unannounceable is the other half of the gate.

    A source with empty `source_specs` is announced as a *tombstone*, so the item
    is not watched even though a binding exists. The panel must agree with the
    announcement rather than with the binding alone.
    """
    item = InfoItem(name="section-specless")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-specless", specs=[])
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "Nothing to fetch" in r.text


# ---------------------------------------------------------------------------
# GET /watcher-section - watching
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_watcher_section_watching_shows_details(client, session, bind_source):
    item = InfoItem(name="section-watching")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-watching")
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "watcher-section" in r.text
    # Health badge
    assert "OK" in r.text
    # The URL and the Watcher deeplink moved off the section (#62): URL lives in
    # the Information Sources section. The deeplink itself retired in #142.
    assert "https://example.com/page" not in r.text
    assert "View in Watcher" not in r.text
    # The SDK-backed actions are gone; the local control plane remains.
    assert "check-now" not in r.text
    assert "resync-watcher" not in r.text
    assert "toggle-watch-active" in r.text
    assert "Stop watching" in r.text


@pytest.mark.asyncio
async def test_watcher_section_unwatched_offers_start(client, session, bind_source):
    item = InfoItem(name="section-unwatched")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-unwatched")
    _seed_status(session, item, applied_active=False)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "toggle-watch-active" in r.text
    assert "Start watching" in r.text
    assert "Not watched" in r.text


@pytest.mark.asyncio
async def test_toggle_absent_without_an_announceable_source(client, session, bind_source):
    """Announcing a change for an unannounceable item burns a generation for
    nothing (CR round 1, finding 3) - so the control is withheld, not merely
    ineffective."""
    item = InfoItem(name="section-toggle-gated")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-toggle-gated", specs=[])
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "toggle-watch-active" not in r.text


# ---------------------------------------------------------------------------
# GET /watcher-section - no status yet: the fourth state (archiver#151)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_watcher_section_no_status_yet(client, session, bind_source):
    """Announced, but Watcher has never reported. Distinct from both
    `not_watching` and `watching` - #151's contract, unchanged by #142."""
    item = InfoItem(name="section-silent")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-silent")
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "NO STATUS YET" in r.text
    assert "Not watched" not in r.text
    assert "Nothing to fetch" not in r.text


async def _no_status(
    session, bind_source, slug: str, *, watch_active, announced_ago=None, host=None
):
    """Announced ``announced_ago`` (None: never stamped); Watcher has never reported."""
    item = InfoItem(name=slug, watch_active=watch_active)
    session.add(item)
    await session.flush()
    src = await bind_source(session, item, slug=slug)
    if host is not None:
        src.domain_name = host
    item.announced_at = None if announced_ago is None else datetime.now(UTC) - announced_ago
    await session.flush()
    return item


def _header(html: str) -> str:
    return html.split('class="watch-panel__header"')[1].split("</div>")[0]


@pytest.mark.asyncio
async def test_an_item_registered_unwatched_offers_start_before_any_report(
    client, session, bind_source
):
    """archiver#613: the wizard's redirect renders before Watcher's first frame. A
    paused registration was a dead end - no toggle, and Check now said to resume."""
    item = await _no_status(session, bind_source, "nostatus-unwatched", watch_active=False)

    r = await _section(client, item)

    assert "NO STATUS YET" in r.text
    header = _header(r.text)
    assert "toggle-watch-active" in header
    assert 'name="active" value="true"' in header
    assert ">Start watching<" in header


@pytest.mark.asyncio
async def test_a_watched_item_offers_stop_before_any_report(client, session, bind_source):
    item = await _no_status(session, bind_source, "nostatus-active", watch_active=True)

    header = _header((await _section(client, item)).text)

    assert 'name="active" value="false"' in header
    assert ">Stop watching<" in header


@pytest.mark.asyncio
async def test_no_toggle_before_any_report_when_nothing_was_chosen(client, session, bind_source):
    """#151's rule where it still holds: with no announced opinion, neither label is true."""
    item = await _no_status(session, bind_source, "nostatus-none", watch_active=None)

    r = await _section(client, item)

    assert "NO STATUS YET" in r.text
    assert "toggle-watch-active" not in r.text


@pytest.mark.asyncio
async def test_no_toggle_before_any_report_on_a_suspended_host(client, session, bind_source):
    host = "suspended-nostatus-toggle.example.test"
    session.add(Domain(name=host, is_active=False))
    item = await _no_status(
        session, bind_source, "nostatus-suspended", watch_active=True, host=host
    )

    r = await _section(client, item)

    assert "toggle-watch-active" not in r.text


@pytest.mark.asyncio
async def test_no_toggle_before_any_report_on_an_archived_item(client, session, bind_source):
    item = await _no_status(session, bind_source, "nostatus-archived", watch_active=False)
    item.archived_at = _STATUS_TS
    await session.flush()

    r = await _section(client, item)

    assert "toggle-watch-active" not in r.text


async def _report_poll(client, item: InfoItem):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watcher-section?awaiting=report",
        headers=_HEADERS,
    )


@pytest.mark.asyncio
async def test_no_status_renders_a_poll_for_the_first_report(client, session, bind_source):
    """archiver#613: the panel moves to `watching` without a reload."""
    item = await _no_status(
        session, bind_source, "report-poll", watch_active=False, announced_ago=timedelta(seconds=5)
    )

    r = await _section(client, item)

    poll = r.text.split('id="watch-report-poll"')[1].split(">")[0]
    url = f"/dashboard/info-items/{item.info_item_id}/watcher-section?awaiting=report"
    assert f'hx-get="{url}"' in poll
    assert 'hx-trigger="every ' in poll
    assert 'hx-target="#watcher-section"' in poll
    assert 'hx-swap="outerHTML"' in poll


@pytest.mark.asyncio
async def test_no_report_poll_past_the_drift_window(client, session, bind_source):
    """An item Watcher never reports on (a dormant bus, a lost frame) mustn't poll forever."""
    item = await _no_status(
        session,
        bind_source,
        "report-stale",
        watch_active=False,
        announced_ago=timedelta(minutes=20),
    )
    assert "watch-report-poll" not in (await _section(client, item)).text


@pytest.mark.asyncio
async def test_the_report_poll_is_a_204_until_watcher_reports(client, session, bind_source):
    item = await _no_status(
        session, bind_source, "report-204", watch_active=False, announced_ago=timedelta(seconds=5)
    )

    r = await _report_poll(client, item)

    assert r.status_code == 204
    assert r.text == ""


@pytest.mark.asyncio
async def test_the_report_poll_answers_the_section_once_watcher_reports(
    client, session, bind_source
):
    item = await _no_status(
        session,
        bind_source,
        "report-landed",
        watch_active=False,
        announced_ago=timedelta(seconds=5),
    )
    _seed_status(session, item, applied_active=False, health="unknown")
    await session.flush()

    r = await _report_poll(client, item)

    assert r.status_code == 200
    assert 'id="watcher-section"' in r.text
    assert "NO STATUS YET" not in r.text
    assert "watch-report-poll" not in r.text
    assert ">Start watching<" in _header(r.text)
    # Not an outcome the operator asked for: the swap shows it, nothing toasts.
    assert "HX-Trigger" not in r.headers


@pytest.mark.asyncio
async def test_the_report_poll_answers_the_section_once_its_window_closes(
    client, session, bind_source
):
    """Past the window the answer carries no poll, so the page stops asking."""
    item = await _no_status(
        session,
        bind_source,
        "report-closed",
        watch_active=False,
        announced_ago=timedelta(minutes=20),
    )

    r = await _report_poll(client, item)

    assert r.status_code == 200
    assert "NO STATUS YET" in r.text
    assert "watch-report-poll" not in r.text


# ---------------------------------------------------------------------------
# archiver#618 - a re-announcement polls until Watcher adopts it
# ---------------------------------------------------------------------------


async def _lagging(session, bind_source, slug: str, *, announced_ago=timedelta(seconds=1)):
    """Re-announced ``announced_ago`` (a cadence edit); Watcher still reports the last one."""
    item = InfoItem(name=slug, watch_spec={"schema_version": 1, "interval": "45m"})
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=slug)
    item.announcement_generation, item.announced_at = 2, datetime.now(UTC) - announced_ago
    _seed_status(session, item, applied_generation=1, applied_interval="1h")
    await session.flush()
    return item


async def _adoption_poll(client, item: InfoItem):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watcher-section?awaiting=adoption",
        headers=_HEADERS,
    )


@pytest.mark.asyncio
async def test_a_lagging_announcement_renders_a_poll_aimed_at_the_section(
    client, session, bind_source
):
    item = await _lagging(session, bind_source, "adopt-rendered")

    r = await _section(client, item)

    poll = r.text.split('id="watch-adoption-poll"')[1].split(">")[0]
    url = f"/dashboard/info-items/{item.info_item_id}/watcher-section?awaiting=adoption"
    assert f'hx-get="{url}"' in poll
    assert 'hx-trigger="every ' in poll
    assert "[x-show=editing]" in poll
    assert 'hx-target="#watcher-section"' in poll
    assert 'hx-swap="outerHTML"' in poll


@pytest.mark.asyncio
async def test_no_adoption_poll_in_sync(client, session, bind_source):
    r = await _watching_with(client, session, bind_source, "adopt-none")
    assert "watch-adoption-poll" not in r.text


@pytest.mark.asyncio
async def test_no_adoption_poll_past_the_drift_window(client, session, bind_source):
    item = await _lagging(session, bind_source, "adopt-stale", announced_ago=timedelta(minutes=20))
    assert "watch-adoption-poll" not in (await _section(client, item)).text


@pytest.mark.asyncio
async def test_the_adoption_poll_is_a_204_until_watcher_adopts(client, session, bind_source):
    item = await _lagging(session, bind_source, "adopt-204")

    r = await _adoption_poll(client, item)

    assert r.status_code == 204
    assert r.text == ""


@pytest.mark.asyncio
async def test_the_adoption_poll_answers_the_section_once_watcher_adopts(
    client, session, bind_source
):
    item = await _lagging(session, bind_source, "adopt-landed")
    status = await session.get(WatchStatus, item.info_item_id)
    status.applied_generation = item.announcement_generation
    status.applied_interval = "45m"
    await session.flush()

    r = await _adoption_poll(client, item)

    assert r.status_code == 200
    assert 'id="watcher-section"' in r.text
    assert "watch-adoption-poll" not in r.text
    assert "~45 min" in r.text
    # The swap shows it; the save already toasted.
    assert "HX-Trigger" not in r.headers


@pytest.mark.asyncio
async def test_the_adoption_poll_answers_the_section_once_its_window_closes(
    client, session, bind_source
):
    item = await _lagging(session, bind_source, "adopt-closed", announced_ago=timedelta(minutes=20))

    r = await _adoption_poll(client, item)

    assert r.status_code == 200
    assert "watch-adoption-poll" not in r.text


@pytest.mark.asyncio
async def test_watcher_section_omits_spec_row(client, session, bind_source):
    """Spec now lives in the Information Sources section, not here (#62)."""
    item = InfoItem(name="section-no-spec")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-no-spec")
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "Spec" not in r.text


@pytest.mark.asyncio
async def test_watcher_section_carries_auto_refresh_trigger(client, session, bind_source):
    item = InfoItem(name="section-auto-refresh")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-auto-refresh")
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "watcherUpdated" in r.text


# ---------------------------------------------------------------------------
# HX-Trigger on the surviving control-plane action (the watch toggle)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_toggle_watch_active_triggers_watcher_updated(client, session, bind_source):
    """The section self-refreshes off `watcherUpdated`; the SDK actions that used
    to fire it are gone, so the local control plane must still send it."""
    item = InfoItem(name="toggle-trigger")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="toggle-trigger")
    _seed_status(session, item)
    await session.flush()

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/toggle-watch-active",
        headers=_HEADERS,
        data={"active": "false"},
    )
    assert r.status_code == 200
    assert "watcherUpdated" in r.headers.get("HX-Trigger", "")


# ---------------------------------------------------------------------------
# archiver#479: the action POSTs build no body, and the strip is gone
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("path", "data"),
    [
        ("toggle-watch-active", {"active": "false"}),
        ("watch-cadence", {"interval": "6h"}),
        ("temporal-profile/delete", {}),
    ],
)
async def test_each_watcher_post_answers_an_empty_body_and_the_trigger(
    client, session, bind_source, path, data
):
    """The forms post with hx-swap="none": a rendered partial was built and
    thrown away. `watcherUpdated` re-renders the section from committed state."""
    item = InfoItem(name=f"empty-{path}")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=f"empty-{path.replace('/', '-')}")
    _seed_status(session, item)
    await session.flush()

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/{path}", headers=_HEADERS, data=data
    )

    assert r.status_code == 200
    assert r.text == ""
    assert "watcherUpdated" in r.headers["HX-Trigger"]


@pytest.mark.asyncio
async def test_a_failed_toggle_write_flashes_and_blames_the_local_write(
    client, session, bind_source, monkeypatch
):
    """Since archiver#142 the only way to fail is a local write (CR round 1,
    finding 1), so the flash names it and never sends the operator to Watcher.
    It was the strip's `degraded` copy, in a body nobody saw (archiver#479)."""
    item = InfoItem(name="toggle-fails")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="toggle-fails")
    _seed_status(session, item)
    await session.flush()

    def boom(*args, **kwargs):
        raise RuntimeError("announce failed")

    monkeypatch.setattr(info_items_routes, "announce_policy_change", boom)

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/toggle-watch-active",
        headers=_HEADERS,
        data={"active": "false"},
    )

    assert r.status_code == 200
    assert r.text == ""
    trigger = r.headers["HX-Trigger"]
    assert "the change was not saved" in trigger
    assert "Watcher" not in trigger.split("showFlash", 1)[1]


@pytest.mark.asyncio
async def test_the_status_strip_route_is_gone(client, session):
    """archiver#479: no page embedded it since #62, and nothing requested it."""
    item = InfoItem(name="no-strip")
    session.add(item)
    await session.flush()

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watcher-status", headers=_HEADERS
    )

    assert r.status_code == 404


# ---------------------------------------------------------------------------
# The cadence editor - new in archiver#158 (post-registration cadence was
# display-only before the control-plane cutover)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_watcher_section_renders_the_cadence_editor_with_the_announced_value(
    client, session, bind_source
):
    item = InfoItem(
        name="section-cadence",
        watch_spec={"schema_version": 1, "interval": "6h"},
    )
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-cadence")
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "watch-cadence" in r.text
    # The announced interval is the selected option, not merely present.
    assert '<option value="6h" selected>' in r.text
    # "Inherit" stays reachable - it is the only way back to the inherited cadence.
    assert 'value="" selected' not in r.text
    assert "Inherit: Watcher&#39;s default" in r.text


@pytest.mark.asyncio
async def test_cadence_editor_selects_delegate_when_no_interval_is_announced(
    client, session, bind_source
):
    item = InfoItem(name="section-cadence-delegate", watch_spec={"schema_version": 1})
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-cadence-delegate")
    _seed_status(session, item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert '<option value="" selected>' in r.text


@pytest.mark.asyncio
async def test_cadence_editor_renders_before_watcher_has_ever_reported(
    client, session, bind_source
):
    """The `no_status` state offers it too (CR round 1, finding 1).

    A freshly registered item sits here until Watcher's first status frame, and
    that is precisely when an operator wants to revise the cadence they just
    picked. The editor previously rendered only under `watching`, so the window
    the affordance was added for was the one window it was missing from.
    """
    item = InfoItem(name="section-cadence-nostatus")
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="section-cadence-nostatus")
    # no _seed_status -> no_status

    r = await _section(client, item)
    assert r.status_code == 200
    assert "NO STATUS YET" in r.text
    assert "watch-cadence" in r.text


@pytest.mark.asyncio
async def test_cadence_editor_absent_when_not_watching(client, session):
    """`not_watching` has no announceable source by definition, so there is no
    cadence that could take effect."""
    item = InfoItem(name="section-cadence-unwatched")
    session.add(item)
    await session.flush()

    r = await _section(client, item)
    assert r.status_code == 200
    assert "Nothing to fetch" in r.text
    assert "watch-cadence" not in r.text


# ---------------------------------------------------------------------------
# Panel layout - archiver#181
#
# The panel was one undifferentiated `.detail-grid` plus a trailing action
# strip. It is now a header (the toggle, top right), two authored `.detail-row`
# flex rows, and a block of one-per-row editable fields.
# ---------------------------------------------------------------------------


def _rows(html: str) -> tuple[str, str]:
    """The panel's two authored flex rows, split on their container class.

    ``str.split`` bounds each segment at the *next* marker, so segment 1 is
    exactly row one; row two is bounded by the editable-fields block that
    follows it.
    """
    segments = html.split('class="detail-row"')
    assert len(segments) == 3, f"expected exactly two .detail-row rows, found {len(segments) - 1}"
    return segments[1], segments[2].split('class="watch-panel__fields"')[0]


async def _watching(client, session, bind_source, slug: str, **item_kwargs):
    """A `watching` panel with every field populated.

    The revision matters: `last_changed_ago` is the one field derived from
    content rather than from the status frame, and without it the "Last changed
    is gone" assertion below would pass on an absent value rather than on a
    dropped one.
    """
    item = InfoItem(name=slug, **item_kwargs)
    session.add(item)
    await session.flush()
    src = await bind_source(session, item, slug=slug)
    session.add(
        SourceRevision(
            info_source_id=src.info_source_id,
            content_fingerprint="sha256:" + "b" * 64,
            captured_at=_STATUS_TS,
        )
    )
    _seed_status(session, item, applied_interval="6h")
    await session.flush()
    return await _section(client, item)


@pytest.mark.asyncio
async def test_row_one_is_health_cadence_next_due(client, session, bind_source):
    """Status at a glance: is it healthy, how often, and when next."""
    r = await _watching(client, session, bind_source, "row-one")
    assert r.status_code == 200
    row_one, _ = _rows(r.text)

    assert "Health" in row_one
    assert "Cadence" in row_one
    assert "Next due" in row_one
    # Provenance belongs to row two, not here.
    assert "Last attempted" not in row_one
    assert "Announcement" not in row_one


@pytest.mark.asyncio
async def test_row_two_is_provenance(client, session, bind_source):
    """When it last ran, when it last saw content, and where the generations stand."""
    r = await _watching(client, session, bind_source, "row-two")
    assert r.status_code == 200
    _, row_two = _rows(r.text)

    assert "Last attempted" in row_two
    assert "Last observed" in row_two
    assert "Announcement" in row_two
    assert "Health" not in row_two


@pytest.mark.asyncio
async def test_the_toggle_sits_in_the_panel_header_above_both_rows(client, session, bind_source):
    """The toggle moved out of the trailing action strip to the panel's top right.

    Asserted by document order rather than by geometry: the header precedes the
    first row, and the toggle is inside it.
    """
    r = await _watching(client, session, bind_source, "toggle-header")
    assert r.status_code == 200
    html = r.text

    header_at = html.index("watch-panel__header")
    toggle_at = html.index("toggle-watch-active")
    first_row_at = html.index('class="detail-row"')
    assert header_at < toggle_at < first_row_at


@pytest.mark.asyncio
async def test_last_changed_leaves_the_panel(client, session, bind_source):
    """Dropped in #181: the six authored fields fill both rows, and Revision
    History on the same screen already carries every `captured_at`."""
    r = await _watching(client, session, bind_source, "no-last-changed")
    assert r.status_code == 200
    assert "Last changed" not in r.text


# ---------------------------------------------------------------------------
# The cadence editor as a view/edit row (the Domains pattern, #176)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_cadence_row_renders_both_halves_with_row_level_controls(
    client, session, bind_source
):
    """View half: a readout plus Edit. Edit half: the select plus Cancel + Save."""
    r = await _watching(
        client,
        session,
        bind_source,
        "cadence-row",
        watch_spec={"schema_version": 1, "interval": "6h"},
    )
    assert r.status_code == 200
    html = r.text

    assert 'x-data="editableField"' in html
    assert "field-row__readout" in html
    assert ">Edit<" in html
    assert ">Cancel<" in html
    assert ">Save<" in html
    # The bare "Set" button the row replaces.
    assert ">Set<" not in html
    # Save still rides the unchanged POST contract.
    assert "watch-cadence" in html
    assert 'hx-swap="none"' in html


@pytest.mark.asyncio
async def test_cadence_readout_shows_the_announced_label_not_the_raw_interval(
    client, session, bind_source
):
    """The readout is the same vocabulary the select offers, not `6h`."""
    r = await _watching(
        client,
        session,
        bind_source,
        "cadence-readout",
        watch_spec={"schema_version": 1, "interval": "6h"},
    )
    assert r.status_code == 200
    readout = r.text.split('class="field-row__readout"')[1].split("</div>")[0]
    assert "Every 6 hours" in readout


@pytest.mark.asyncio
async def test_cadence_readout_names_the_delegate_choice(client, session, bind_source):
    """Delegating is a value an operator chose, so the readout must say so
    rather than render blank."""
    r = await _watching(
        client, session, bind_source, "cadence-delegate-readout", watch_spec={"schema_version": 1}
    )
    assert r.status_code == 200
    readout = r.text.split('class="field-row__readout"')[1].split("</div>")[0]
    assert "Inherit: Watcher&#39;s default" in readout


@pytest.mark.asyncio
async def test_cadence_row_hides_its_edit_half_before_alpine_runs(client, session, bind_source):
    """The `apiKeyRow` trade, not the `domainNotes` one.

    There is no no-JS save path to strand here: `watch-cadence` answers with a
    bare fragment rather than a 303, and the form only ever posted over HTMX. So
    the edit half carries the inline FOUC hint instead of rendering for a frame.
    """
    r = await _watching(client, session, bind_source, "cadence-fouc")
    assert r.status_code == 200
    edit_half = r.text.split('x-show="editing"')[1][:200]
    assert "display:none" in edit_half


# ---------------------------------------------------------------------------
# CR round 1 - the editor must be able to represent what it is editing
#
# `watch_spec.interval` accepts the whole `^[0-9]+[smhd]$` grammar through
# `PUT /api/v1/info-items/{id}/watch-spec`; the dashboard lists six values of
# it (15m and 30m since archiver#614). An interval outside that subset is
# legitimate stored policy, and both halves of the row have to survive contact
# with one.
# ---------------------------------------------------------------------------

_OUT_OF_VOCABULARY = "45m"


def _readout(html: str) -> str:
    return html.split('class="field-row__readout"')[1].split("</div>")[0]


def _row_one_cadence(html: str) -> str:
    """The applied-cadence cell, which row one leads with."""
    row_one, _ = _rows(html)
    return row_one.split('">Cadence</span>')[1].split("</span>")[0]


@pytest.mark.asyncio
async def test_readout_and_row_one_agree_on_an_out_of_vocabulary_interval(
    client, session, bind_source
):
    """CR finding 1: one interval, one label.

    The readout used to build its own label from `CADENCE_LABELS`, which has no
    entry for `45m` and fell back to the raw string - so the same value rendered
    `~45 min` in row one and `45m` here. Both now read `format_interval`, the
    function that already owned this.
    """
    r = await _watching(
        client,
        session,
        bind_source,
        "cadence-oov-label",
        watch_spec={"schema_version": 1, "interval": _OUT_OF_VOCABULARY},
    )
    assert r.status_code == 200
    assert "~45 min" in _readout(r.text)
    assert "~45 min" in _row_one_cadence(r.text)
    assert "45m" not in _readout(r.text)


@pytest.mark.asyncio
async def test_the_select_carries_an_out_of_vocabulary_interval_as_its_selection(
    client, session, bind_source
):
    """CR finding 2: a control that cannot show its own value destroys it.

    With no matching option the browser selects index 0 - "Consumer default" -
    so Edit then Save, without touching anything, silently replaced a set policy
    with delegate and announced it.
    """
    r = await _watching(
        client,
        session,
        bind_source,
        "cadence-oov-option",
        watch_spec={"schema_version": 1, "interval": _OUT_OF_VOCABULARY},
    )
    assert r.status_code == 200
    # archiver#614: shown as Other… with its field filled, not as a one-off option.
    assert '<option value="other" selected>Other…</option>' in r.text
    assert 'name="interval_other"' in r.text
    assert 'value="45m"' in r.text.split('name="interval_other"')[1].split(">")[0]
    assert '<option value="45m"' not in r.text
    # Delegate must NOT be the selection: that is the clobber this guards.
    assert '<option value="" selected>' not in r.text


@pytest.mark.asyncio
async def test_a_listed_interval_leaves_the_other_field_hidden_and_empty(
    client, session, bind_source
):
    """archiver#614: the field exists in every editor, hidden until Other… is chosen."""
    r = await _watching(
        client,
        session,
        bind_source,
        "cadence-listed-other",
        watch_spec={"schema_version": 1, "interval": "15m"},
    )
    assert '<option value="15m" selected>Every 15 minutes</option>' in r.text
    wrap = r.text.split('-other"')[1].split(">")[0]
    assert "hidden" in wrap
    assert 'value=""' in r.text.split('name="interval_other"')[1].split(">")[0]


@pytest.mark.asyncio
async def test_an_unparseable_stored_interval_still_shows_itself(client, session, bind_source):
    """`format_interval` returns "" for a value outside the grammar, which the
    readout must not mistake for delegate. Only a hand-edited row reaches this -
    both write paths schema-validate - but the fallback is what keeps the row
    honest rather than quietly wrong."""
    r = await _watching(
        client,
        session,
        bind_source,
        "cadence-unparseable",
        watch_spec={"schema_version": 1, "interval": "banana"},
    )
    assert r.status_code == 200
    assert "banana" in _readout(r.text)
    assert "Inherit" not in _readout(r.text)


@pytest.mark.asyncio
async def test_the_editable_row_says_which_cadence_it_edits(client, session, bind_source):
    """CR finding 3: row one is the *applied* cadence, this row the *announced*
    one. Both labelled "Cadence" left an operator no way to tell them apart -
    least of all under drift, when they disagree."""
    r = await _watching(client, session, bind_source, "cadence-labelled")
    assert r.status_code == 200
    assert "Announced cadence" in r.text
    # CR finding 6: a real <label for>, not aria-labelledby alone, so clicking
    # the word focuses the control.
    assert 'for="cadence-' in r.text
    # CR round 3, finding 15: the <label> names the *select*, not the button, so
    # a bare "Edit" is what a screen reader's button list reads out. Named, but
    # not by repeating the label's own words - that was finding 10.
    assert 'aria-label="Edit cadence"' in r.text


# ---------------------------------------------------------------------------
# POST /watch-cadence - the vocabulary guard
# ---------------------------------------------------------------------------


async def _seed_for_post(session, bind_source, slug: str, interval: str | None):
    spec: dict = {"schema_version": 1}
    if interval:
        spec["interval"] = interval
    item = InfoItem(name=slug, watch_spec=spec)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=slug)
    _seed_status(session, item)
    await session.flush()
    return item


@pytest.mark.asyncio
async def test_resaving_the_items_own_out_of_vocabulary_interval_is_a_no_op_not_a_refusal(
    client, session, bind_source
):
    """The guard exists to refuse a *hand-posted* value the dashboard never
    offered. Re-submitting what the item already announces is neither - and
    refusing it would strand the operator on any item the API configured."""
    item = await _seed_for_post(session, bind_source, "post-oov-own", _OUT_OF_VOCABULARY)

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/watch-cadence",
        headers=_HEADERS,
        data={"interval": _OUT_OF_VOCABULARY},
    )
    assert r.status_code == 200
    assert "showFlash" not in r.headers.get("HX-Trigger", "")

    await session.refresh(item)
    assert item.watch_spec == {"schema_version": 1, "interval": _OUT_OF_VOCABULARY}


@pytest.mark.asyncio
async def test_an_unoffered_interval_the_item_does_not_hold_is_still_refused(
    client, session, bind_source
):
    """Widening the guard must not open it: a value that is neither offered nor
    already announced is still a mistake, and the write must not land."""
    item = await _seed_for_post(session, bind_source, "post-oov-foreign", "6h")

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/watch-cadence",
        headers=_HEADERS,
        data={"interval": "45m"},
    )
    assert r.status_code == 200
    assert "showFlash" in r.headers.get("HX-Trigger", "")

    await session.refresh(item)
    assert item.watch_spec == {"schema_version": 1, "interval": "6h"}


async def _post_cadence(client, item, **data):
    return await client.post(
        f"/dashboard/info-items/{item.info_item_id}/watch-cadence", headers=_HEADERS, data=data
    )


@pytest.mark.asyncio
async def test_a_sub_hourly_step_is_stored_and_announced(client, session, bind_source):
    """archiver#614: the reason the list grew - #612's WSL XML item wants 15m."""
    item = await _seed_for_post(session, bind_source, "post-15m", "1h")
    generation = item.announcement_generation

    r = await _post_cadence(client, item, interval="15m")

    assert "showFlash" not in r.headers.get("HX-Trigger", "")
    await session.refresh(item)
    assert item.watch_spec == {"schema_version": 1, "interval": "15m"}
    assert item.announcement_generation > generation


@pytest.mark.asyncio
async def test_other_stores_the_typed_interval(client, session, bind_source):
    item = await _seed_for_post(session, bind_source, "post-other", "1h")

    r = await _post_cadence(client, item, interval="other", interval_other=" 45m ")

    assert "showFlash" not in r.headers.get("HX-Trigger", "")
    await session.refresh(item)
    assert item.watch_spec == {"schema_version": 1, "interval": "45m"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("typed", "reason"),
    [("30s", "at most once a minute"), ("abc", "e.g. 45m"), ("", "Type an interval")],
)
async def test_other_refuses_without_writing(client, session, bind_source, typed, reason):
    item = await _seed_for_post(session, bind_source, f"post-other-bad-{typed or 'blank'}", "1h")
    generation = item.announcement_generation

    r = await _post_cadence(client, item, interval="other", interval_other=typed)

    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "error"
    assert reason in flash["body"]
    await session.refresh(item)
    assert item.watch_spec == {"schema_version": 1, "interval": "1h"}
    assert item.announcement_generation == generation


@pytest.mark.asyncio
async def test_a_listed_choice_ignores_a_stale_other_field(client, session, bind_source):
    """The hidden field still posts what was typed before the operator changed their mind."""
    item = await _seed_for_post(session, bind_source, "post-stale-other", "1h")

    await _post_cadence(client, item, interval="6h", interval_other="45m")

    await session.refresh(item)
    assert item.watch_spec == {"schema_version": 1, "interval": "6h"}


# ---------------------------------------------------------------------------
# Focus after swap (the issue's Constraints section)
#
# Every control on this panel is destroyed by the refresh it triggers: the
# actions post with hx-swap="none", the response fires `watcherUpdated`, and
# #watcher-section replaces itself outerHTML. Keyboard focus lands on <body>.
# The <h2> lives in detail.html, OUTSIDE the swapped region, so it survives the
# refresh and is the stable target - which is why the forms focus it directly
# rather than the response rendering a focus script the way the domain notes
# row does (that body is discarded here, so a script in it would never run).
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_watcher_heading_is_a_focus_target(client, session, bind_source):
    """id + tabindex="-1" on a heading outside the swapped region."""
    item = InfoItem(name="focus-heading")
    session.add(item)
    await session.flush()

    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'id="watcher-heading"' in r.text
    assert 'tabindex="-1"' in r.text.split('id="watcher-heading"')[0][-60:] or (
        'tabindex="-1"' in r.text.split('id="watcher-heading"')[1][:60]
    )


@pytest.mark.asyncio
async def test_both_actions_move_focus_to_the_heading(client, session, bind_source):
    """The toggle and each Save destroy the button that was clicked: the cadence form,
    and the Temporal profile form (archiver#365; its Delete only with a profile)."""
    r = await _watching(client, session, bind_source, "focus-actions")
    assert r.status_code == 200

    handlers = r.text.count("watcher-heading")
    assert handlers == 3, (
        f"expected the toggle, cadence and profile forms to move focus, found {handlers}"
    )
    assert "hx-on::after-request" in r.text


# ---------------------------------------------------------------------------
# Host suspension (archiver#360)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_item_on_a_suspended_host_says_so_and_offers_no_toggle(client, session, bind_source):
    partial = "watcher-section"
    host = f"suspended-{partial}.example.test"
    session.add(Domain(name=host, is_active=False))
    item = InfoItem(name="suspended", watch_active=True)
    session.add(item)
    await session.flush()
    src = await bind_source(session, item, slug=partial)
    src.domain_name = host
    _seed_status(session, item, applied_active=False)
    await session.flush()

    r = await client.get(f"/dashboard/info-items/{item.info_item_id}/{partial}", headers=_HEADERS)

    assert r.status_code == 200
    assert f'href="/dashboard/domains/{host}"' in r.text
    assert "suspended" in r.text
    assert "toggle-watch-active" not in r.text
    assert "Start pending" not in r.text


@pytest.mark.asyncio
async def test_no_status_item_on_a_suspended_host_says_so_too(client, session, bind_source):
    partial = "watcher-section"
    """Announced but never reported: still announced inactive, so say why."""
    host = f"suspended-nostatus-{partial}.example.test"
    session.add(Domain(name=host, archived_at=_STATUS_TS))
    item = InfoItem(name="suspended-nostatus", watch_active=True)
    session.add(item)
    await session.flush()
    src = await bind_source(session, item, slug=f"nostatus-{partial}")
    src.domain_name = host
    await session.flush()

    r = await client.get(f"/dashboard/info-items/{item.info_item_id}/{partial}", headers=_HEADERS)

    assert "NO STATUS YET" in r.text
    assert f'href="/dashboard/domains/{host}"' in r.text


# ---------------------------------------------------------------------------
# archiver#364 - an item inheriting its host's default cadence
# ---------------------------------------------------------------------------

_ANNOUNCEABLE = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}}]


async def _inheriting(client, session, *, slug: str, applied_interval: str):
    host = f"{slug}.example.test"
    session.add(
        Domain(
            name=host,
            is_active=True,
            default_watch_spec={"schema_version": 1, "interval": "6h"},
        )
    )
    item = InfoItem(name=slug, watch_spec={"schema_version": 1})
    src = InfoSource(url=f"https://{host}/x", source_specs=_ANNOUNCEABLE, domain_name=host)
    session.add_all([item, src])
    await session.flush()
    session.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=src.info_source_id))
    _seed_status(session, item, applied_interval=applied_interval)
    await session.flush()
    return await _section(client, item)


@pytest.mark.asyncio
async def test_an_inheriting_item_shows_and_offers_the_domain_default(client, session):
    r = await _inheriting(client, session, slug="inherit-shown", applied_interval="6h")

    assert r.status_code == 200
    assert "Inherit: Every 6 hours (domain)" in _readout(r.text)
    assert '<option value="" selected>Inherit: Every 6 hours (domain)</option>' in r.text
    assert "Every 6 hours" in _row_one_cadence(r.text)
    assert "badge--danger" not in _row_one_cadence(r.text)


@pytest.mark.asyncio
async def test_an_inheriting_item_flags_drift_against_the_domain_default(client, session):
    """Before #364 the panel compared against the stored document, which has no
    interval here, so this drift could never show."""
    r = await _inheriting(client, session, slug="inherit-drift", applied_interval="1d")

    assert r.status_code == 200
    assert "announced Every 6 hours" in r.text


# ---------------------------------------------------------------------------
# archiver#371 - health reason (D2) and the full fetch behind observed (D1)
# ---------------------------------------------------------------------------


async def _watching_with(client, session, bind_source, slug: str, **status):
    """A `watching` panel whose status row carries ``status``'s overrides."""
    item = InfoItem(name=slug)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=slug)
    _seed_status(session, item, **status)
    await session.flush()
    r = await _section(client, item)
    assert r.status_code == 200
    return r


def _health_cell(html: str) -> str:
    row_one, _ = _rows(html)
    return row_one.split("Cadence")[0]


def _observed_cell(html: str) -> str:
    _, row_two = _rows(html)
    return row_two.split("Last observed")[1].split("Announcement")[0]


@pytest.mark.asyncio
async def test_health_ok_shows_no_reason_line(client, session, bind_source):
    """cannobserv's rule: reason and code only when health != ok, even if set."""
    r = await _watching_with(
        client, session, bind_source, "reason-ok", health_reason="stale", health_status_code=200
    )
    cell = _health_cell(r.text)
    assert "OK" in cell
    assert "stale" not in cell
    assert "not reported" not in cell


@pytest.mark.asyncio
async def test_error_shows_reason_and_code(client, session, bind_source):
    r = await _watching_with(
        client,
        session,
        bind_source,
        "reason-code",
        health="error",
        health_reason="http_status",
        health_status_code=503,
    )
    cell = _health_cell(r.text)
    assert "ERROR" in cell
    assert "http_status · 503" in cell


@pytest.mark.asyncio
async def test_error_shows_reason_alone_without_a_code(client, session, bind_source):
    r = await _watching_with(
        client, session, bind_source, "reason-only", health="error", health_reason="timeout"
    )
    cell = _health_cell(r.text)
    assert "timeout" in cell
    assert "timeout ·" not in cell


@pytest.mark.asyncio
async def test_error_without_a_reason_says_not_reported(client, session, bind_source):
    """Absent (older co-core) and null read the same: "reason not reported"."""
    r = await _watching_with(client, session, bind_source, "reason-none", health="error")
    assert "reason not reported" in _health_cell(r.text)


@pytest.mark.asyncio
async def test_unknown_health_token_renders_verbatim_with_its_reason(client, session, bind_source):
    """Open vocabulary: never test health != "error"."""
    r = await _watching_with(
        client,
        session,
        bind_source,
        "reason-future",
        health="some_future_token",
        health_reason="novel",
    )
    cell = _health_cell(r.text)
    assert "SOME_FUTURE_TOKEN" in cell
    assert "novel" in cell


@pytest.mark.asyncio
async def test_full_fetch_older_than_observed_shows_a_second_line(client, session, bind_source):
    """#172: a 304 advances last_observed_at; the bytes are older."""
    r = await _watching_with(
        client,
        session,
        bind_source,
        "fetch-behind",
        last_full_fetch_at=_STATUS_TS - timedelta(days=6),
    )
    assert "(304s since)" in _observed_cell(r.text)


@pytest.mark.asyncio
async def test_full_fetch_equal_to_observed_adds_nothing(client, session, bind_source):
    r = await _watching_with(
        client, session, bind_source, "fetch-equal", last_full_fetch_at=_STATUS_TS
    )
    assert "304s since" not in _observed_cell(r.text)


@pytest.mark.asyncio
async def test_full_fetch_from_the_same_cycle_adds_nothing(client, session, bind_source):
    """Bytes stamped before extraction, the observation after: ~1.4 s apart on
    a plain 200 (production, 2026-11-09). Not a 304."""
    r = await _watching_with(
        client,
        session,
        bind_source,
        "fetch-same-cycle",
        last_full_fetch_at=_STATUS_TS - timedelta(seconds=1.43),
    )
    assert "304s since" not in _observed_cell(r.text)


@pytest.mark.asyncio
async def test_full_fetch_null_adds_nothing(client, session, bind_source):
    r = await _watching_with(client, session, bind_source, "fetch-null")
    assert "304s since" not in _observed_cell(r.text)


# ---------------------------------------------------------------------------
# archiver#603 - `unknown` is "not checked yet", not a failure
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unknown_health_reads_not_checked_yet_without_a_reason(client, session, bind_source):
    """co-core's `unknown` is the pre-first-check state (#328) and forbids a reason,
    so "reason not reported" could never be resolved, and red claims a failure."""
    r = await _watching_with(
        client, session, bind_source, "health-unknown", health="unknown", applied_active=False
    )
    cell = _health_cell(r.text)
    assert "NOT CHECKED YET" in cell
    assert "UNKNOWN" not in cell
    assert "badge--danger" not in cell
    assert "not reported" not in cell
    assert "Not watched" in cell


# ---------------------------------------------------------------------------
# archiver#604 - a pending toggle polls until Watcher applies it
# ---------------------------------------------------------------------------


async def _pending_start(session, bind_source, slug: str, *, announced_ago=timedelta(seconds=30)):
    """A start announced ``announced_ago``; Watcher still reports the item unwatched."""
    item = InfoItem(name=slug, watch_active=True)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug=slug)
    item.announced_at = datetime.now(UTC) - announced_ago
    _seed_status(session, item, applied_active=False)
    await session.flush()
    return item


async def _toggle_poll(client, item: InfoItem, pending: str):
    return await client.get(
        f"/dashboard/info-items/{item.info_item_id}/watcher-section?pending={pending}",
        headers=_HEADERS,
    )


@pytest.mark.asyncio
async def test_a_pending_start_renders_a_poll_aimed_at_the_section(client, session, bind_source):
    item = await _pending_start(session, bind_source, "poll-rendered")

    r = await _section(client, item)

    assert "Start pending" in r.text
    poll = r.text.split('id="watch-toggle-poll"')[1].split(">")[0]
    url = f"/dashboard/info-items/{item.info_item_id}/watcher-section?pending=start"
    assert f'hx-get="{url}"' in poll
    assert 'hx-trigger="every ' in poll
    assert 'hx-target="#watcher-section"' in poll
    assert 'hx-swap="outerHTML"' in poll


@pytest.mark.asyncio
async def test_no_poll_without_a_pending_toggle(client, session, bind_source):
    r = await _watching_with(client, session, bind_source, "poll-none")
    assert "watch-toggle-poll" not in r.text


@pytest.mark.asyncio
async def test_no_poll_once_the_drift_alert_has_taken_over(client, session, bind_source):
    item = await _pending_start(
        session, bind_source, "poll-stale", announced_ago=timedelta(minutes=20)
    )
    r = await _section(client, item)
    assert "Start pending" in r.text
    assert "watch-toggle-poll" not in r.text


@pytest.mark.asyncio
async def test_the_poll_is_a_204_while_the_toggle_is_still_pending(client, session, bind_source):
    """No swap and no re-announcement of an unchanged panel (the #485 rung rule)."""
    item = await _pending_start(session, bind_source, "poll-still")

    r = await _toggle_poll(client, item, "start")

    assert r.status_code == 204
    assert r.text == ""


@pytest.mark.asyncio
async def test_the_poll_answers_the_section_once_watcher_applies(client, session, bind_source):
    item = await _pending_start(session, bind_source, "poll-landed")
    status = await session.get(WatchStatus, item.info_item_id)
    status.applied_active = True
    await session.flush()

    r = await _toggle_poll(client, item, "start")

    assert r.status_code == 200
    assert 'id="watcher-section"' in r.text
    assert "Start pending" not in r.text
    assert "watch-toggle-poll" not in r.text
    # HTMX.md: a polled outcome toasts once, from the poll's response alone - the
    # swap replaces the section's live region, which isn't reliably announced.
    # The swap is the refresh: no watcherUpdated, or the section reads twice.
    assert read_flash(r) == {
        "showFlash": {"level": "success", "body": "Watcher started watching this item."}
    }


@pytest.mark.asyncio
async def test_the_poll_toasts_a_landed_stop(client, session, bind_source):
    item = InfoItem(name="poll-stopped", watch_active=False)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="poll-stopped")
    item.announced_at = datetime.now(UTC)
    _seed_status(session, item, applied_active=False)
    await session.flush()

    r = await _toggle_poll(client, item, "stop")

    assert read_flash(r)["showFlash"]["body"] == "Watcher stopped watching this item."


@pytest.mark.asyncio
async def test_a_plain_section_read_never_toasts(client, session, bind_source):
    """Only the poll saw the transition; a reload or a watcherUpdated read merely shows it."""
    r = await _watching_with(client, session, bind_source, "poll-plain-read")
    assert "HX-Trigger" not in r.headers


@pytest.mark.asyncio
async def test_a_start_cleared_by_a_second_stop_does_not_toast(client, session, bind_source):
    """Another tab stopped it again before Watcher started: nothing landed, so no toast."""
    item = await _pending_start(session, bind_source, "poll-undone")
    item.watch_active = False
    await session.flush()

    r = await _toggle_poll(client, item, "start")

    assert r.status_code == 200
    assert "HX-Trigger" not in r.headers


@pytest.mark.asyncio
async def test_the_poll_answers_the_section_when_the_pending_direction_changed(
    client, session, bind_source
):
    """Another tab stopped it again: the page shows a stale direction, so it re-renders."""
    item = await _pending_start(session, bind_source, "poll-flipped")

    r = await _toggle_poll(client, item, "stop")

    assert r.status_code == 200
    assert "Start pending" in r.text
    assert "HX-Trigger" not in r.headers


# ---------------------------------------------------------------------------
# Operator follow-up to #603/#604: the toggle says it is in flight, disabled
# ---------------------------------------------------------------------------


def _toggle_button(html: str) -> str:
    """The watch toggle, opening tag through its label."""
    form = html.split("toggle-watch-active")[1]
    return form.split("<button")[1].split("</button>")[0]


@pytest.mark.asyncio
async def test_a_pending_start_reads_pending_and_is_disabled(client, session, bind_source):
    item = await _pending_start(session, bind_source, "toggle-pending-start")

    button = _toggle_button((await _section(client, item)).text)

    assert button.endswith(">Start watching (pending)")
    assert " disabled" in button


@pytest.mark.asyncio
async def test_a_pending_stop_reads_pending_and_is_disabled(client, session, bind_source):
    item = InfoItem(name="toggle-pending-stop", watch_active=False)
    session.add(item)
    await session.flush()
    await bind_source(session, item, slug="toggle-pending-stop")
    item.announced_at = datetime.now(UTC)
    _seed_status(session, item, applied_active=True)
    await session.flush()

    button = _toggle_button((await _section(client, item)).text)

    assert button.endswith(">Stop watching (pending)")
    assert " disabled" in button


@pytest.mark.asyncio
async def test_a_settled_item_offers_its_toggle_enabled(client, session, bind_source):
    r = await _watching_with(client, session, bind_source, "toggle-settled")
    button = _toggle_button(r.text)
    assert button.endswith(">Stop watching")
    assert "disabled" not in button


@pytest.mark.asyncio
async def test_a_toggle_stuck_past_the_drift_alert_is_offered_again(client, session, bind_source):
    """No longer in flight: the drift line alerts, and the operator may retry or undo."""
    item = await _pending_start(
        session, bind_source, "toggle-stuck", announced_ago=timedelta(minutes=20)
    )
    button = _toggle_button((await _section(client, item)).text)
    assert button.endswith(">Start watching")
    assert "disabled" not in button
