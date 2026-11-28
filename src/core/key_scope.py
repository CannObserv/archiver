"""API key scopes: ``read`` < ``create`` < ``admin`` (archiver#381).

A key's scope allows every ``/api/v1`` route at its level and below. Each route
declares the scope it needs (``src/api/scopes.py``); one with no declaration
needs ``admin``. Which route sits where, and why: ``docs/API_KEYS.md``.

Named ``KeyScope``, never ``Scope``: that is a notification subscription's
domain-or-item scope (``src/api/schemas/notification_subscription.py``).
"""

from typing import Literal, get_args

KeyScope = Literal["read", "create", "admin"]

KEY_SCOPES: tuple[KeyScope, ...] = get_args(KeyScope)
"""Every scope, narrowest first: the order ``scope_allows`` compares by."""

DEFAULT_KEY_SCOPE: KeyScope = "read"
"""What a key gets when nothing names a scope: the migration's existing keys, an
``INSERT`` that omits the column, the dashboard form's preselection."""

STRICTEST_KEY_SCOPE: KeyScope = "admin"
"""What a route with no declared scope needs."""


def scope_allows(held: str, required: str) -> bool:
    """Whether a key holding ``held`` may call a route that needs ``required``.

    A value outside the three on either side allows nothing: it fails closed.
    """
    if held not in KEY_SCOPES or required not in KEY_SCOPES:
        return False
    return KEY_SCOPES.index(held) >= KEY_SCOPES.index(required)
