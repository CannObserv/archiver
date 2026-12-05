"""The dashboard's cadence vocabulary and its one parser (archiver#614)."""

from __future__ import annotations

import pytest

from src.dashboard.cadence import (
    CADENCE_LABELS,
    CADENCE_OPTIONS,
    DEFAULT_CADENCE,
    OTHER,
    CadenceRefused,
    resolve_cadence,
)


def test_sub_hourly_steps_lead_the_list() -> None:
    assert CADENCE_OPTIONS == ("15m", "30m", "1h", "6h", "1d", "7d")
    assert CADENCE_LABELS["15m"] == "Every 15 minutes"
    assert CADENCE_LABELS["30m"] == "Every 30 minutes"
    assert DEFAULT_CADENCE == "1d"


def test_other_is_not_an_interval() -> None:
    """The sentinel must never collide with the grammar, or it could be stored."""
    assert OTHER not in CADENCE_OPTIONS
    with pytest.raises(CadenceRefused):
        resolve_cadence(OTHER, "")


@pytest.mark.parametrize("value", ["15m", "30m", "1h", "7d"])
def test_a_listed_value_passes(value: str) -> None:
    assert resolve_cadence(value, "") == value


def test_blank_is_blank() -> None:
    """Inherit (item editor) or no default (domain): the caller's meaning."""
    assert resolve_cadence("", "") == ""


def test_a_listed_choice_ignores_a_stale_other_field() -> None:
    """The field stays in the form, hidden, after the operator picks a list value."""
    assert resolve_cadence("6h", "45m") == "6h"


@pytest.mark.parametrize(("typed", "stored"), [("45m", "45m"), (" 45m ", "45m"), ("2h", "2h")])
def test_other_passes_any_grammar_interval_from_a_minute(typed: str, stored: str) -> None:
    assert resolve_cadence(OTHER, typed) == stored


def test_other_at_the_floor_passes() -> None:
    assert resolve_cadence(OTHER, "1m") == "1m"
    assert resolve_cadence(OTHER, "60s") == "60s"


@pytest.mark.parametrize("typed", ["30s", "59s", "0m"])
def test_other_under_a_minute_is_refused(typed: str) -> None:
    """Watcher's schedule_tick runs once a minute: 30s would quietly mean 1m."""
    with pytest.raises(CadenceRefused, match="at most once a minute"):
        resolve_cadence(OTHER, typed)


@pytest.mark.parametrize("typed", ["abc", "15", "15 m", "15M", "1w", "-5m"])
def test_other_outside_the_grammar_is_refused(typed: str) -> None:
    with pytest.raises(CadenceRefused, match="e.g. 45m"):
        resolve_cadence(OTHER, typed)


def test_other_blank_is_refused() -> None:
    with pytest.raises(CadenceRefused, match="Type an interval"):
        resolve_cadence(OTHER, "  ")


def test_a_hand_posted_choice_outside_the_list_is_refused() -> None:
    with pytest.raises(CadenceRefused, match="not one of the offered cadences"):
        resolve_cadence("45m", "")


def test_the_stored_interval_passes_back_even_under_the_floor() -> None:
    """An imported or API-set value must not strand the form on re-save: the
    domain form saves its minimum interval alongside, and would be blocked."""
    assert resolve_cadence(OTHER, "30s", stored="30s") == "30s"
    assert resolve_cadence("30s", "", stored="30s") == "30s"


def test_the_stored_interval_is_still_held_to_the_grammar() -> None:
    """A hand-edited row holding garbage is refused, not announced."""
    with pytest.raises(CadenceRefused):
        resolve_cadence(OTHER, "garbage", stored="garbage")


def test_other_at_the_ceiling_passes() -> None:
    assert resolve_cadence(OTHER, "366d") == "366d"


@pytest.mark.parametrize("typed", ["367d", "2932896d", "99999999999m", "9" * 40 + "s"])
def test_other_over_a_year_is_refused(typed: str) -> None:
    """CR 1: Watcher's schedule_tick adds the interval to last_checked_at, unguarded;
    past year 9999 that raises OverflowError and stops the tick for every item."""
    with pytest.raises(CadenceRefused, match="over a year"):
        resolve_cadence(OTHER, typed)


def test_the_ceiling_holds_even_for_the_stored_interval() -> None:
    """Unlike the floor: a stored interval this large is a hazard, not policy to protect."""
    with pytest.raises(CadenceRefused, match="over a year"):
        resolve_cadence(OTHER, "2932896d", stored="2932896d")
    with pytest.raises(CadenceRefused, match="over a year"):
        resolve_cadence("2932896d", "", stored="2932896d")
