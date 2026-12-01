"""Versioned URLs for the dashboard's static assets, and how to cache them (#584).

Each asset URL carries the build it was rendered by, as ``?v=<build_id>``, so a
deploy changes every URL and an open browser fetches the new CSS and JS on its
next page load. The response then says how long to keep it:

- ``v`` equals the **live** build: ``IMMUTABLE``, a year, never revalidated. The
  bytes behind that URL cannot change until the next deploy, which changes the
  URL.
- anything else - no ``v``, an older build's (a page rendered before the switch,
  still open in a tab), or no build at all: ``REVALIDATE``. That request gets
  the *current* file, which may not be the bytes its ``v`` named, so it must not
  be stored as immutable.

Outside a release (8001, the test suite, a worktree) ``build_id()`` is ``None``:
URLs are unversioned and every response is ``no-cache``, so a CSS edit shows on
the next plain reload through an ``ETag`` 304.

``static_url`` needs neither a request nor the route table, so the error pages
can call it while the thing that failed is the request itself (``_error.html``).

URLs reach only a *full* load. A boosted navigation keeps the page's ``<head>``,
so every full page also names its build in ``<meta name="archiver-build">``
(``page_build``), and ``static/stale-build.js`` turns a boosted GET whose
response names another build into a full load (#586).
"""

from urllib.parse import parse_qs

from starlette.responses import Response
from starlette.staticfiles import StaticFiles
from starlette.types import Scope

from src.core.build import build_id

#: Where ``register_dashboard`` mounts ``static/``.
STATIC_MOUNT = "/dashboard/static"

#: A request for the live build's URL.
IMMUTABLE = "public, max-age=31536000, immutable"
#: Every other request: store it, but revalidate before each use.
REVALIDATE = "no-cache"


def static_url(path: str) -> str:
    """The root-relative URL of ``static/<path>``, versioned by the live build."""
    build = build_id()
    url = f"{STATIC_MOUNT}/{path}"
    return f"{url}?v={build}" if build else url


def page_build() -> str:
    """The live build for ``<meta name="archiver-build">``; empty outside a release."""
    return build_id() or ""


def cache_control(scope: Scope) -> str:
    """``IMMUTABLE`` when the request's ``v`` is the live build, else ``REVALIDATE``."""
    build = build_id()
    query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
    return IMMUTABLE if build and query.get("v") == [build] else REVALIDATE


class VersionedStaticFiles(StaticFiles):
    """``StaticFiles`` that sets ``Cache-Control`` from the request's ``v``.

    On every file response, 304s included (RFC 9111 §4.3.4: a 304 refreshes the
    stored headers). A 404 or 405 raises before this runs and stays as it was.
    """

    async def get_response(self, path: str, scope: Scope) -> Response:
        """The file, with the header its request earns."""
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = cache_control(scope)
        return response
