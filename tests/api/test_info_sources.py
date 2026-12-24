"""Tests for top-level /info-sources endpoints.

Covers:
- POST /info-sources (create with url + source_specs)
- PATCH /info-sources/{id}/source-specs (update specs)
- GET /info-sources (list, ?url= filter)
- GET /info-sources/{id} (detail)
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from ulid import ULID

from src.core.models import ApiKey, FetchDiscontinuityRow, InfoSource, SourceRevision

HEADERS = {"X-API-Key": "test-secret-key"}


def _spec(algorithm: str = "full_page", selector: str | None = None) -> dict:
    doc: dict = {
        "schema_version": 1,
        "extraction": {"algorithm": algorithm},
        "fingerprint": {},
    }
    if selector is not None:
        doc["extraction"]["selector"] = selector
    elif algorithm != "full_page":
        doc["extraction"]["selector"] = "#x"
    return doc


# ---------------------------------------------------------------------------
# POST /api/v1/info-sources
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_returns_201_with_canonical_url(client):
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://EXAMPLE.com/p#frag", "source_specs": [_spec()]},
    )
    assert resp.status_code == 201, resp.text
    body = resp.json()
    assert body["url"] == "https://example.com/p"
    assert body["source_specs"] == [_spec()]
    assert len(body["info_source_id"]) == 26


@pytest.mark.asyncio
async def test_post_multiple_specs(client):
    specs = [_spec("full_page"), _spec("css")]
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/multi", "source_specs": specs},
    )
    assert resp.status_code == 201
    assert resp.json()["source_specs"] == specs


@pytest.mark.asyncio
async def test_post_same_url_twice_creates_two_rows(client):
    payload = {"url": "https://example.com/dup", "source_specs": [_spec()]}
    r1 = await client.post("/api/v1/info-sources", headers=HEADERS, json=payload)
    r2 = await client.post("/api/v1/info-sources", headers=HEADERS, json=payload)
    assert r1.status_code == 201
    assert r2.status_code == 201
    assert r1.json()["info_source_id"] != r2.json()["info_source_id"]


@pytest.mark.asyncio
async def test_post_invalid_url_returns_422(client):
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "not-a-url", "source_specs": [_spec()]},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["kind"] == "domain"


@pytest.mark.asyncio
async def test_post_empty_specs_creates_a_not_extracted_source(client):
    """``[]`` is the stated "not extracted" state (archiver#696)."""
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/a.mp3", "source_specs": []},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["source_specs"] == []


@pytest.mark.asyncio
async def test_post_without_source_specs_returns_422(client):
    """Not extracting is stated with ``[]``, never implied by an omitted field."""
    resp = await client.post(
        "/api/v1/info-sources", headers=HEADERS, json={"url": "https://example.com/p"}
    )
    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_post_invalid_spec_element_returns_422(client):
    bad_spec = {"schema_version": 1, "extraction": {"algorithm": "css"}, "fingerprint": {}}
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/p", "source_specs": [bad_spec]},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["kind"] == "schema"


@pytest.mark.asyncio
async def test_post_mixed_families_returns_422(client):
    """A domain refusal now; until #356 the schema refused ``jsonpath`` itself (CR 8)."""
    specs = [_spec("css"), _spec("jsonpath", "$.items[*]")]
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/p", "source_specs": specs},
    )
    assert resp.status_code == 422
    assert resp.json()["detail"]["kind"] == "domain"


@pytest.mark.asyncio
async def test_post_raw_bytes_is_a_fallback_for_full_page_only(client):
    """``[full_page, raw_bytes]`` is a document's list; after a selector it is refused (#714 D1)."""
    raw = {"schema_version": 1, "extraction": {"algorithm": "raw_bytes"}, "fingerprint": {}}
    url = "https://example.com/agenda.pdf"

    ok = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": url, "source_specs": [_spec("full_page"), raw]},
    )
    refused = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": url, "source_specs": [_spec("css"), raw]},
    )

    assert ok.status_code == 201, ok.text
    assert refused.status_code == 422
    detail = refused.json()["detail"]
    assert detail["kind"] == "schema"
    assert detail["errors"][0]["path"] == "/source_specs/1/extraction/algorithm"


@pytest.mark.asyncio
async def test_post_jsonpath_beside_full_page_returns_201(client):
    """``jsonpath`` is back (#356), and ``full_page`` pairs with it (D1)."""
    specs = [_spec("jsonpath", "$.items[*].title"), _spec("full_page")]
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/feed.json", "source_specs": specs},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["source_specs"] == specs


