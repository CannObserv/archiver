"""Static asset URLs carry the build, and their responses say how to cache (#584).

Before this, ``base.html``'s nine assets had unversioned URLs and no
``Cache-Control``, so a browser reused a pre-deploy ``dashboard.css`` by heuristic
freshness: new markup on old CSS (#583's Edit below the title).

The rule under test:

- every asset reference renders through ``static_url(path)``, which appends
  ``?v=<build_id>`` inside a release and nothing outside one;
- a request whose ``v`` is the **live** build gets the long, immutable header;
  any other request (no ``v``, an old build's ``v``, no build at all) gets
  ``no-cache``, so mismatched bytes are never stored as immutable.

Each test that needs a build sets one: the suite runs from a checkout, where
``build_id()`` is ``None`` and the HTML carries no version.
"""

import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

from src.dashboard import static_assets
from src.dashboard.static_assets import IMMUTABLE, REVALIDATE, static_url

_HEADERS = {"X-ExeDev-UserID": "ext-static", "X-ExeDev-Email": "static@example.com"}
_BUILD = "abc123def456"
_OTHER = "0123456789ab"
#: base.html's assets. Adding one? Raise this and _REFERENCES (_error.html adds 1).
_BASE_ASSETS = 10
_REFERENCES = _BASE_ASSETS + 1
_TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "dashboard" / "templates"


@pytest.fixture
def live_build(monkeypatch):
    """Pose as a release whose ``REVISION`` is ``build``; returns the setter."""

    def _set(build: str | None) -> None:
        monkeypatch.setattr(static_assets, "build_id", lambda: build)

    _set(_BUILD)
    return _set


class _AssetRefs(HTMLParser):
    """Every stylesheet ``href`` and script ``src`` in a document."""

    def __init__(self):
        super().__init__()
        self.urls: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "link" and a.get("rel") == "stylesheet":
            self.urls.append(a["href"])
        elif tag == "script" and a.get("src"):
            self.urls.append(a["src"])


def _asset_urls(html: str) -> list[str]:
    parser = _AssetRefs()
    parser.feed(html)
    return parser.urls


class _BuildMeta(HTMLParser):
    """Every ``<meta name="archiver-build">`` content in a document (#586)."""

    def __init__(self):
        super().__init__()
        self.builds: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta" and a.get("name") == "archiver-build":
            self.builds.append(a.get("content") or "")


def _build_metas(html: str) -> list[str]:
    parser = _BuildMeta()
    parser.feed(html)
    return parser.builds


# ---------------------------------------------------------------------------
# static_url
# ---------------------------------------------------------------------------


def test_static_url_carries_the_live_build(live_build):
    assert static_url("main.js") == f"/dashboard/static/main.js?v={_BUILD}"


def test_static_url_is_unversioned_outside_a_release(live_build):
    live_build(None)
    assert static_url("vendor/htmx.min.js") == "/dashboard/static/vendor/htmx.min.js"


# ---------------------------------------------------------------------------
# The pages: base.html and the standalone error page
# ---------------------------------------------------------------------------


async def test_every_base_asset_carries_the_build(client, live_build):
    r = await client.get("/dashboard/", headers=_HEADERS)

    assert r.status_code == 200
    urls = _asset_urls(r.text)
    assert len(urls) == _BASE_ASSETS, urls
    assert all(u.startswith("/dashboard/static/") for u in urls), urls
    assert all(u.endswith(f"?v={_BUILD}") for u in urls), urls


async def test_base_assets_are_unversioned_outside_a_release(client, live_build):
    live_build(None)
    r = await client.get("/dashboard/", headers=_HEADERS)

    urls = _asset_urls(r.text)
    assert len(urls) == _BASE_ASSETS, urls
    assert not any("?" in u for u in urls), urls


async def test_a_new_build_moves_every_asset_url(client, live_build):
    """The deploy case: same page, next build, and nothing is left on the old URL."""
    before = _asset_urls((await client.get("/dashboard/", headers=_HEADERS)).text)
    live_build(_OTHER)
    after = _asset_urls((await client.get("/dashboard/", headers=_HEADERS)).text)

    assert len(before) == len(after) == _BASE_ASSETS
    assert not set(before) & set(after)
    assert [u.replace(_BUILD, _OTHER) for u in before] == after


@pytest.mark.parametrize("path", ["/dashboard/boom", "/dashboard/no-such-page"])
async def test_the_error_page_stylesheet_carries_the_build(boom_client, live_build, path):
    """``_error.html``, rendered by the 500 and 404 handlers, versions its one asset."""
    r = await boom_client.get(path)

    assert r.status_code in (404, 500)
    assert _asset_urls(r.text) == [f"/dashboard/static/dashboard.css?v={_BUILD}"]


# ---------------------------------------------------------------------------
# The build <meta>: what stale-build.js compares across a boosted swap (#586)
# ---------------------------------------------------------------------------


