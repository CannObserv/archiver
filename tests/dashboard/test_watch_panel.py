"""Tests for the local watch-panel context (archiver#151).

Pure-function coverage of the panel's four states, the health rule, next-due
derivation, cadence drift, the pending-toggle hint, and the generation drift
detector — no DB, no SDK.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from src.core.models.domain import Domain
from src.dashboard.watch_panel import (
    FULL_FETCH_SAME_CYCLE,
    build_watch_context,
    format_interval,
    parse_interval_seconds,
)

NOW = datetime(2026, 8, 13, 12, 0, tzinfo=UTC)


def make_item(**overrides):
    defaults = dict(
        info_item_id="01JTESTITEM0000000000000000",
        watch_spec={"schema_version": 1, "interval": "1d"},
        watch_active=None,
        archived_at=None,
        announcement_generation=3,
        announced_at=NOW - timedelta(minutes=5),
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


def make_status(**overrides):
    defaults = dict(
        applied_generation=3,
        applied_active=True,
        applied_interval=None,
        last_attempt_at=NOW - timedelta(hours=2),
        last_observed_at=NOW - timedelta(hours=2),
        last_full_fetch_at=None,
        health="ok",
        health_reason=None,
        health_status_code=None,
        occurred_at=NOW - timedelta(minutes=1),
    )
    defaults.update(overrides)
    return SimpleNamespace(**defaults)


class TestIntervals:
    def test_parse_valid(self):
        assert parse_interval_seconds("30s") == 30
        assert parse_interval_seconds("5m") == 300
        assert parse_interval_seconds("6h") == 21600
        assert parse_interval_seconds("7d") == 604800

    def test_parse_invalid(self):
        assert parse_interval_seconds(None) is None
        assert parse_interval_seconds("") is None
        assert parse_interval_seconds("1w") is None
        assert parse_interval_seconds("daily") is None

    def test_format_friendly_and_generic(self):
        assert format_interval("1h") == "Hourly"
        assert format_interval("6h") == "Every 6 hours"
        assert format_interval("1d") == "Daily"
        assert format_interval("7d") == "Weekly"
        assert format_interval("3h") == "~3 hr"
        assert format_interval("2d") == "~2 days"
        assert format_interval("1d ") == "Daily"  # whitespace tolerated
        assert format_interval("bogus") == ""
        assert format_interval(None) == ""

    def test_format_generic_covers_every_unit(self):
        """`_UNIT_LABELS` carries s/m/h/d; the minute and second arms had no
        test after the SDK-era cadence tests were retired."""
        assert format_interval("30s") == "~30 sec"
        assert format_interval("45m") == "~45 min"
        assert format_interval("15m") == "Every 15 minutes"  # offered since #614
        assert format_interval("1d") == "Daily"


class TestStates:
    def test_not_watching_when_outside_the_announced_set(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=False,
            item=make_item(),
            status=None,
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "not_watching"

    def test_no_status_is_the_fourth_state(self):
        """Announced but Watcher has never reported: not paused, not healthy."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=None,
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "no_status"
        assert ctx["health_ok"] is False
        assert ctx["applied_active"] is None

    def test_no_status_still_shows_announced_cadence_and_last_changed(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=None,
            last_changed_at=NOW - timedelta(days=2),
            now=NOW,
        )
        assert ctx["cadence"] == "Daily"
        assert ctx["last_changed_ago"] == "2 days ago"

    def test_watching_with_status_row(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "watching"
        assert ctx["health_ok"] is True
        assert ctx["last_attempt_ago"] == "2 hr ago"


class TestHealthRule:
    def test_only_ok_is_healthy(self):
        for value in ("error", "degraded", "some-future-token"):
            ctx = build_watch_context(
                host=None,
                profile=None,
                is_announceable=True,
                item=make_item(),
                status=make_status(health=value),
                last_changed_at=None,
                now=NOW,
            )
            assert ctx["health_ok"] is False, value
            assert ctx["health"] == value  # renders verbatim

    def test_paused_is_a_state_not_absence(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(applied_active=False),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "watching"
        assert ctx["applied_active"] is False


def _watching(**status_overrides):
    return build_watch_context(
        host=None,
        profile=None,
        is_announceable=True,
        item=make_item(),
        status=make_status(**status_overrides),
        last_changed_at=None,
        now=NOW,
    )


class TestHealthReason:
    """archiver#371: the reason and code ride through as stored; the template
    decides when to show them (cannobserv's rule, `watch_health` macro)."""

    def test_reason_and_code_pass_through(self):
        ctx = _watching(health="error", health_reason="http_status", health_status_code=503)
        assert ctx["health_reason"] == "http_status"
        assert ctx["health_status_code"] == 503

    def test_unreported_is_none(self):
        ctx = _watching(health="error")
        assert ctx["health_reason"] is None
        assert ctx["health_status_code"] is None

    def test_no_status_has_none(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=None,
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["health_reason"] is None
        assert ctx["health_status_code"] is None
        assert ctx["full_fetch_behind_ago"] is None


class TestFullFetchBehind:
    """archiver#371 D1 (#172): a 304 advances `last_observed_at` as a re-read
    does, so the bytes' own age shows only when it lags the observation."""

    def test_older_than_observed_shows_its_age(self):
        ctx = _watching(last_full_fetch_at=NOW - timedelta(days=6))
        assert ctx["full_fetch_behind_ago"] == "6 days ago"

    def test_equal_to_observed_shows_nothing(self):
        ctx = _watching(last_full_fetch_at=NOW - timedelta(hours=2))
        assert ctx["full_fetch_behind_ago"] is None

    def test_null_shows_nothing(self):
        ctx = _watching(last_full_fetch_at=None)
        assert ctx["full_fetch_behind_ago"] is None

    def test_same_cycle_stamps_show_nothing(self):
        """Watcher stamps the bytes before extraction and the observation after
        it, so a plain 200 leaves the full fetch ~1-2 s older (production,
        2026-11-09: 0.9-1.8 s on all 12 rows). That is not a 304."""
        ctx = _watching(
            last_observed_at=NOW - timedelta(hours=4),
            last_full_fetch_at=NOW - timedelta(hours=4, seconds=1.43),
        )
        assert ctx["full_fetch_behind_ago"] is None

    def test_at_the_slack_shows_nothing(self):
        ctx = _watching(
            last_observed_at=NOW - timedelta(hours=2),
            last_full_fetch_at=NOW - timedelta(hours=2) - FULL_FETCH_SAME_CYCLE,
        )
        assert ctx["full_fetch_behind_ago"] is None

    def test_past_the_slack_compares_datetimes_not_rendered_ages(self):
        """Both render "2 hr ago", but the bytes are a cycle older: behind."""
        ctx = _watching(
            last_observed_at=NOW - timedelta(hours=2),
            last_full_fetch_at=NOW
            - timedelta(hours=2)
            - FULL_FETCH_SAME_CYCLE
            - timedelta(seconds=1),
        )
        assert ctx["full_fetch_behind_ago"] == "2 hr ago"

    def test_null_observed_shows_nothing(self):
        ctx = _watching(last_observed_at=None, last_full_fetch_at=NOW - timedelta(days=1))
        assert ctx["full_fetch_behind_ago"] is None


class TestNextDue:
    def test_derives_from_attempt_plus_announced_interval(self):
        # last attempt 2h ago, daily cadence → due in 22h
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["next_due"] == "in 22h"
        assert ctx["overdue"] is False

    def test_applied_interval_wins_over_announced(self):
        """Deriving from the announcement alone reports a schedule Watcher is
        not running (epic open hole #2)."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(applied_interval="1h"),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["next_due"] == "overdue by 1h"
        assert ctx["overdue"] is True
        assert ctx["cadence_drift"] is True
        assert ctx["applied_cadence"] == "Hourly"

    def test_no_interval_no_next_due(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(watch_spec={"schema_version": 1}),
            status=make_status(),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["next_due"] is None

    def test_no_attempt_no_next_due(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(last_attempt_at=None),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["next_due"] is None


class TestPendingToggle:
    def test_desired_pause_not_yet_applied(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(watch_active=False),
            status=make_status(applied_active=True),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["pending_toggle"] == "pause"

    def test_no_hint_when_aligned_or_no_opinion(self):
        aligned = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(watch_active=True),
            status=make_status(applied_active=True),
            last_changed_at=None,
            now=NOW,
        )
        assert aligned["pending_toggle"] is None
        no_opinion = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(watch_active=None),
            status=make_status(applied_active=False),
            last_changed_at=None,
            now=NOW,
        )
        assert no_opinion["pending_toggle"] is None


def _ctx(*, item=None, status=None, host=None, is_announceable=True):
    return build_watch_context(
        host=host,
        profile=None,
        is_announceable=is_announceable,
        item=item if item is not None else make_item(),
        status=status,
        last_changed_at=None,
        now=NOW,
    )


class TestCheckBlocked:
    """archiver#603: Check now is blocked, with a reason, when Watcher can only refuse it."""

    def test_a_running_item_is_not_blocked(self):
        assert _ctx(status=make_status())["check_blocked"] is None

    def test_an_item_watcher_has_never_reported_is_not_blocked(self):
        """no_status: a check is how a first report is had (#485)."""
        assert _ctx(status=None)["check_blocked"] is None

    @pytest.mark.parametrize(
        ("watch_active", "applied_active", "want"),
        [
            # Paused and applied: Watcher refuses `paused`.
            (False, False, "Paused"),
            # Pause announced, not yet applied: the operator just paused.
            (False, True, "Paused"),
            # Resume announced, not yet applied: Watcher still refuses.
            (True, False, "Resume pending"),
            # No opinion here, but Watcher reports paused: it still refuses.
            (None, False, "Paused"),
        ],
    )
    def test_a_paused_or_pending_item_is_blocked(self, watch_active, applied_active, want):
        ctx = _ctx(
            item=make_item(watch_active=watch_active),
            status=make_status(applied_active=applied_active),
        )
        assert ctx["check_blocked"] is not None
        assert ctx["check_blocked"].startswith(want)

    def test_a_registered_paused_item_is_blocked_before_any_report(self):
        """Registered with "Watch active immediately" off: no status yet, announced paused."""
        ctx = _ctx(item=make_item(watch_active=False), status=None)
        assert ctx["check_blocked"].startswith("Paused")

    def test_an_archived_item_says_restore(self):
        ctx = _ctx(item=make_item(archived_at=NOW), status=make_status(applied_active=False))
        assert ctx["check_blocked"].startswith("Archived")

    def test_a_suspended_host_says_so(self):
        host = Domain(name="blocked.example.test", is_active=False)
        ctx = _ctx(host=host, status=make_status(applied_active=False))
        assert ctx["check_blocked"].startswith("Host suspended")


class TestTogglePoll:
    """archiver#604: a pending toggle polls until applied, or until drift alerts."""

    def test_a_pending_resume_polls(self):
        ctx = _ctx(item=make_item(watch_active=True), status=make_status(applied_active=False))
        assert ctx["toggle_polls"] is True

    def test_nothing_pending_does_not_poll(self):
        assert _ctx(status=make_status())["toggle_polls"] is False

    def test_a_pending_toggle_past_the_drift_alert_stops_polling(self):
        """The drift line turns alert at 15 min: the panel then says it is stuck."""
        item = make_item(watch_active=True, announced_at=NOW - timedelta(minutes=16))
        ctx = _ctx(item=item, status=make_status(applied_active=False))
        assert ctx["pending_toggle"] == "resume"
        assert ctx["toggle_polls"] is False

    def test_a_pending_toggle_just_inside_the_window_polls(self):
        item = make_item(watch_active=False, announced_at=NOW - timedelta(minutes=14))
        assert _ctx(item=item, status=make_status(applied_active=True))["toggle_polls"] is True

    def test_never_announced_does_not_poll(self):
        item = make_item(watch_active=True, announced_at=None)
        assert _ctx(item=item, status=make_status(applied_active=False))["toggle_polls"] is False


class TestToggleOffer:
    """archiver#613: which way the Pause/Resume toggle writes, or None for no toggle.

    ``watching`` names it by Watcher's applied state, as it always has. ``no_status``
    names it by the *announced* state: the toggle writes the desired state, so a
    paused-at-registration item's Resume is not a guess (#151's rule held only
    where nothing was announced either way).
    """

    def test_no_status_announced_paused_offers_resume(self):
        assert _ctx(item=make_item(watch_active=False), status=None)["toggle_offer"] == "resume"

    def test_no_status_announced_active_offers_pause(self):
        assert _ctx(item=make_item(watch_active=True), status=None)["toggle_offer"] == "pause"

    def test_no_status_with_no_opinion_offers_nothing(self):
        """#151's rule, where it still holds: neither label could name its effect."""
        assert _ctx(item=make_item(watch_active=None), status=None)["toggle_offer"] is None

    def test_watching_running_offers_pause(self):
        assert _ctx(status=make_status(applied_active=True))["toggle_offer"] == "pause"

    def test_watching_paused_offers_resume(self):
        assert _ctx(status=make_status(applied_active=False))["toggle_offer"] == "resume"

    @pytest.mark.parametrize("status", [None, make_status(applied_active=False)])
    def test_archived_offers_nothing(self, status):
        """Restore takes the toggle's place (#361)."""
        item = make_item(watch_active=False, archived_at=NOW)
        assert _ctx(item=item, status=status)["toggle_offer"] is None

    @pytest.mark.parametrize("status", [None, make_status(applied_active=False)])
    def test_a_suspended_host_offers_nothing(self, status):
        """The host's suspension overrides the item's own state on the wire (#360)."""
        host = Domain(name="offer.example.test", is_active=False)
        item = make_item(watch_active=True)
        assert _ctx(item=item, host=host, status=status)["toggle_offer"] is None

    def test_not_watching_offers_nothing(self):
        item = make_item(watch_active=False)
        assert _ctx(item=item, status=None, is_announceable=False)["toggle_offer"] is None


class TestReportPoll:
    """archiver#613: ``no_status`` polls for Watcher's first report, inside the drift window."""

    def test_a_freshly_announced_item_polls(self):
        assert _ctx(status=None)["report_polls"] is True

    def test_past_the_drift_alert_it_stops(self):
        item = make_item(announced_at=NOW - timedelta(minutes=16))
        assert _ctx(item=item, status=None)["report_polls"] is False

    def test_never_announced_does_not_poll(self):
        assert _ctx(item=make_item(announced_at=None), status=None)["report_polls"] is False

    def test_a_reported_item_does_not_poll(self):
        assert _ctx(status=make_status())["report_polls"] is False

    def test_not_watching_does_not_poll(self):
        assert _ctx(status=None, is_announceable=False)["report_polls"] is False


class TestAdoptionPoll:
    """archiver#618: ``watching`` polls while Watcher lags a re-announcement, inside
    the drift window. A cadence edit got one ``watcherUpdated`` refresh, which can
    land before Watcher's report (0.1 s early in production, 2026-12-06)."""

    def test_a_lagging_announcement_polls(self):
        status = make_status(applied_generation=2)
        assert _ctx(status=status)["adoption_polls"] is True

    def test_in_sync_does_not_poll(self):
        assert _ctx(status=make_status())["adoption_polls"] is False

    def test_past_the_drift_alert_it_stops(self):
        item = make_item(announced_at=NOW - timedelta(minutes=16))
        status = make_status(applied_generation=2)
        assert _ctx(item=item, status=status)["adoption_polls"] is False

    def test_a_pending_toggle_leaves_it_to_the_toggle_poll(self):
        """#604's poll waits on the same frame and toasts its landing."""
        item = make_item(watch_active=True)
        status = make_status(applied_generation=2, applied_active=False)
        ctx = _ctx(item=item, status=status)
        assert ctx["toggle_polls"] is True
        assert ctx["adoption_polls"] is False

    def test_applied_ahead_does_not_poll(self):
        """Not a lag: waiting cannot close it."""
        assert _ctx(status=make_status(applied_generation=4))["adoption_polls"] is False

    def test_no_status_leaves_it_to_the_report_poll(self):
        assert _ctx(status=None)["adoption_polls"] is False


class TestDrift:
    def test_in_sync(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=7),
            status=make_status(applied_generation=7),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"] == {
            "announced": 7,
            "applied": 7,
            "in_drift": False,
            "ahead": False,
            "alert": False,
            "age": None,
        }

    def test_drift_below_threshold_is_not_an_alert(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=9, announced_at=NOW - timedelta(minutes=5)),
            status=make_status(applied_generation=7),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"]["in_drift"] is True
        assert ctx["drift"]["alert"] is False
        assert ctx["drift"]["age"] == "5m"

    def test_drift_past_threshold_alerts(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=9, announced_at=NOW - timedelta(minutes=40)),
            status=make_status(applied_generation=7),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"]["alert"] is True
        assert ctx["drift"]["age"] == "40m"

    def test_never_announced_has_no_drift_line(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=0, announced_at=None),
            status=make_status(applied_generation=0),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"] is None

    def test_drift_without_announced_at_has_no_age_and_no_alert(self):
        """Pre-#151 rows never stamped announced_at; drift still shows, unaged."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=9, announced_at=None),
            status=make_status(applied_generation=7),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"]["in_drift"] is True
        assert ctx["drift"]["age"] is None
        assert ctx["drift"]["alert"] is False


class TestAnnounceabilityPrecedence:
    """Announceability is read *before* the status row, not after (archiver#142).

    Inherited from the #151 rule that read `watcher_item_id` first. The reason
    survives the change of key: a cache row can outlive the fact it describes,
    and rendering the row first would show `watching` for an item Watcher has
    already been told to drop — with no affordance to get back.
    """

    def test_unannounceable_falls_back_to_not_watching_despite_stale_row(self):
        """Deactivating the binding (or emptying its source_specs) announces a
        tombstone; Watcher drops the item but the cached row lingers until the
        status stream says otherwise. Rendering `watching` off that row would
        leave the operator no way to see the item is no longer covered.
        """
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=False,
            item=make_item(),
            status=make_status(),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "not_watching"

    def test_stale_row_never_reported_as_health_of_an_unannounceable_item(self):
        """The same guard stops a dropped item's last-known health rendering as
        if it were current."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=False,
            item=make_item(),
            status=make_status(health="error", applied_active=False),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["health"] is None
        assert ctx["applied_active"] is None

    def test_announceable_item_watches_without_any_watcher_link(self):
        """The regression archiver#142 exists to prevent.

        Under announcements Archiver never learns Watcher's primary key, so the
        old `watcher_item_id` discriminator would report `not_watching` for
        *every* item after the cutover — inverting the panel silently rather
        than failing. Announceability is the key that survives.
        """
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "watching"

    def test_announceable_without_a_report_is_no_status_not_not_watching(self):
        """The two states stay distinguishable — #151's contract."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=None,
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["state"] == "no_status"


class TestDriftAhead:
    def test_applied_ahead_of_announced_is_not_in_sync(self):
        """A restored-from-backup registry can sit *behind* the consumer.
        Rendering that as ✓ fails in the silent direction."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=5),
            status=make_status(applied_generation=7),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"]["ahead"] is True
        assert ctx["drift"]["in_drift"] is False
        assert ctx["drift"]["alert"] is False

    def test_in_sync_is_not_flagged_ahead(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(announcement_generation=7),
            status=make_status(applied_generation=7),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["drift"]["ahead"] is False
        assert ctx["drift"]["in_drift"] is False


class TestPathologicalInterval:
    """A reported interval the arithmetic cannot hold must degrade, not raise.

    `applied_interval` is an unconstrained `str` from a service we do not
    control, and the column is TEXT since CR round 1, so nothing upstream caps
    it. `timedelta` overflows well before Python's int does — and the value is
    already persisted by the time the panel reads it, so an unguarded raise
    breaks the page on every subsequent load, not just once.
    """

    def test_absurd_interval_yields_no_next_due_instead_of_raising(self):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(applied_interval="99999999999d"),
            last_changed_at=None,
            now=NOW,
        )
        assert ctx["next_due"] is None
        assert ctx["overdue"] is False
        assert ctx["state"] == "watching"

    def test_absurd_interval_still_renders_verbatim(self):
        """Out of range for scheduling is not the same as untrue — the operator
        should still see what Watcher reported."""
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(),
            status=make_status(applied_interval="99999999999d"),
            last_changed_at=None,
            now=NOW,
        )
        assert "99999999999" in ctx["applied_cadence"]

    def test_parse_rejects_out_of_range_but_accepts_long_sane_ones(self):
        assert parse_interval_seconds("99999999999d") is None
        assert parse_interval_seconds("365d") == 365 * 86400


class TestHostSuspension:
    """archiver#360: a suspended host announces every item paused.

    The panel's desired state is the *announced* one, so an item whose host is
    suspended reads as intentionally paused, never as a resume that Watcher
    failed to apply.
    """

    def _ctx(self, *, watch_active, applied_active, suspended_by):
        host = None if suspended_by is None else Domain(name=suspended_by, is_active=False)
        return build_watch_context(
            host=host,
            profile=None,
            is_announceable=True,
            item=make_item(watch_active=watch_active),
            status=make_status(applied_active=applied_active),
            last_changed_at=None,
            now=NOW,
        )

    def test_applied_pause_on_a_suspended_host_is_not_a_pending_resume(self):
        ctx = self._ctx(watch_active=True, applied_active=False, suspended_by="off.example")
        assert ctx["pending_toggle"] is None
        assert ctx["desired_active"] is False
        assert ctx["suspended_by"] == "off.example"

    def test_suspension_not_yet_applied_is_a_pending_pause(self):
        ctx = self._ctx(watch_active=True, applied_active=True, suspended_by="off.example")
        assert ctx["pending_toggle"] == "pause"

    def test_an_active_host_keeps_the_items_own_desired_state(self):
        ctx = self._ctx(watch_active=True, applied_active=False, suspended_by=None)
        assert ctx["pending_toggle"] == "resume"
        assert ctx["desired_active"] is True
        assert ctx["suspended_by"] is None

    def test_unknown_desired_state_on_a_suspended_host_resolves_paused(self):
        ctx = self._ctx(watch_active=None, applied_active=True, suspended_by="off.example")
        assert ctx["desired_active"] is False
        assert ctx["pending_toggle"] == "pause"


class TestArchived:
    """archiver#361: an archived item announces ``active=false``.

    Desired is the announced state, so Watcher's applied pause reads as settled,
    never as a resume pending forever; the item's own ``watch_active`` is kept.
    """

    def _ctx(self, *, watch_active, applied_active, archived=True, status=True):
        return build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(watch_active=watch_active, archived_at=NOW if archived else None),
            status=make_status(applied_active=applied_active) if status else None,
            last_changed_at=None,
            now=NOW,
        )

    @pytest.mark.parametrize("watch_active", [True, False, None])
    def test_an_applied_pause_on_an_archived_item_is_not_pending(self, watch_active):
        ctx = self._ctx(watch_active=watch_active, applied_active=False)
        assert ctx["archived"] is True
        assert ctx["desired_active"] is False
        assert ctx["pending_toggle"] is None

    def test_an_archive_not_yet_applied_is_a_pending_pause(self):
        ctx = self._ctx(watch_active=True, applied_active=True)
        assert ctx["pending_toggle"] == "pause"

    def test_an_unarchived_item_says_so(self):
        ctx = self._ctx(watch_active=True, applied_active=True, archived=False)
        assert ctx["archived"] is False
        assert ctx["desired_active"] is True

    def test_no_status_carries_the_archive_too(self):
        ctx = self._ctx(watch_active=True, applied_active=None, status=False)
        assert ctx["state"] == "no_status"
        assert ctx["archived"] is True
        assert ctx["desired_active"] is False


def _host(spec=None, *, is_active=True):
    return Domain(name="cadence.example", is_active=is_active, default_watch_spec=spec)


_SIX_HOURS = {"schema_version": 1, "interval": "6h"}


class TestResolvedCadence:
    """archiver#364: the panel reads the *resolved* interval, the one announced.

    An item inheriting its host's default used to show no cadence and could
    never flag drift, since the panel read the stored ``watch_spec``.
    """

    def _ctx(self, *, own, host, applied_interval=None, status=True, profile=None):
        return build_watch_context(
            host=host,
            profile=profile,
            is_announceable=True,
            item=make_item(watch_spec=own),
            status=make_status(applied_interval=applied_interval) if status else None,
            last_changed_at=None,
            now=NOW,
        )

    def test_an_inheriting_item_shows_the_domain_default(self):
        ctx = self._ctx(own={"schema_version": 1}, host=_host(_SIX_HOURS))
        assert ctx["cadence"] == "Every 6 hours"
        assert ctx["own_cadence"] == ""
        assert ctx["inherit_label"] == "Inherit: Every 6 hours (domain)"

    def test_drift_compares_the_applied_interval_with_the_resolved_one(self):
        ctx = self._ctx(own={"schema_version": 1}, host=_host(_SIX_HOURS), applied_interval="1d")
        assert ctx["cadence_drift"] is True

    def test_an_applied_inherited_interval_is_not_drift(self):
        ctx = self._ctx(own={"schema_version": 1}, host=_host(_SIX_HOURS), applied_interval="6h")
        assert ctx["cadence_drift"] is False

    def test_next_due_falls_back_to_the_resolved_interval(self):
        # last attempt 2h ago, inherited 6h, nothing applied yet -> due in 4h
        ctx = self._ctx(own={"schema_version": 1}, host=_host(_SIX_HOURS))
        assert ctx["next_due"] == "in 4h"

    def test_the_items_own_interval_wins_and_the_editor_still_names_the_inheritance(self):
        ctx = self._ctx(own={"schema_version": 1, "interval": "1h"}, host=_host(_SIX_HOURS))
        assert ctx["cadence"] == "Hourly"
        assert ctx["own_cadence"] == "Hourly"
        assert ctx["inherit_label"] == "Inherit: Every 6 hours (domain)"

    def test_no_tier_defers_to_watcher_without_naming_its_constant(self):
        """Archiver does not mirror Watcher's system default (watcher#159)."""
        ctx = self._ctx(own={"schema_version": 1}, host=None, status=False)
        assert ctx["cadence"] == ""
        assert ctx["inherit_label"] == "Inherit: Watcher's default"

    def test_a_winning_profile_names_its_tier_and_the_editor_still_names_the_domain(self):
        """archiver#365: the profile's stored result is announced; the inherit
        label still says what the item's own tier falls back to."""
        profile = SimpleNamespace(resolved_interval="1h")
        ctx = self._ctx(
            own={"schema_version": 1},
            host=_host(_SIX_HOURS),
            profile=profile,
            applied_interval="6h",
        )
        assert (ctx["cadence"], ctx["cadence_tier"]) == ("Hourly", "profile")
        assert ctx["inherit_label"] == "Inherit: Every 6 hours (domain)"
        assert ctx["cadence_drift"] is True  # Watcher still applies the domain's 6h

    def test_a_silent_profile_leaves_the_tier_below(self):
        profile = SimpleNamespace(resolved_interval=None)
        ctx = self._ctx(own={"schema_version": 1}, host=_host(_SIX_HOURS), profile=profile)
        assert (ctx["cadence"], ctx["cadence_tier"]) == ("Every 6 hours", "domain")

    def test_a_suspended_host_still_supplies_its_cadence(self):
        ctx = self._ctx(own={"schema_version": 1}, host=_host(_SIX_HOURS, is_active=False))
        assert ctx["suspended_by"] == "cadence.example"
        assert ctx["cadence"] == "Every 6 hours"


def test_a_malformed_item_document_warns_once_per_render(caplog):
    """CR 6: the panel reads the item tier once, through the resolver."""
    with caplog.at_level("WARNING"):
        ctx = build_watch_context(
            host=None,
            profile=None,
            is_announceable=True,
            item=make_item(watch_spec={"schema_version": 1, "interval": "banana"}),
            status=None,
            last_changed_at=None,
            now=NOW,
        )
    assert ctx["own_cadence"] == ""
    assert len(caplog.records) == 1


@pytest.mark.parametrize(
    "own",
    [{"schema_version": 1}, {"schema_version": 1, "interval": "1h"}],
)
def test_a_malformed_domain_default_warns_once_per_render(own, caplog):
    """CR 10: the editor's label reuses the resolver's domain tier where it read one."""
    with caplog.at_level("WARNING"):
        ctx = build_watch_context(
            host=_host({"interval": "6h"}),  # Watcher's shape: no schema_version
            profile=None,
            is_announceable=True,
            item=make_item(watch_spec=own),
            status=None,
            last_changed_at=None,
            now=NOW,
        )
    assert ctx["inherit_label"] == "Inherit: Watcher's default"
    assert len(caplog.records) == 1
