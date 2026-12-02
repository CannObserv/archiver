"""Every ``/dashboard`` response names the build that served it (#589).

#586 compares the page's ``<meta name="archiver-build">`` with a boosted
response's; a partial (a poll, a row save, a 204) carries no ``<meta>``, so the
build rides a response header instead, and ``stale-build.js`` compares that.

The rule under test:

- inside a release, every response under ``/dashboard`` carries
  ``X-Archiver-Build: <build>``: pages, partials, 204s, redirects, static files,
  and every error shape, fragment or document - the 500 included, which
  Starlette sends from ``ServerErrorMiddleware``, outside any user middleware;
- outside a release (8001, the suite) no response carries it;
- nothing outside ``/dashboard`` carries it: ``/api/v1`` and ``/health`` stay as
  they were.
"""

import pytest
from fastapi import Response
from fastapi.responses import PlainTextResponse, RedirectResponse

from src.dashboard import build_header
from src.dashboard.build_header import BUILD_HEADER

_BUILD = "abc123def456"
_AUTH = {"X-ExeDev-UserID": "ext-build", "X-ExeDev-Email": "build@example.com"}
_PARTIAL = {"HX-Request": "true"}
_BOOSTED = {"HX-Request": "true", "HX-Boosted": "true"}


@pytest.fixture
def live_build(monkeypatch):
    """Pose as a release whose ``REVISION`` is ``build``; returns the setter."""

    def _set(build: str | None) -> None:
        monkeypatch.setattr(build_header, "build_id", lambda: build)

    _set(_BUILD)
    return _set


@pytest.fixture
def build_app(boom_app):
    """``boom_app`` plus the response shapes the header must reach."""

    @boom_app.get("/dashboard/ok")
    async def _ok() -> PlainTextResponse:
        return PlainTextResponse("<div>fragment</div>")

    @boom_app.get("/dashboard/unchanged")
    async def _unchanged() -> Response:
        return Response(status_code=204)

    @boom_app.post("/dashboard/saved")
    async def _saved() -> RedirectResponse:
        return RedirectResponse("/dashboard/ok", status_code=303)

    @boom_app.get("/health")
    async def _health() -> dict:
        return {"status": "ok"}

    @boom_app.get("/api/v1/thing")
    async def _api_thing() -> dict:
        return {"ok": True}

    @boom_app.get("/dashboard-lookalike")
    async def _lookalike() -> PlainTextResponse:
        return PlainTextResponse("not the dashboard")

    @boom_app.get("/dashboard-lookalike/boom")
    async def _lookalike_boom() -> PlainTextResponse:
        raise RuntimeError("not the dashboard either")

    return boom_app


# (method, path, headers, expected status): every shape a dashboard response takes.
_DASHBOARD = [
    pytest.param("GET", "/dashboard/ok", {**_AUTH, **_PARTIAL}, 200, id="partial-200"),
    pytest.param("GET", "/dashboard/unchanged", {**_AUTH, **_PARTIAL}, 204, id="poll-204"),
    pytest.param("POST", "/dashboard/saved", _AUTH, 303, id="post-redirect-303"),
    pytest.param("GET", "/dashboard/", {}, 307, id="auth-redirect-307"),
    pytest.param("GET", "/dashboard/missing", {**_AUTH, **_PARTIAL}, 404, id="404-fragment"),
    pytest.param("GET", "/dashboard/missing", {**_AUTH, **_BOOSTED}, 404, id="404-document"),
    pytest.param("GET", "/dashboard/no-such-page", _AUTH, 404, id="404-unrouted"),
    pytest.param("POST", "/dashboard/needs-form", {**_AUTH, **_PARTIAL}, 422, id="422-fragment"),
    pytest.param("GET", "/dashboard/boom", {**_AUTH, **_PARTIAL}, 500, id="500-fragment"),
    pytest.param("GET", "/dashboard/boom", _AUTH, 500, id="500-document"),
    pytest.param("GET", "/dashboard/static/flash.js", {}, 200, id="static"),
]

_ELSEWHERE = [
    pytest.param("GET", "/health", {}, 200, id="health"),
    pytest.param("GET", "/api/v1/thing", {}, 200, id="api-200"),
    pytest.param("GET", "/api/v1/boom", {}, 500, id="api-500"),
    pytest.param("GET", "/api/v1/no-such-route", {}, 404, id="api-404"),
    pytest.param("GET", "/dashboard-lookalike", {}, 200, id="prefix-not-a-path-segment"),
    # The 500 renderer and the middleware share one rule (CR 2).
    pytest.param("GET", "/dashboard-lookalike/boom", {}, 500, id="prefix-500-is-the-apis"),
]


@pytest.fixture
async def build_client(build_app, boom_client):
    """``boom_client`` over ``build_app``: handlers answer, nothing re-raises."""
    return boom_client


@pytest.mark.parametrize(("method", "path", "headers", "status"), _DASHBOARD)
async def test_a_release_names_its_build_on_every_dashboard_response(
    live_build, build_client, method, path, headers, status
):
    r = await build_client.request(method, path, headers=headers, follow_redirects=False)

    assert r.status_code == status
    assert r.headers.get_list(BUILD_HEADER) == [_BUILD]


@pytest.mark.parametrize(("method", "path", "headers", "status"), _DASHBOARD)
async def test_outside_a_release_no_response_carries_it(
    live_build, build_client, method, path, headers, status
):
    live_build(None)

    r = await build_client.request(method, path, headers=headers, follow_redirects=False)

    assert r.status_code == status
    assert BUILD_HEADER not in r.headers


@pytest.mark.parametrize(("method", "path", "headers", "status"), _ELSEWHERE)
async def test_nothing_outside_the_dashboard_carries_it(
    live_build, build_client, method, path, headers, status
):
    r = await build_client.request(method, path, headers=headers, follow_redirects=False)

    assert r.status_code == status
    assert BUILD_HEADER not in r.headers


async def test_the_live_app_carries_it(live_build, client):
    """``src.api.main.app`` installs it: ``register_dashboard`` is the one place."""
    r = await client.get("/dashboard/no-such-page", follow_redirects=False)

    assert r.headers.get(BUILD_HEADER) == _BUILD
    health = await client.get("/health")
    assert BUILD_HEADER not in health.headers
    api = await client.get("/api/v1/info-items", headers={"X-API-Key": "matches-no-row"})
    assert api.status_code == 401
    assert BUILD_HEADER not in api.headers
