"""The API key scope vocabulary: ``read`` < ``create`` < ``admin`` (archiver#381)."""

import pytest

from src.core.key_scope import (
    DEFAULT_KEY_SCOPE,
    KEY_SCOPES,
    STRICTEST_KEY_SCOPE,
    scope_allows,
)


def test_the_scopes_are_ordered_narrowest_first():
    assert KEY_SCOPES == ("read", "create", "admin")


def test_a_key_defaults_to_the_narrowest_and_a_route_to_the_strictest():
    assert DEFAULT_KEY_SCOPE == "read"
    assert STRICTEST_KEY_SCOPE == "admin"


@pytest.mark.parametrize(
    ("held", "required", "allowed"),
    [
        ("read", "read", True),
        ("read", "create", False),
        ("read", "admin", False),
        ("create", "read", True),
        ("create", "create", True),
        ("create", "admin", False),
        ("admin", "read", True),
        ("admin", "create", True),
        ("admin", "admin", True),
    ],
)
def test_a_scope_allows_its_own_level_and_every_level_below(held, required, allowed):
    assert scope_allows(held, required) is allowed


@pytest.mark.parametrize(("held", "required"), [("root", "read"), ("admin", "root")])
def test_an_unknown_scope_allows_nothing(held, required):
    """A value outside the three fails closed on either side of the comparison."""
    assert scope_allows(held, required) is False
