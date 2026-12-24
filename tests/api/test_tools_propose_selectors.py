"""Tests for POST /api/v1/tools/propose-selectors."""

import json
from pathlib import Path

import httpx
import pytest
from co_core.effects.fetch import FetchResult

from src.api.deps import get_fetch_driver
from src.api.main import app

HEADERS = {"X-API-Key": "test-secret-key"}
SOURCE_SPEC_V1 = Path(__file__).parents[2] / "src/core/source_spec_schema/v1.json"


def _stub_fetcher(
    content: bytes,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    raise_exc: Exception | None = None,
):
    class _Stub:
        async def execute(self, effect):
            if raise_exc is not None:
                raise raise_exc
            return FetchResult(
                content=content,
                status_code=status_code,
                headers={"content-type": "text/html"} | (headers or {}),
                duration_ms=5,
                fetcher_used="http",
            )

    return _Stub()


@pytest.mark.asyncio
async def test_propose_selectors_returns_ranked_candidates(client):
    html = b"""
    <html><body>
        <h1 class="page-title">Active Cannabis Licenses</h1>
        <div class="hash-abc12345xyz">Active Cannabis Licenses</div>
        <p>Other content</p>
    </body></html>
    """
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(html)
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={"url": "https://example.com", "description": "Active Cannabis Licenses"},
    )
    assert response.status_code == 200
    candidates = response.json()
    assert isinstance(candidates, list)
    assert len(candidates) >= 2
    # Each candidate must carry a selector, sample text, and a stability score in [0, 1].
    for c in candidates:
        assert "selector" in c
        assert "sample_text" in c
        assert "stability_score" in c
        assert 0.0 <= c["stability_score"] <= 1.0


@pytest.mark.asyncio
async def test_propose_selectors_penalises_volatile_classes(client):
    """Volatile-class candidates score strictly lower than stable-class peers."""
    html = b"""
    <html><body>
        <h1 class="page-title">Active Cannabis Licenses</h1>
        <div class="hash-abcd1234">Active Cannabis Licenses</div>
    </body></html>
    """
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(html)
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={"url": "https://example.com", "description": "Active Cannabis Licenses"},
    )
    candidates = response.json()
    by_selector = {c["selector"]: c for c in candidates}
    stable = next(v for k, v in by_selector.items() if "page-title" in k or k.startswith("h1."))
    # Volatile class falls back to the bare tag name in _build_selector since
    # every class is filtered out.
    volatile = next(v for k, v in by_selector.items() if k == "div")
    assert stable["stability_score"] > volatile["stability_score"], (
        f"stable={stable['stability_score']} should outrank volatile={volatile['stability_score']}"
    )
    # And the top-ranked candidate is the stable one.
    assert candidates[0]["selector"] == stable["selector"]


@pytest.mark.asyncio
async def test_propose_selectors_empty_match_returns_empty_list(client):
    html = b"<html><body><p>nothing relevant</p></body></html>"
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(html)
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={"url": "https://example.com", "description": "missing target"},
    )
    assert response.status_code == 200
    assert response.json() == []


@pytest.mark.asyncio
async def test_propose_selectors_respects_top_k(client):
    # Five matching <p> elements; top_k=2 should clamp the output.
    html = (
        b"<html><body>"
        + b"".join(f"<p class='match-{i}'>target</p>".encode() for i in range(5))
        + b"</body></html>"
    )
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(html)
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={
            "url": "https://example.com",
            "description": "target",
            "top_k": 2,
        },
    )
    assert response.status_code == 200
    candidates = response.json()
    assert len(candidates) == 2


@pytest.mark.asyncio
async def test_propose_selectors_requires_api_key(client):
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        json={"url": "https://example.com", "description": "anything"},
    )
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_propose_selectors_unreachable_target_returns_422_target_unreachable(client):
    """A transport error was an unhandled 500 (#473); it is preview's 422 now."""
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(
        b"", raise_exc=httpx.ConnectError("nope")
    )
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={"url": "https://example.com", "description": "anything"},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["kind"] == "domain"
    assert detail["errors"][0]["code"] == "target_unreachable"
    assert detail["errors"][0]["path"] == "/url"


@pytest.mark.asyncio
async def test_propose_selectors_non_2xx_returns_422_target_http_error(client):
    """Selectors proposed from a challenge page are noise (#473): refused like preview."""
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(
        b"<p>Just a moment...</p>", status_code=403, headers={"cf-mitigated": "challenge"}
    )
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={"url": "https://example.com", "description": "Just a moment"},
    )
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["kind"] == "domain"
    message = "target answered HTTP 403 Forbidden (Cloudflare bot challenge)"
    assert detail["errors"] == [{"path": "/url", "message": message, "code": "target_http_error"}]
    assert detail["data"] == {"status_code": 403, "challenge": True}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "content_type", "description", "expected"),
    [
        (b"<html><body><h1 class='t'>Agenda</h1></body></html>", "text/html", "Agenda", "css"),
        (b"<root><item>Agenda</item></root>", "application/xml", "Agenda", "xpath"),
        (b'{"title": "Agenda"}', "application/json", "Agenda", "jsonpath"),
        (b"title\nAgenda\n", "text/csv", "Agenda", "full_page"),
    ],
    ids=["html", "xml", "json", "csv"],
)
async def test_each_candidate_names_the_algorithm_to_pair_it_with(
    client, body, content_type, description, expected
):
    """#2: the media type picks the algorithm, and the response says which."""
    app.dependency_overrides[get_fetch_driver] = lambda: _stub_fetcher(
        body, headers={"content-type": content_type}
    )
    response = await client.post(
        "/api/v1/tools/propose-selectors",
        headers=HEADERS,
        json={"url": "https://example.com", "description": description},
    )
    assert response.status_code == 200
    candidates = response.json()
    assert candidates
    assert {c["algorithm"] for c in candidates} == {expected}


@pytest.mark.asyncio
async def test_the_openapi_candidate_declares_every_algorithm_it_can_propose(client):
    schema = (await client.get("/openapi.json")).json()["components"]["schemas"]
    algorithm = schema["SelectorCandidateOut"]["properties"]["algorithm"]
    # Pinned to the SourceSpec schema, so a new algorithm there fails here (CR 5).
    # raw_bytes is never proposed: a candidate matches text, and a digest has none (#714).
    source_spec = json.loads(SOURCE_SPEC_V1.read_text())
    spec_enum = source_spec["properties"]["extraction"]["properties"]["algorithm"]["enum"]
    assert algorithm["enum"] == [a for a in spec_enum if a != "raw_bytes"]
    assert "algorithm" in schema["SelectorCandidateOut"]["required"]
