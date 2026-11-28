"""Each ``/api/v1`` route's declared key scope (archiver#381).

A route declares its scope once, in its decorator::

    @router.get("", openapi_extra=requires("read"))

The declaration is data on the route, not a dependency: ``require_api_key``
(the router's one check) reads it off the matched route, and the OpenAPI
publishes it on the operation as ``x-api-key-scope``, where a caller can see
what a key needs before it calls. A route that declares nothing needs
``admin``. ``tests/api/test_key_scopes.py`` holds the census and the table;
``docs/API_KEYS.md`` says why each route sits where it does.
"""

from src.core.key_scope import KEY_SCOPES, KeyScope

SCOPE_EXTENSION = "x-api-key-scope"


def requires(scope: KeyScope) -> dict[str, str]:
    """The ``openapi_extra`` that declares a route needs ``scope``.

    A value outside the three is a ``ValueError`` at import, so a typo can't
    reach a running service as an undeclared (``admin``) route.
    """
    if scope not in KEY_SCOPES:
        raise ValueError(f"unknown API key scope {scope!r}; expected one of {KEY_SCOPES}")
    return {SCOPE_EXTENSION: scope}