@pytest.mark.asyncio
async def test_post_requires_api_key(client):
    resp = await client.post(
        "/api/v1/info-sources",
        json={"url": "https://example.com/p", "source_specs": [_spec()]},
    )
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# PATCH /api/v1/info-sources/{id}/source-specs
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_patch_source_specs_updates_specs(client):
    create_resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/patch-test", "source_specs": [_spec()]},
    )
    src_id = create_resp.json()["info_source_id"]

    new_specs = [_spec("full_page"), _spec("css")]
    patch_resp = await client.patch(
        f"/api/v1/info-sources/{src_id}/source-specs",
        headers=HEADERS,
        json={"source_specs": new_specs},
    )
    assert patch_resp.status_code == 200
    assert patch_resp.json()["source_specs"] == new_specs
    assert patch_resp.json()["url"] == "https://example.com/patch-test"


@pytest.mark.asyncio
async def test_patch_source_specs_not_found_returns_404(client):
    resp = await client.patch(
        "/api/v1/info-sources/01JZZZZZZZZZZZZZZZZZZZZZZZ/source-specs",
        headers=HEADERS,
        json={"source_specs": [_spec()]},
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# GET /api/v1/info-sources
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_list_returns_200(client):
    resp = await client.get("/api/v1/info-sources", headers=HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert "items" in body
    assert "has_more" in body


@pytest.mark.asyncio
async def test_get_list_url_filter(client):
    url_a = "https://example.com/list-filter-a"
    url_b = "https://example.com/list-filter-b"
    await client.post(
        "/api/v1/info-sources", headers=HEADERS, json={"url": url_a, "source_specs": [_spec()]}
    )
    await client.post(
        "/api/v1/info-sources", headers=HEADERS, json={"url": url_b, "source_specs": [_spec()]}
    )

    resp = await client.get(f"/api/v1/info-sources?url={url_a}", headers=HEADERS)
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert all(i["url"] == url_a for i in items)


@pytest.mark.asyncio
async def test_get_list_requires_api_key(client):
    resp = await client.get("/api/v1/info-sources")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_get_list_pagination(client):
    url_base = "https://example.com/paginate-src-"
    for i in range(3):
        await client.post(
            "/api/v1/info-sources",
            headers=HEADERS,
            json={"url": f"{url_base}{i}", "source_specs": [_spec()]},
        )

    resp = await client.get("/api/v1/info-sources?limit=2&offset=0", headers=HEADERS)
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["items"]) <= 2
    assert "has_more" in body


# ---------------------------------------------------------------------------
# GET /api/v1/info-sources/{id}
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_by_id_returns_source(client):
    create = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/get-by-id", "source_specs": [_spec()]},
    )
    src_id = create.json()["info_source_id"]

    resp = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert resp.status_code == 200
    assert resp.json()["info_source_id"] == src_id
    assert resp.json()["url"] == "https://example.com/get-by-id"


@pytest.mark.asyncio
async def test_get_by_id_not_found(client):
    resp = await client.get("/api/v1/info-sources/01JZZZZZZZZZZZZZZZZZZZZZZZ", headers=HEADERS)
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_get_by_id_requires_api_key(client):
    resp = await client.get("/api/v1/info-sources/01JZZZZZZZZZZZZZZZZZZZZZZZ")
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_post_accepts_ignore_selectors(client):
    """SourceSpec v1's ``extraction.ignore_selectors`` reaches the route and is stored (#378)."""
    spec = _spec("css", "div.content")
    spec["extraction"]["ignore_selectors"] = [".last-updated"]
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/ignore", "source_specs": [spec]},
    )
    assert resp.status_code == 201, resp.text
    assert resp.json()["source_specs"] == [spec]


@pytest.mark.asyncio
async def test_post_empty_ignore_selectors_returns_422_at_the_key(client):
    """``[]`` would fingerprint apart from an absent key, so it is refused (#378)."""
    spec = _spec("css", "div.content")
    spec["extraction"]["ignore_selectors"] = []
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/ignore", "source_specs": [spec]},
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["kind"] == "schema"
    assert [e["path"] for e in detail["errors"]] == ["/source_specs/0/extraction/ignore_selectors"]


