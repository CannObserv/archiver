"""Watched-item panel context, computed from local state (archiver#151).

Pure functions: the routes load ``InfoItem`` + ``WatchStatus`` + the latest
revision timestamp and everything here is arithmetic on them — no SDK, no I/O.
The panel renders with zero Watcher calls; the SDK survives only behind the
action buttons until the control-plane cutover (archiver#158) and teardown
(archiver#142).

**The four states.** ``not_watching`` (never provisioned), ``no_status``
(provisioned but Watcher has never reported — a booting consumer with an empty
replay and a genuinely silent Watcher land here, *distinct* from paused and
from healthy), ``watching`` (a status row exists; paused is a badge within
it), and ``degraded`` (an *action* against Watcher failed; the local render
path itself cannot degrade).

**Health.** Open vocabulary: ``"ok"`` is the only value that means healthy.
Every other value — ``"error"``, a future ``"degraded"``, one never seen —
is non-healthy and renders verbatim. Never test ``health != "error"``.
``health_reason`` / ``health_status_code`` pass through as stored; when to
show them is the ``watch_health`` macro's rule (archiver#371).

**Full fetch behind** (archiver#371, #172): a 304 advances
``last_observed_at`` exactly as a re-read does, so ``full_fetch_behind_ago``
is the age of ``last_full_fetch_at`` *only* when it is older than the
observation by more than ``FULL_FETCH_SAME_CYCLE`` - compared as datetimes,
never as rendered ages - else None. The slack exists because one cycle stamps
the two apart: the bytes before extraction, the observation after it.

**Next due** derives from ``last_attempt_at`` (a failing item attempts on
schedule while ``last_observed_at`` stands still) plus ``applied_interval``
where present — the cadence Watcher is actually running — falling back to the
announced interval.

**Cadence is the resolved interval** (archiver#364): the item's temporal
profile's stored result (archiver#365), else its own, else its host's default,
else none (Watcher's default) - ``resolve_interval``, the
function the announcement itself is built with. Reading the stored
``watch_spec`` instead showed no cadence for an inheriting item, and could
never flag its drift. ``next_due_at`` is deliberately not on the
wire: it moves every cycle and would have made the stream activity-rate-scaled.

**Drift.** ``info_items.announcement_generation`` against
``applied_generation``, aged from ``info_items.announced_at``; past
``DRIFT_ALERT_THRESHOLD`` it is an alert, not a curiosity.

**A pending toggle polls** (archiver#604): ``toggle_polls`` while
``pending_toggle`` is set and the announcement is younger than
``DRIFT_ALERT_THRESHOLD``. Past it the drift line is an alert, which says the
path is stuck better than a timer re-asking would.

**Check now is blocked** (archiver#603) wherever Watcher can only refuse it as
``paused``: ``check_blocked`` names why, else None (``check_block_reason``).

**The toggle's direction** (archiver#613): ``toggle_offer`` is ``"pause"``,
``"resume"`` or None for no toggle (``_toggle_offer``). ``watching`` names it by
Watcher's applied state. ``no_status`` names it by the announced one: the toggle
writes the desired state, so a paused-at-registration item's Resume is no guess.
Only an item with no announced opinion either way gets none there (#151).

**The first report polls** (archiver#613): ``report_polls`` while ``no_status``
and the announcement is younger than ``DRIFT_ALERT_THRESHOLD``, so the panel
reaches ``watching`` without a reload. Past it, an item Watcher never reports
on stops asking, as a stuck toggle does.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, TypedDict

from src.core.services.cadence_resolution import (
    ResolvedInterval,
    domain_interval,
    resolve_interval,
)
from src.core.services.registry_announcement import domain_suspended, resolved_active
from src.core.services.temporal_evaluation import MAX_INTERVAL_SECONDS
from src.dashboard.cadence import CADENCE_LABELS

if TYPE_CHECKING:
    from src.core.models import InfoItem, TemporalProfile, WatchStatus
    from src.core.models.domain import Domain

# How long applied may lag announced before the panel escalates the drift line
# to an alert. Delta propagation is seconds and the snapshot repair is hourly,
# so 15 minutes of lag means the announcement path is genuinely stuck, not slow.
DRIFT_ALERT_THRESHOLD = timedelta(minutes=15)

# The toggle poll's tick (archiver#604). Watcher applies an announcement in
# seconds (2026-12-04: a resume applied and fetched within ~45 s), so 5 s shows
# it promptly, and the window (DRIFT_ALERT_THRESHOLD) caps a tab at 180 reads.
TOGGLE_POLL_SECONDS = 5

# One fetch cycle stamps ``last_full_fetch_at`` when the bytes arrive and
# ``last_observed_at`` after extraction, so a plain 200 leaves the full fetch a
# little older (0.9-1.8 s on all 12 production rows, 2026-11-09). A 304 lands a
# cadence later, and the shortest the editor offers is an hour; bytes under five
# minutes older than the observation say nothing worth a line either way.
FULL_FETCH_SAME_CYCLE = timedelta(minutes=5)

_INTERVAL_RE = re.compile(r"^(\d+)([smhd])$")
_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_UNIT_LABELS = {"s": "sec", "m": "min", "h": "hr", "d": "day"}

# Ten years. The grammar puts no ceiling on the digit run, the wire type is an
# unconstrained ``str``, and the column is ``TEXT`` — so nothing between
# Watcher and this function caps the value, and ``timedelta`` overflows long
# before Python's int does. Anything past this is not a cadence, and treating
# it as unparseable degrades the panel (no next-due) instead of raising
# ``OverflowError`` out of the render (CR round 2, finding 11). The failure
# would also have been sticky rather than transient: the value is persisted
# before the panel ever reads it, so an unguarded raise breaks the page on
# every subsequent load. The constant is core's since #365, where profile writes
# refuse past it too.
_MAX_INTERVAL_SECONDS = MAX_INTERVAL_SECONDS


def parse_interval_seconds(interval: str | None) -> int | None:
    """Seconds for a Watcher interval string (``^[0-9]+[smhd]$``), else None.

    ``None`` also covers a well-formed interval too large to schedule from;
    callers already treat that as "no next-due", which is the honest reading.
    """
    if not interval:
        return None
    match = _INTERVAL_RE.fullmatch(str(interval).strip())
    if match is None:
        return None
    seconds = int(match.group(1)) * _UNIT_SECONDS[match.group(2)]
    if seconds > _MAX_INTERVAL_SECONDS:
        return None
    return seconds


def format_interval(interval: str | None) -> str:
    """Human label for an interval string: friendly where offered, ``~N unit``
    otherwise, ``""`` for absent/unparseable — same contract the SDK-era
    ``_format_cadence`` had."""
    if not interval:
        return ""
    interval = str(interval).strip()
    if interval in CADENCE_LABELS:
        return CADENCE_LABELS[interval]
    match = _INTERVAL_RE.fullmatch(interval)
    if match is None:
        return ""
    amount = int(match.group(1))
    unit = match.group(2)
    plural = "s" if (unit == "d" and amount != 1) else ""
    return f"~{amount} {_UNIT_LABELS[unit]}{plural}"


def format_age(dt: datetime | None, *, now: datetime) -> str | None:
    """Short relative age ("just now" / "5 min ago" / "2 days ago")."""
    if dt is None:
        return None
    aware = dt if dt.tzinfo is not None else dt.replace(tzinfo=UTC)
    seconds = max(0, int((now - aware).total_seconds()))
    if seconds < 60:
        return "just now"
    if seconds < 3600:
        return f"{seconds // 60} min ago"
    if seconds < 86400:
        return f"{seconds // 3600} hr ago"
    days = seconds // 86400
    return f"{days} day{'s' if days != 1 else ''} ago"


def _format_span(seconds: int) -> str:
    """Compact duration for drift ages and due offsets ("40m", "3h", "2d")."""
    if seconds < 60:
        return f"{seconds}s"
    if seconds < 3600:
        return f"{seconds // 60}m"
    if seconds < 86400:
        return f"{seconds // 3600}h"
    return f"{seconds // 86400}d"


class DriftContext(TypedDict):
    announced: int
    applied: int
    in_drift: bool
    ahead: bool
    alert: bool
    age: str | None


class WatchPanelContext(TypedDict):
    state: str
    health: str | None
    health_ok: bool
    health_reason: str | None
    health_status_code: int | None
    applied_active: bool | None
    desired_active: bool | None
    archived: bool
    suspended_by: str | None
    pending_toggle: str | None
    toggle_polls: bool
    toggle_offer: str | None
    report_polls: bool
    adoption_polls: bool
    check_blocked: str | None
    cadence: str
    cadence_tier: str | None
    own_cadence: str
    inherit_label: str
    applied_cadence: str
    cadence_drift: bool
    last_attempt_ago: str | None
    last_observed_ago: str | None
    full_fetch_behind_ago: str | None
    last_changed_ago: str | None
    next_due: str | None
    overdue: bool
    drift: DriftContext | None


def _drift(item: InfoItem, status: WatchStatus, *, now: datetime) -> DriftContext | None:
    announced = item.announcement_generation
    if announced <= 0:
        # Never announced — there is nothing to lag behind. Defensive after
        # archiver#161: the backfill lifted every un-bumped row to 1, so a
        # real item no longer reaches this branch. It stayed a *suppression*
        # rather than an alarm because it fires on a genuinely new item too.
        return None
    applied = status.applied_generation
    in_drift = applied < announced
    # Applied *ahead* of announced is not "in sync" — it means the consumer has
    # seen a generation this registry no longer knows it published (a restore
    # from backup, a generation reset). Rendering it as ✓ would fail in the
    # silent direction, which is the failure mode this panel exists to remove
    # (CR round 1, finding 6).
    ahead = applied > announced
    age_seconds: int | None = None
    if in_drift and item.announced_at is not None:
        age_seconds = max(0, int((now - item.announced_at).total_seconds()))
    return DriftContext(
        announced=announced,
        applied=applied,
        in_drift=in_drift,
        ahead=ahead,
        alert=in_drift
        and age_seconds is not None
        and age_seconds > DRIFT_ALERT_THRESHOLD.total_seconds(),
        age=_format_span(age_seconds) if age_seconds is not None else None,
    )


def _within_drift_window(item: InfoItem, *, now: datetime) -> bool:
    """The announcement is younger than the drift alert: a poll may still wait on it."""
    return item.announced_at is not None and now - item.announced_at <= DRIFT_ALERT_THRESHOLD


def _toggle_polls(item: InfoItem, pending_toggle: str | None, *, now: datetime) -> bool:
    """Poll for Watcher catching up, until the drift line would turn alert (#604)."""
    return pending_toggle is not None and _within_drift_window(item, now=now)


def _adoption_polls(
    item: InfoItem, drift: DriftContext | None, pending_toggle: str | None, *, now: datetime
) -> bool:
    """Poll for Watcher adopting a re-announcement, inside the same window (#618)."""
    return (
        drift is not None
        and drift["in_drift"]
        and pending_toggle is None
        and _within_drift_window(item, now=now)
    )


def _toggle_offer(*, archived: bool, suspended_by: str | None, active: bool | None) -> str | None:
    """Which way the Pause/Resume toggle writes, or None for no toggle (archiver#613).

    ``active`` is the state the label is named from: Watcher's applied one in
    ``watching``, the announced one in ``no_status``. Archived (Restore stands in,
    #361) and a suspended host (the wire ignores the item's own state, #360)
    offer none.
    """
    if archived or suspended_by is not None:
        return None
    return "pause" if active else "resume"


def check_block_reason(
    *,
    archived: bool,
    suspended_by: str | None,
    desired_active: bool | None,
    applied_active: bool | None,
) -> str | None:
    """Why Check now can't succeed, or None when it can (archiver#603).

    Watcher refuses a check on an item it holds paused. Announced paused
    (archived, a suspended host, or the item's own pause) blocks, a pause
    still in flight included. Applied paused blocks too, while a resume is
    in flight. ``None`` either side is no opinion: an item Watcher has never
    reported on stays checkable, as a check is how a first report is had.
    """
    if archived:
        return "Archived: restore the item to check it."
    if suspended_by is not None:
        return "Host suspended: resume the host to check it."
    if desired_active is False:
        return "Paused: resume watching to check it."
    if applied_active is False:
        if desired_active is True:
            return "Resume pending: Watcher hasn't applied it yet."
        return "Paused: resume watching to check it."
    return None


def _full_fetch_behind(status: WatchStatus, *, now: datetime) -> str | None:
    """Age of the last 200, only while it trails the last observation by more
    than one cycle's own stamping gap (#172, ``FULL_FETCH_SAME_CYCLE``)."""
    fetched, observed = status.last_full_fetch_at, status.last_observed_at
    if fetched is None or observed is None or observed - fetched <= FULL_FETCH_SAME_CYCLE:
        return None
    return format_age(fetched, now=now)


def inherit_label(host: Domain | None, resolved: ResolvedInterval) -> str:
    """What an item with no ``interval`` of its own announces, for the editor.

    Names the host's default when it has one. Otherwise it is Watcher's own
    default, deliberately left unnamed: printing Watcher's constant here would
    be a mirror of it (watcher#159).

    The domain tier is re-read only when a higher tier won, so
    ``resolve_interval`` never reached it: a malformed default warns once per
    render, not twice (CR 10). Otherwise the resolver's answer is the domain's.
    """
    if resolved.tier in ("domain", None):
        inherited = resolved.interval
    else:
        inherited = domain_interval(host)
    if inherited is None:
        return "Inherit: Watcher's default"
    return f"Inherit: {format_interval(inherited) or inherited} (domain)"


def build_watch_context(
    *,
    host: Domain | None,
    profile: TemporalProfile | None,
    is_announceable: bool,
    item: InfoItem,
    status: WatchStatus | None,
    last_changed_at: datetime | None,
    now: datetime,
) -> WatchPanelContext:
    """The whole panel, from three local facts plus announceability.

    ``is_announceable`` is membership of the announced set — an active binding
    whose source carries non-empty ``source_specs``, the same rule
    ``_collect_full_set`` publishes by. It is passed in rather than derived here
    because deriving it needs the DB and this function is deliberately pure.
    Required, not defaulted: either default would be a silent wrong answer for
    half the corpus.

    ``host`` is the announcing source's Domain row, ``None`` when it has none -
    required for the same reason. It decides two things the announcement does.
    A suspended host (archiver#360) names itself in ``suspended_by``, and
    ``desired_active`` is then the *announced* ``active``, ``false`` whatever the
    item's own ``watch_active``: compared against Watcher's applied pause, the
    item's own value would read as a resume that never lands. Its default
    cadence is the domain tier of the announced interval (archiver#364).

    ``profile`` is the item's ``TemporalProfile`` row, ``None`` when it has
    none - required likewise. Its stored result is the top tier (archiver#365),
    and ``cadence_tier`` names whichever tier won, so the panel can say a
    profile is setting the cadence.

    An archived item (archiver#361) resolves ``false`` the same way, through the
    same ``resolved_active``, and says so in ``archived``: the partials replace
    Pause/Resume with "Archived · Restore".
    """
    suspended_by = host.name if domain_suspended(host) else None
    resolved = resolve_interval(profile=profile, item=item, domain=host)
    announced_interval = resolved.interval
    # The item tier is valid exactly when it won: read once, warned once (CR 6).
    own = resolved.interval if resolved.tier == "item" else None
    cadence = format_interval(announced_interval)
    own_cadence = format_interval(own)
    inherits = inherit_label(host, resolved)
    archived = item.archived_at is not None
    desired_active = resolved_active(
        item.watch_active, archived=archived, host_suspended=suspended_by is not None
    )

    # Announceability is checked *before* the cache row, not after. A status row
    # can outlive the fact it describes — an item dropped from the announced set
    # is tombstoned to Watcher, but the cached row lingers until the status
    # stream catches up (or forever, if it never does). Reading the row first
    # would render `watching` for an item nothing is watching, with no affordance
    # to notice (CR round 1, finding 3 — inherited from the watcher_item_id era,
    # the reasoning unchanged by the change of key).
    #
    # archiver#142 moved this off `watcher_item_id`. Under announcements Archiver
    # never learns Watcher's primary key, so the old key would have reported
    # `not_watching` for every item — an inversion, not a failure.
    if not is_announceable or status is None:
        # Outside the announced set, or inside it with Watcher never having
        # reported — the fourth state, which must not read as paused or healthy.
        state = "no_status" if is_announceable else "not_watching"
        return WatchPanelContext(
            state=state,
            health=None,
            health_ok=False,
            health_reason=None,
            health_status_code=None,
            applied_active=None,
            desired_active=desired_active,
            archived=archived,
            suspended_by=suspended_by,
            pending_toggle=None,
            toggle_polls=False,
            toggle_offer=(
                _toggle_offer(archived=archived, suspended_by=suspended_by, active=desired_active)
                if is_announceable and desired_active is not None
                else None
            ),
            report_polls=is_announceable and _within_drift_window(item, now=now),
            adoption_polls=False,
            check_blocked=check_block_reason(
                archived=archived,
                suspended_by=suspended_by,
                desired_active=desired_active,
                applied_active=None,
            ),
            cadence=cadence,
            cadence_tier=resolved.tier,
            own_cadence=own_cadence,
            inherit_label=inherits,
            applied_cadence="",
            cadence_drift=False,
            last_attempt_ago=None,
            last_observed_ago=None,
            full_fetch_behind_ago=None,
            last_changed_ago=format_age(last_changed_at, now=now),
            next_due=None,
            overdue=False,
            drift=None,
        )

    effective_interval = status.applied_interval or announced_interval
    next_due: str | None = None
    overdue = False
    interval_seconds = parse_interval_seconds(effective_interval)
    if interval_seconds is not None and status.last_attempt_at is not None:
        due_at = status.last_attempt_at + timedelta(seconds=interval_seconds)
        delta = int((due_at - now).total_seconds())
        if delta >= 0:
            next_due = f"in {_format_span(delta)}"
        else:
            next_due = f"overdue by {_format_span(-delta)}"
            overdue = True

    # A cadence-only divergence is invisible in the generations: applied_active
    # holds, applied_generation catches up, and the panel would read clean while
    # the announced policy is ignored — applied_interval exists for exactly this.
    cadence_drift = (
        status.applied_interval is not None
        and announced_interval is not None
        and status.applied_interval != announced_interval
    )

    pending_toggle: str | None = None
    if desired_active is not None and status.applied_active is not None:
        if desired_active != status.applied_active:
            pending_toggle = "resume" if desired_active else "pause"
    drift = _drift(item, status, now=now)

    return WatchPanelContext(
        state="watching",
        health=status.health,
        health_ok=status.health == "ok",
        health_reason=status.health_reason,
        health_status_code=status.health_status_code,
        applied_active=status.applied_active,
        desired_active=desired_active,
        archived=archived,
        suspended_by=suspended_by,
        pending_toggle=pending_toggle,
        toggle_polls=_toggle_polls(item, pending_toggle, now=now),
        toggle_offer=_toggle_offer(
            archived=archived, suspended_by=suspended_by, active=status.applied_active
        ),
        report_polls=False,
        adoption_polls=_adoption_polls(item, drift, pending_toggle, now=now),
        check_blocked=check_block_reason(
            archived=archived,
            suspended_by=suspended_by,
            desired_active=desired_active,
            applied_active=status.applied_active,
        ),
        cadence=cadence,
        cadence_tier=resolved.tier,
        own_cadence=own_cadence,
        inherit_label=inherits,
        applied_cadence=format_interval(status.applied_interval),
        cadence_drift=cadence_drift,
        last_attempt_ago=format_age(status.last_attempt_at, now=now),
        last_observed_ago=format_age(status.last_observed_at, now=now),
        full_fetch_behind_ago=_full_fetch_behind(status, now=now),
        last_changed_ago=format_age(last_changed_at, now=now),
        next_due=next_due,
        overdue=overdue,
        drift=drift,
    )
