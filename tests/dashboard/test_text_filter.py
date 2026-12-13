"""The dashboard's free-text filter value (archiver#649 CR 1)."""

import pytest

from src.dashboard.text_filter import free_text


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("  needle ", "needle"),
        ("nee\x00dle", "needle"),
        ("\x00", None),
        (" \x00 ", None),
        ("100%_", "100%_"),
    ],
)
def test_free_text_drops_nul_strips_and_blank_is_none(value, expected):
    assert free_text(value) == expected