@pytest.mark.asyncio
async def test_post_refused_algorithm_returns_422_schema(client):
    """No extractor honours ``regex`` (#317)."""
    resp = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://example.com/p", "source_specs": [_spec("regex")]},
    )
    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["kind"] == "schema"
    assert [e["path"] for e in detail["errors"]] == ["/source_specs/0/extraction/algorithm"]


# ---------------------------------------------------------------------------
# PATCH /api/v1/info-sources/{id}/capture-policy (archiver#380 slice C)
# ---------------------------------------------------------------------------

POLICY = {
    "viewport": {"width": 390, "height": 844},
    "full_page": False,
    "wait": {"kind": "delay", "seconds": 2.5},
    "on_revision": True,
}


async def _created(client, url: str = "https://example.com/capture-policy") -> str:
    resp = await client.post(
        "/api/v1/info-sources", headers=HEADERS, json={"url": url, "source_specs": [_spec()]}
    )
    return resp.json()["info_source_id"]


@pytest.mark.asyncio
async def test_a_new_source_has_no_capture_policy(client):
    src_id = await _created(client)
    resp = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert resp.json()["capture_policy"] is None


@pytest.mark.asyncio
async def test_patch_capture_policy_sets_it_with_every_default_filled(client):
    src_id = await _created(client)
    resp = await client.patch(
        f"/api/v1/info-sources/{src_id}/capture-policy",
        headers=HEADERS,
        json={"capture_policy": POLICY},
    )
    assert resp.status_code == 200
    assert resp.json()["capture_policy"] == {
        **POLICY,
        "wait": {"kind": "delay", "selector": None, "seconds": 2.5},
    }

    got = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert got.json()["capture_policy"]["on_revision"] is True


@pytest.mark.asyncio
async def test_patch_capture_policy_takes_defaults_for_an_empty_policy(client):
    src_id = await _created(client)
    resp = await client.patch(
        f"/api/v1/info-sources/{src_id}/capture-policy",
        headers=HEADERS,
        json={"capture_policy": {}},
    )
    assert resp.json()["capture_policy"] == {
        "viewport": {"width": 1280, "height": 800},
        "full_page": True,
        "wait": None,
        "on_revision": False,
    }


@pytest.mark.asyncio
async def test_patch_capture_policy_null_clears_it(client):
    src_id = await _created(client)
    await client.patch(
        f"/api/v1/info-sources/{src_id}/capture-policy",
        headers=HEADERS,
        json={"capture_policy": POLICY},
    )
    resp = await client.patch(
        f"/api/v1/info-sources/{src_id}/capture-policy",
        headers=HEADERS,
        json={"capture_policy": None},
    )
    assert resp.status_code == 200
    assert resp.json()["capture_policy"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "body",
    [
        {},
        {"capture_policy": {"viewport": {"width": 5000, "height": 800}}},
        {"capture_policy": {"wait": {"kind": "delay", "seconds": 31}}},
        {"capture_policy": {"wait": {"kind": "selector"}}},
        {"capture_policy": {"schedule": "hourly"}},
    ],
    ids=["missing", "too-wide", "long-delay", "no-selector", "unknown-key"],
)
async def test_patch_capture_policy_refuses_an_invalid_policy(client, body):
    src_id = await _created(client)
    resp = await client.patch(
        f"/api/v1/info-sources/{src_id}/capture-policy", headers=HEADERS, json=body
    )
    assert resp.status_code == 422
    got = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert got.json()["capture_policy"] is None


@pytest.mark.asyncio
async def test_patch_capture_policy_not_found_returns_404(client):
    resp = await client.patch(
        "/api/v1/info-sources/01JZZZZZZZZZZZZZZZZZZZZZZZ/capture-policy",
        headers=HEADERS,
        json={"capture_policy": None},
    )
    assert resp.status_code == 404


@pytest.mark.asyncio
async def test_patch_capture_policy_requires_api_key(client):
    src_id = await _created(client)
    resp = await client.patch(
        f"/api/v1/info-sources/{src_id}/capture-policy", json={"capture_policy": None}
    )
    assert resp.status_code == 403


@pytest.mark.asyncio
async def test_a_stored_policy_that_no_longer_validates_is_still_served(client, session):
    """Output is the document as stored: a later-tightened schema must not 500 every read."""
    stale = {"viewport": {"width": 9000, "height": 800}, "on_revision": True}
    src = InfoSource(url="https://example.com/stale-policy", source_specs=[_spec()])
    src.capture_policy = stale
    session.add(src)
    await session.commit()

    one = await client.get(f"/api/v1/info-sources/{src.info_source_id}", headers=HEADERS)
    listed = await client.get(
        "/api/v1/info-sources", headers=HEADERS, params={"url": "https://example.com/stale-policy"}
    )

    assert one.status_code == 200
    assert one.json()["capture_policy"] == stale
    assert listed.status_code == 200
    assert listed.json()["items"][0]["capture_policy"] == stale


