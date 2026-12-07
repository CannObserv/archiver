"""The browser wait's form fields (archiver#615)."""

import pytest

from src.dashboard.capture_view import describe_wait
from src.dashboard.wait_form import wait_fields


@pytest.mark.parametrize(
    ("wait", "seconds"),
    [
        (None, ""),
        ({"kind": "delay", "seconds": 2.5}, "2.5"),
        ({"kind": "delay", "seconds": 2}, "2"),
        # CR 2: a stored map the grammar refuses prefills as stored, never raises.
        ({"kind": "delay"}, ""),
        ({"kind": "delay", "seconds": "5"}, "5"),
    ],
)
def test_wait_fields_prefill_the_seconds(wait, seconds):
    assert wait_fields(wait)["wait_seconds"] == seconds


@pytest.mark.parametrize(
    ("wait", "phrase"),
    [
        ({"kind": "delay", "seconds": 2.5}, "2.5 s after load"),
        ({"kind": "delay"}, "null s after load"),
        ({"kind": "delay", "seconds": "5"}, '"5" s after load'),
    ],
)
def test_describe_wait_shows_a_bad_seconds_as_stored(wait, phrase):
    assert describe_wait(wait) == phrase
