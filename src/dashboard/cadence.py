"""Fetch-cadence options offered by the dashboard.

The cadence **values** offered at registration and their human-readable labels.
Deliberately narrower than what is valid: the grammar an interval must satisfy
(``^[0-9]+[smhd]$``, what Watcher's ``parse_interval`` accepts) is owned by
``src/core/watch_spec_schema/v1.json``, and a WatchSpec may legitimately hold an
interval that is not offered here — an imported per-domain default, say. This
module is the UI subset, not the vocabulary.

Cadence became Archiver-owned in archiver#150 (``info_items.watch_spec``), and
the control-plane cutover (archiver#158) made this vocabulary the *editor's* as
well as the registration form's: the InfoItem detail panel's cadence selector is
built from ``CADENCE_LABELS``, and ``POST /watch-cadence`` parses through
``resolve_cadence`` below rather than the schema alone. Nothing reads Watcher's
``default_schedule_config`` any more — that display moved to ``watch_spec`` in
archiver#151.

**Other… (archiver#614).** The list gained ``15m`` and ``30m``, and every form
that offers it (the wizard, the item's cadence editor, the domain default) ends
in an Other… option revealing a text field. ``resolve_cadence`` is the one
parser all three post through: a listed value, blank, or a typed interval held
to the schema's grammar, a one-minute floor - Watcher's ``schedule_tick`` runs
once a minute, so ``30s`` would be accepted and quietly behave as ``1m`` - and a
366-day ceiling, past which Watcher's scheduler overflows (CR 1).
``Domain.min_interval_seconds`` is request spacing, not a cadence floor, and
plays no part. The value already stored passes back unfloored, so an imported
or API-set interval never strands a re-save; the ceiling holds for it too.
"""

from __future__ import annotations

import re

from src.core.watch_spec_schema.validator import validate_watch_spec

# Ordered mapping of Watcher interval string → human-readable label. Order is
# the display order in the registration dropdown.
CADENCE_LABELS: dict[str, str] = {
    "15m": "Every 15 minutes",
    "30m": "Every 30 minutes",
    "1h": "Hourly",
    "6h": "Every 6 hours",
    "1d": "Daily",
    "7d": "Weekly",
}

# Interval strings offered as registration options.
CADENCE_OPTIONS: tuple[str, ...] = tuple(CADENCE_LABELS)

# Visual default selected in the registration dropdown.
DEFAULT_CADENCE = "1d"

#: The select's value for "Other…". Not in the grammar (no digits), so it can
#: never be stored as an interval.
OTHER = "other"

#: Watcher's ``schedule_tick`` runs every minute: nothing finer is real.
MIN_CADENCE_SECONDS = 60

#: A year and a day. Watcher's ``schedule_tick`` adds the interval to
#: ``last_checked_at`` unguarded: past year 9999 that raises ``OverflowError``
#: and stops the tick for every item (#614 CR 1). Held even for the stored
#: interval - a value this large is a hazard, not policy to protect.
MAX_CADENCE_SECONDS = 366 * 86400
_TOO_LONG = "“{}” is over a year: Watcher would barely ever check it."

_UNIT_SECONDS = {"s": 1, "m": 60, "h": 3600, "d": 86400}
_INTERVAL_RE = re.compile(r"^(\d+)([smhd])$")


class CadenceRefused(ValueError):
    """The posted cadence can't be stored; ``str(exc)`` is the operator-facing reason."""


def _in_grammar(interval: str) -> bool:
    ok, _errors = validate_watch_spec({"schema_version": 1, "interval": interval})
    return ok


def _seconds(interval: str) -> int:
    match = _INTERVAL_RE.match(interval)
    if match is None:  # unreachable once _in_grammar passed; refuse rather than guess
        raise CadenceRefused(f"“{interval}” is not a valid interval.")
    return int(match.group(1)) * _UNIT_SECONDS[match.group(2)]


def resolve_cadence(choice: str, other: str, *, stored: str | None = None) -> str:
    """The interval a cadence form posted, or ``""`` for blank.

    ``choice`` is the select's value, ``other`` the Other… field's (ignored
    unless ``choice`` is :data:`OTHER`). ``stored`` is the interval already
    stored, which passes back held only to the grammar. Raises
    :class:`CadenceRefused` with the reason to show.
    """
    if choice == "":
        return ""
    if choice != OTHER:
        if choice in CADENCE_OPTIONS:
            return choice
        if choice == stored and _in_grammar(choice):
            if _seconds(choice) > MAX_CADENCE_SECONDS:
                raise CadenceRefused(_TOO_LONG.format(choice))
            return choice
        raise CadenceRefused(f"“{choice}” is not one of the offered cadences.")
    typed = other.strip()
    if not typed:
        raise CadenceRefused("Type an interval for Other…, e.g. 45m.")
    if not _in_grammar(typed):
        raise CadenceRefused(f"“{typed}” is not an interval: a number then s, m, h or d, e.g. 45m.")
    if _seconds(typed) > MAX_CADENCE_SECONDS:
        raise CadenceRefused(_TOO_LONG.format(typed))
    if typed != stored and _seconds(typed) < MIN_CADENCE_SECONDS:
        raise CadenceRefused(f"“{typed}” is under a minute: Watcher checks at most once a minute.")
    return typed