# ---------------------------------------------------------------------------
# PATCH /api/v1/info-sources/{id}/render (archiver#379)
# ---------------------------------------------------------------------------


async def _render(client, src_id: str, render, **body):
    return await client.patch(
        f"/api/v1/info-sources/{src_id}/render",
        headers=HEADERS,
        json={"render": render, **body},
    )


@pytest.mark.asyncio
async def test_a_new_source_renders_over_http(client):
    src_id = await _created(client, "https://example.com/render-new")
    resp = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert resp.json()["render"] == "http"


@pytest.mark.asyncio
async def test_patch_render_to_the_current_mode_is_a_200_no_op(client):
    src_id = await _created(client, "https://example.com/render-same")

    resp = await _render(client, src_id, "http")

    assert resp.status_code == 200, resp.text
    assert resp.json()["render"] == "http"


@pytest.mark.asyncio
async def test_patch_render_change_without_acknowledgement_is_a_409(client, session):
    src_id = await _created(client, "https://example.com/render-409")
    session.add(
        SourceRevision(
            info_source_id=ULID.from_str(src_id),
            content_fingerprint="sha256:" + "c" * 64,
            captured_at=datetime.now(UTC),
            source_media_type="application/pdf",
        )
    )
    await session.commit()

    resp = await _render(client, src_id, "browser")

    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    assert detail["kind"] == "conflict"
    (error,) = detail["errors"]
    assert (error["path"], error["code"]) == ("/render", "render_discontinuity")
    assert detail["data"] == {
        "info_source_id": src_id,
        "render_before": "http",
        "render_after": "browser",
        "info_item_ids": [],
        "latest_source_media_type": "application/pdf",
        "not_fetchable_media_type": "application/pdf",
        "wait_before": None,
        "wait_after": None,
    }
    got = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert got.json()["render"] == "http"


@pytest.mark.asyncio
async def test_patch_render_change_with_acknowledgement_stores_it(client):
    src_id = await _created(client, "https://example.com/render-ack")

    resp = await _render(client, src_id, "browser", acknowledge_discontinuity=True)

    assert resp.status_code == 200, resp.text
    assert resp.json()["render"] == "browser"
    got = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert got.json()["render"] == "browser"


@pytest.mark.asyncio
async def test_patch_render_records_the_change_against_the_calling_key(client, session):
    """archiver#567 D5: an API save records ``api``, the key and its owner."""
    src_id = await _created(client, "https://example.com/render-actor")

    resp = await _render(client, src_id, "browser", acknowledge_discontinuity=True)

    assert resp.status_code == 200, resp.text
    key = (
        await session.execute(select(ApiKey).where(ApiKey.label == "Test key (seeded by conftest)"))
    ).scalar_one()
    (row,) = (
        await session.execute(
            select(FetchDiscontinuityRow).where(
                FetchDiscontinuityRow.info_source_id == ULID.from_str(src_id)
            )
        )
    ).scalars()
    assert (row.surface, row.changed_by_key, row.changed_by) == ("api", key.id, key.user_id)
    assert (row.before_value, row.after_value) == ("http", "browser")


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["HTTP", "", None, "chrome"])
async def test_patch_render_outside_the_vocabulary_is_a_422(client, bad):
    src_id = await _created(client, "https://example.com/render-422")

    resp = await _render(client, src_id, bad, acknowledge_discontinuity=True)

    assert resp.status_code == 422
    detail = resp.json()["detail"]
    assert detail["kind"] == "body"
    assert [e["path"] for e in detail["errors"]] == ["/render"]


@pytest.mark.asyncio
async def test_patch_render_refuses_an_unknown_key(client):
    src_id = await _created(client, "https://example.com/render-extra")

    resp = await _render(client, src_id, "browser", acknowledge=True)

    assert resp.status_code == 422


@pytest.mark.asyncio
async def test_patch_render_not_found_is_a_404(client):
    resp = await _render(client, str(ULID()), "browser", acknowledge_discontinuity=True)
    assert resp.status_code == 404
    assert resp.json()["detail"]["kind"] == "lookup"


