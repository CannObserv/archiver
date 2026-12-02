"""Every ``/dashboard`` response names the build that served it (#589).

#586 compares a boosted response's ``<meta name="archiver-build">`` with the
page's own. A partial - a poll, a row save, a 204 - has no ``<meta>``, so the
build rides a header, and ``static/stale-build.js`` compares that with the
page's ``<meta>``, which stays the page's source of truth.

Two writers, one header, because Starlette sends a response from two places:

- ``BuildHeaderMiddleware`` (pure ASGI, so no ``BaseHTTPMiddleware`` contextvar
  or streaming caveats) stamps everything that passes through the stack: pages,
  partials, 204s, redirects, static files, and the 404/422 error pages, whose
  handlers run inside it.
- The ``Exception`` handler runs in ``ServerErrorMiddleware``, *outside* every
  user middleware, so the dashboard's 500 never passes through the first. Its
  renderer (``errors._render``) adds ``build_headers()`` itself.

Outside a release ``build_id()`` is ``None`` and no response carries the header;
the JS reads a missing or empty one alike, as "don't act". ``/api/v1`` and
``/health`` never carry it.
"""

from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from src.core.build import build_id

#: Names the build that rendered a ``/dashboard`` response; absent outside a release.
BUILD_HEADER = "X-Archiver-Build"

_PREFIX = "/dashboard"


def is_dashboard_path(path: str) -> bool:
    """``/dashboard`` itself or anything under it; not a path that merely starts so."""
    return path == _PREFIX or path.startswith(_PREFIX + "/")


def build_headers() -> dict[str, str]:
    """The header for a dashboard response: ``{}`` outside a release."""
    build = build_id()
    return {BUILD_HEADER: build} if build else {}


class BuildHeaderMiddleware:
    """Set ``BUILD_HEADER`` on every ``/dashboard`` response that passes through."""

    def __init__(self, app: ASGIApp) -> None:
        """Wrap ``app``."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Pass through, stamping the response start of a dashboard request."""
        headers = build_headers()
        if scope["type"] != "http" or not headers or not is_dashboard_path(scope["path"]):
            await self.app(scope, receive, send)
            return

        async def send_with_build(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).update(headers)
            await send(message)

        await self.app(scope, receive, send_with_build)
