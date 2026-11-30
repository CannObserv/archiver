"""httpx2's network, stood in for in every test (archiver#519, #520).

Power Map's and Notifier's SDKs send through **httpx2**, which shares no class
with httpx, so respx never sees their requests: a respx-mocked test would reach
the real network, and ``assert not respx_mock.calls`` would pass however many
calls were made. ``httpx2.alias_httpx()`` would fix respx by running the whole
process on httpx2, but production runs co-core-aio, ``archiver-client`` and
Archiver's own clients on httpx, so the suite would test a different stack.

Instead, :func:`tests.conftest.httpx2_wire` (autouse) patches the two classes
that open a socket, ``httpx2.AsyncHTTPTransport.handle_async_request`` and
``httpx2.HTTPTransport.handle_request``, for each test. A request reaches only
the routes the test planted, and any other fails the test with
``AssertionError``, which no adapter catches. An ``httpx2.MockTransport`` (Power
Map's tests inject one) is neither class, so it's unaffected. httpx, and so
respx, are never touched.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

import httpx2

Answer = httpx2.Response | Exception | Callable[[httpx2.Request], httpx2.Response]


@dataclass
class Route:
    """One ``METHOD url`` the test answers: a response, an exception to raise, or a handler."""

    method: str
    url: httpx2.URL
    answer: Answer
    calls: list[httpx2.Request] = field(default_factory=list)

    @property
    def last(self) -> httpx2.Request:
        return self.calls[-1]


class Httpx2Wire:
    """The routes a test planted, and every request httpx2 tried to send."""

    def __init__(self) -> None:
        self.routes: list[Route] = []
        self.calls: list[httpx2.Request] = []

    def route(self, method: str, url: str, answer: Answer) -> Route:
        """Answer ``METHOD url`` (exact, query included) with ``answer``."""
        planted = Route(method.upper(), httpx2.URL(url), answer)
        self.routes.append(planted)
        return planted

    async def send(self, request: httpx2.Request) -> httpx2.Response:
        """The async transport's stand-in."""
        await request.aread()
        return self.send_sync(request)

    def send_sync(self, request: httpx2.Request) -> httpx2.Response:
        """The sync transport's stand-in; the async one ends here once the body is read."""
        request.read()
        self.calls.append(request)
        for planted in self.routes:
            if planted.method == request.method and planted.url == request.url:
                planted.calls.append(request)
                return _answer(planted.answer, request)
        raise AssertionError(f"unrouted httpx2 request: {request.method} {request.url}")


def _answer(answer: Answer, request: httpx2.Request) -> httpx2.Response:
    if isinstance(answer, Exception):
        raise answer
    if isinstance(answer, httpx2.Response):
        # A fresh copy per call: a route answered twice must not hand out a read stream.
        return httpx2.Response(answer.status_code, headers=answer.headers, content=answer.content)
    return answer(request)