@pytest.mark.asyncio
async def test_patch_render_requires_api_key(client):
    src_id = await _created(client, "https://example.com/render-key")
    resp = await client.patch(f"/api/v1/info-sources/{src_id}/render", json={"render": "http"})
    assert resp.status_code == 403


# ---------------------------------------------------------------------------
# GET /api/v1/info-sources/{id}/fetch-discontinuities (archiver#567 D7)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_source_never_changed_lists_no_discontinuities(client):
    src_id = await _created(client, "https://example.com/fd-none")

    resp = await client.get(f"/api/v1/info-sources/{src_id}/fetch-discontinuities", headers=HEADERS)

    assert resp.status_code == 200, resp.text
    assert resp.json() == {"items": [], "has_more": False, "limit": 100, "offset": 0}


@pytest.mark.asyncio
async def test_discontinuities_list_newest_first_with_ids_only(client, session):
    src_id = await _created(client, "https://example.com/fd-list")
    await _render(client, src_id, "browser", acknowledge_discontinuity=True)
    later = datetime(2030, 1, 1, tzinfo=UTC)
    session.add(
        FetchDiscontinuityRow(
            info_source_id=ULID.from_str(src_id),
            field="render",
            before_value="browser",
            after_value="http",
            surface="backfill",
            changed_at=later,
        )
    )
    await session.commit()
    key = (
        await session.execute(select(ApiKey).where(ApiKey.label == "Test key (seeded by conftest)"))
    ).scalar_one()

    resp = await client.get(f"/api/v1/info-sources/{src_id}/fetch-discontinuities", headers=HEADERS)

    assert resp.status_code == 200, resp.text
    newest, first = resp.json()["items"]
    assert (newest["before_value"], newest["after_value"], newest["surface"]) == (
        "browser",
        "http",
        "backfill",
    )
    assert newest["changed_at"].startswith("2030-01-01T00:00:00")
    assert newest["changed_by"] is None and newest["changed_by_key"] is None
    assert first["info_source_id"] == src_id
    assert (first["field"], first["before_value"], first["after_value"]) == (
        "render",
        "http",
        "browser",
    )
    assert (first["surface"], first["changed_by_key"], first["changed_by"]) == (
        "api",
        str(key.id),
        str(key.user_id),
    )
    assert first["domain_name"] is None
    assert set(first) == {
        "fetch_discontinuity_id",
        "info_source_id",
        "field",
        "before_value",
        "after_value",
        "domain_name",
        "changed_at",
        "surface",
        "changed_by",
        "changed_by_key",
    }  # ids, never an email (archiver#348)


@pytest.mark.asyncio
async def test_discontinuities_paginate(client, session):
    src_id = await _created(client, "https://example.com/fd-page")
    for i in range(3):
        session.add(
            FetchDiscontinuityRow(
                info_source_id=ULID.from_str(src_id),
                field="user_agent",
                before_value=None if i % 2 == 0 else "Bot/1",
                after_value="Bot/1" if i % 2 == 0 else None,
                surface="backfill",
                changed_at=datetime(2030, 1, 1 + i, tzinfo=UTC),
            )
        )
    await session.commit()

    resp = await client.get(
        f"/api/v1/info-sources/{src_id}/fetch-discontinuities?limit=2&offset=0", headers=HEADERS
    )

    body = resp.json()
    assert (len(body["items"]), body["has_more"], body["limit"]) == (2, True, 2)
    assert body["items"][0]["changed_at"].startswith("2030-01-03")


@pytest.mark.asyncio
async def test_discontinuities_of_an_unknown_source_are_a_404(client):
    resp = await client.get(f"/api/v1/info-sources/{ULID()}/fetch-discontinuities", headers=HEADERS)

    assert resp.status_code == 404
    assert resp.json()["detail"]["kind"] == "lookup"


@pytest.mark.asyncio
async def test_discontinuities_over_the_max_limit_are_a_422(client):
    src_id = await _created(client, "https://example.com/fd-422")

    resp = await client.get(
        f"/api/v1/info-sources/{src_id}/fetch-discontinuities?limit=501", headers=HEADERS
    )

    assert resp.status_code == 422


# ---------------------------------------------------------------------------
# PATCH /api/v1/info-sources/{id}/render: the browser wait (archiver#615)
# ---------------------------------------------------------------------------

_PREFILED = {
    "kind": "selector",
    "selector": "#prefiledBillsTable tbody tr, #prefiledBillsTable #no-data",
}


