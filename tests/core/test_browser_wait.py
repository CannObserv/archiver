"""The browser wait condition, shared by viewport capture and browser fetch (archiver#615)."""

import json
import math

import pytest
from co_core.pure.models.changes import DelayWaitEmit, NetworkIdleWaitEmit, SelectorWaitEmit
from pydantic import ValidationError

from src.core import capture_policy
from src.core.browser_wait import (
    MAX_DELAY_SECONDS,
    MAX_SELECTOR_LENGTH,
    BrowserWait,
    canonical_wait,
    validate_wait,
    wait_emit,
    wait_summary,
    wait_text,
)

#: #621's case: rows, or the empty state's ``div#no-data``, never the header alone.
PREFILED = {
    "kind": "selector",
    "selector": "#prefiledBillsTable tbody tr, #prefiledBillsTable #no-data",
}


def test_capture_policy_uses_the_shared_grammar():
    """One grammar for both commands: capture's wait is this module's class."""
    assert capture_policy.CapturePolicy.model_fields["wait"].annotation == BrowserWait | None
    assert capture_policy.MAX_DELAY_SECONDS == MAX_DELAY_SECONDS


@pytest.mark.parametrize(
    "wait",
    [
        {"kind": "networkidle"},
        PREFILED,
        {"kind": "delay", "seconds": 2.5},
        {"kind": "delay", "seconds": MAX_DELAY_SECONDS},
    ],
)
def test_valid_waits_validate(wait):
    assert BrowserWait.model_validate(wait).kind == wait["kind"]


@pytest.mark.parametrize(
    "wait",
    [
        {},
        {"kind": "load"},
        {"kind": "selector", "selector": "  "},
        {"kind": "networkidle", "seconds": 1},
        {"kind": "networkidle", "extra": 1},
        # co-core's registry Emit accepts this; Replicator refuses it every cycle.
        {"kind": "delay", "seconds": MAX_DELAY_SECONDS + 1},
        {"kind": "delay", "seconds": math.inf},
        {"kind": "selector", "selector": "a" * (MAX_SELECTOR_LENGTH + 1)},
    ],
)
def test_invalid_waits_are_refused(wait):
    with pytest.raises(ValidationError):
        BrowserWait.model_validate(wait)


@pytest.mark.parametrize(
    ("wait", "expected"),
    [
        (None, None),
        ({"kind": "networkidle", "selector": None, "seconds": None}, {"kind": "networkidle"}),
        (PREFILED, PREFILED),
        ({"kind": "delay", "seconds": 2}, {"kind": "delay", "seconds": 2}),
    ],
)
def test_canonical_wait_drops_unused_fields(wait, expected):
    """The stored shape: only the kind's own fields, never the Emit's explicit nulls."""
    assert canonical_wait(wait) == expected


def test_canonical_wait_refuses_an_invalid_document():
    with pytest.raises(ValidationError):
        canonical_wait({"kind": "delay"})


def test_wait_text_is_canonical_json_and_none_for_no_wait():
    """The fetch_discontinuities spelling: key order and nulls never make two texts differ."""
    assert wait_text(None) is None
    one = wait_text({"selector": "#a", "kind": "selector"})
    other = wait_text({"kind": "selector", "selector": "#a", "seconds": None})
    assert one == other == '{"kind":"selector","selector":"#a"}'
    assert json.loads(one) == {"kind": "selector", "selector": "#a"}


@pytest.mark.parametrize(
    ("wait", "emit_type"),
    [
        (None, type(None)),
        ({"kind": "networkidle"}, NetworkIdleWaitEmit),
        (PREFILED, SelectorWaitEmit),
        ({"kind": "delay", "seconds": 1}, DelayWaitEmit),
    ],
)
def test_wait_emit_is_co_cores_variant(wait, emit_type):
    model = None if wait is None else BrowserWait.model_validate(wait)
    assert isinstance(wait_emit(model), emit_type)


def test_validate_wait_reports_in_the_sweep_shape():
    assert validate_wait(PREFILED) == (True, [])
    ok, errors = validate_wait({"kind": "delay", "seconds": 0})
    assert ok is False
    assert errors and all(set(e) == {"path", "message"} for e in errors)


@pytest.mark.parametrize(
    ("text", "phrase"),
    [
        (None, "none"),
        ('{"kind":"networkidle"}', "networkidle"),
        ('{"kind":"selector","selector":"#a, #b"}', "selector #a, #b"),
        ('{"kind":"delay","seconds":2.5}', "delay 2.5 s"),
        ("not json", "not json"),
    ],
)
def test_wait_summary_phrases_a_stored_text(text, phrase):
    assert wait_summary(text) == phrase


def test_wait_text_spells_an_invalid_map_as_stored():
    """CR 1: a stored map the grammar refuses still has a history text."""
    assert wait_text({"seconds": 45, "kind": "delay"}) == '{"kind":"delay","seconds":45}'


@pytest.mark.parametrize(
    ("text", "phrase"),
    [('{"kind":"delay"}', "delay null s"), ('{"kind":"delay","seconds":"5"}', 'delay "5" s')],
)
def test_wait_summary_shows_a_bad_seconds_as_stored(text, phrase):
    """CR 2: history the grammar now refuses still reads, never raises."""
    assert wait_summary(text) == phrase