async def test_base_html_names_its_build(client, live_build):
    r = await client.get("/dashboard/", headers=_HEADERS)

    assert _build_metas(r.text) == [_BUILD]


async def test_a_boosted_page_names_its_build(client, live_build):
    """What the listener reads: the response to the boosted GET itself."""
    boosted = {**_HEADERS, "HX-Request": "true", "HX-Boosted": "true"}
    r = await client.get("/dashboard/", headers=boosted)

    assert _build_metas(r.text) == [_BUILD]


async def test_the_build_meta_is_empty_outside_a_release(client, live_build):
    """Empty is never a mismatch, so 8001 and the suite never reload a click."""
    live_build(None)
    r = await client.get("/dashboard/", headers=_HEADERS)

    assert _build_metas(r.text) == [""]


@pytest.mark.parametrize("path", ["/dashboard/boom", "/dashboard/no-such-page"])
async def test_a_boosted_failure_names_its_build(boom_client, live_build, path):
    """A new release's 404 or 500 must reload too, not swap into the old ``<head>``."""
    r = await boom_client.get(path, headers={"HX-Request": "true", "HX-Boosted": "true"})

    assert r.status_code in (404, 500)
    assert _build_metas(r.text) == [_BUILD]


async def test_a_partial_failure_names_no_build(boom_client, live_build):
    """A partial is never boosted; no ``<meta>`` is the listener's "don't act"."""
    r = await boom_client.get("/dashboard/boom", headers={"HX-Request": "true"})

    assert _build_metas(r.text) == []


def test_base_html_loads_stale_build_js():
    """The listener has to be in the *old* tab's ``<head>`` to act at all."""
    assert "{{ static_url('stale-build.js') }}" in (_TEMPLATES / "base.html").read_text()


# ---------------------------------------------------------------------------
# The headers
# ---------------------------------------------------------------------------


async def test_a_live_build_request_is_immutable(client, live_build):
    r = await client.get(f"/dashboard/static/dashboard.css?v={_BUILD}")

    assert r.status_code == 200
    assert r.headers["cache-control"] == IMMUTABLE == "public, max-age=31536000, immutable"


@pytest.mark.parametrize(
    "query",
    ["", f"?v={_OTHER}", "?v=", f"?x={_BUILD}"],
    ids=["unversioned", "old-build", "empty-v", "other-param"],
)
async def test_any_other_request_revalidates(client, live_build, query):
    """An old tab's ``?v=<old>`` gets the new bytes, so it must not keep them."""
    r = await client.get(f"/dashboard/static/dashboard.css{query}")

    assert r.status_code == 200
    assert r.headers["cache-control"] == REVALIDATE == "no-cache"


async def test_no_build_never_answers_immutable(client, live_build):
    live_build(None)
    r = await client.get("/dashboard/static/main.js?v=None")

    assert r.headers["cache-control"] == REVALIDATE


async def test_head_and_304_carry_the_header_too(client, live_build):
    url = f"/dashboard/static/main.js?v={_BUILD}"
    head = await client.head(url)
    assert head.headers["cache-control"] == IMMUTABLE

    etag = (await client.get(url)).headers["etag"]
    revalidated = await client.get(url, headers={"If-None-Match": etag})
    assert revalidated.status_code == 304
    assert revalidated.headers["cache-control"] == IMMUTABLE


async def test_a_missing_asset_is_not_cacheable(client, live_build):
    r = await client.get(f"/dashboard/static/no-such-file.js?v={_BUILD}")

    assert r.status_code == 404
    assert r.headers.get("cache-control") != IMMUTABLE


# ---------------------------------------------------------------------------
# Census: one way to build a static URL
# ---------------------------------------------------------------------------

#: A stylesheet or script reference; its URL must come from ``static_url``.
_ASSET_TAG = re.compile(r"<(?:link\b[^>]*\brel=\"stylesheet\"|script\b[^>]*\bsrc=)[^>]*>")


def _templates() -> list[Path]:
    return sorted(_TEMPLATES.rglob("*.html"))


@pytest.mark.parametrize("template", _templates(), ids=lambda p: str(p.relative_to(_TEMPLATES)))
def test_templates_build_static_urls_only_through_static_url(template):
    text = template.read_text()

    assert "dashboard-static" not in text, "use static_url(path), not url_for"
    assert "/dashboard/static" not in text, "use static_url(path), not a literal path"
    for tag in _ASSET_TAG.findall(text):
        assert "{{ static_url(" in tag, f"asset reference outside static_url: {tag}"


def test_the_census_sees_the_known_references():
    """Guard the guard: a regex that matched nothing would pass every template."""
    tags = [t for p in _templates() for t in _ASSET_TAG.findall(p.read_text())]
    assert len(tags) == _REFERENCES, (
        f"{len(tags)} asset references, {_REFERENCES} expected: update the count if you"
        " added or removed one, else the census regex has stopped matching"
    )