async def _browser_source(client, url: str) -> str:
    src_id = await _created(client, url)
    resp = await _render(client, src_id, "browser", acknowledge_discontinuity=True)
    assert resp.status_code == 200, resp.text
    return src_id


@pytest.mark.asyncio
async def test_a_source_reads_no_wait_until_one_is_set(client):
    src_id = await _created(client, "https://example.com/wait-none")
    resp = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert resp.json()["wait"] is None


@pytest.mark.asyncio
async def test_patch_render_wait_change_without_acknowledgement_is_a_409(client):
    src_id = await _browser_source(client, "https://example.com/wait-409")

    resp = await _render(client, src_id, "browser", wait=_PREFILED)

    assert resp.status_code == 409, resp.text
    detail = resp.json()["detail"]
    (error,) = detail["errors"]
    assert (error["path"], error["code"]) == ("/wait", "render_discontinuity")
    assert (detail["data"]["wait_before"], detail["data"]["wait_after"]) == (None, _PREFILED)
    got = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert got.json()["wait"] is None


@pytest.mark.asyncio
async def test_a_flip_with_a_wait_names_both_fields_in_the_409(client):
    src_id = await _created(client, "https://example.com/wait-flip-409")

    resp = await _render(client, src_id, "browser", wait={"kind": "networkidle"})

    assert resp.status_code == 409, resp.text
    paths = [e["path"] for e in resp.json()["detail"]["errors"]]
    assert paths == ["/render", "/wait"]


@pytest.mark.asyncio
async def test_patch_render_wait_with_acknowledgement_stores_it_canonical(client, session):
    src_id = await _browser_source(client, "https://example.com/wait-ack")

    resp = await _render(
        client,
        src_id,
        "browser",
        wait={**_PREFILED, "seconds": None},
        acknowledge_discontinuity=True,
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["wait"] == _PREFILED
    got = await client.get(f"/api/v1/info-sources/{src_id}", headers=HEADERS)
    assert got.json()["wait"] == _PREFILED
    rows = await client.get(f"/api/v1/info-sources/{src_id}/fetch-discontinuities", headers=HEADERS)
    fields = [item["field"] for item in rows.json()["items"]]
    assert fields[0] == "wait"


@pytest.mark.asyncio
async def test_omitting_the_wait_keeps_it_and_null_clears_it(client):
    src_id = await _browser_source(client, "https://example.com/wait-keep")
    await _render(client, src_id, "browser", wait=_PREFILED, acknowledge_discontinuity=True)

    kept = await _render(client, src_id, "browser")
    cleared = await _render(client, src_id, "browser", wait=None, acknowledge_discontinuity=True)

    assert kept.status_code == 200 and kept.json()["wait"] == _PREFILED
    assert cleared.status_code == 200 and cleared.json()["wait"] is None


@pytest.mark.asyncio
async def test_a_flip_to_http_clears_the_wait(client):
    src_id = await _browser_source(client, "https://example.com/wait-flip-http")
    await _render(client, src_id, "browser", wait=_PREFILED, acknowledge_discontinuity=True)

    resp = await _render(client, src_id, "http", acknowledge_discontinuity=True)

    assert resp.status_code == 200, resp.text
    assert (resp.json()["render"], resp.json()["wait"]) == ("http", None)


@pytest.mark.asyncio
async def test_a_wait_beside_http_is_a_422(client):
    src_id = await _created(client, "https://example.com/wait-http-422")

    resp = await _render(
        client, src_id, "http", wait={"kind": "networkidle"}, acknowledge_discontinuity=True
    )

    assert resp.status_code == 422, resp.text
    (error,) = resp.json()["detail"]["errors"]
    assert (error["path"], error["code"]) == ("/wait", "wait_needs_browser")


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "bad",
    [
        {"kind": "delay", "seconds": 31},
        {"kind": "selector", "selector": " "},
        {"kind": "networkidle", "seconds": 1},
        {"kind": "load"},
        {},
    ],
)
async def test_a_wait_the_grammar_refuses_is_a_422_on_the_body(client, bad):
    src_id = await _browser_source(client, f"https://example.com/wait-bad-{len(str(bad))}")

    resp = await _render(client, src_id, "browser", wait=bad, acknowledge_discontinuity=True)

    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert detail["kind"] == "body"
    assert all(e["path"].startswith("/wait") for e in detail["errors"])
