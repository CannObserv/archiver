"""Retrievals and one revision's read, through the SDK (archiver#714 slice C, SDK 5.31.0)."""

import json

import httpx
import pytest
import respx

from archiver_client import (
    KeptFileOut,
    NotFound,
    PageRetrievalOut,
    RetrievalOut,
    SourceRevisionOut,
    ValidationError,
)

from .conftest import BASE_URL

_TS = "2026-12-23T00:00:00Z"
ITEM = "01HZZ00000000000000000000A"
RETRIEVAL = "01HZZ00000000000000000000R"
REVISION = "01HZZ00000000000000000000V"
URL = f"{BASE_URL}/api/v1/info-items/{ITEM}/retrievals"
FILE = {
    "content_fingerprint": "e" * 64,
    "uri": f"gs://co-gcs-replicator/blobs/{'e' * 64}.bin",
    "size_bytes": 2048,
    "media_type": "application/pdf",
    "media_type_mismatch": None,
}


def _retrieval(state: str = "queued", **values) -> dict:
    return {
        "retrieval_id": RETRIEVAL,
        "info_item_id": ITEM,
        "info_source_id": "01HZZ00000000000000000000S",
        "state": state,
        "reason": None,
        "detail": None,
        "http_status": None,
        "command_id": None,
        "created_at": _TS,
        "issued_at": None,
        "next_attempt_at": None,
        "retrieved_at": None,
        "closed_at": None,
        "source_revision_id": None,
        "file": None,
        **values,
    }


@pytest.mark.parametrize("status", [202, 200])
async def test_request_returns_the_retrieval_new_or_not(client, status):
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(status, json=_retrieval()))

        out = await client.request_retrieval(ITEM)

    assert json.loads(route.calls.last.request.content) == {"refresh": False}
    assert isinstance(out, RetrievalOut)
    assert (out.retrieval_id, str(out.state)) == (RETRIEVAL, "queued")


async def test_request_sends_refresh(client):
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(202, json=_retrieval()))

        await client.request_retrieval(ITEM, refresh=True)

    assert json.loads(route.calls.last.request.content) == {"refresh": True}


async def test_a_refusal_raises_with_its_code(client):
    envelope = {
        "detail": {
            "kind": "domain",
            "message": "archived",
            "errors": [{"path": "", "message": "archived", "code": "item_archived"}],
            "data": None,
        }
    }
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(422, json=envelope))

        with pytest.raises(ValidationError) as caught:
            await client.request_retrieval(ITEM)

    assert caught.value.errors[0]["code"] == "item_archived"


async def test_get_reads_the_kept_file(client):
    body = _retrieval("kept", source_revision_id=REVISION, file=FILE)
    with respx.mock:
        respx.get(f"{URL}/{RETRIEVAL}").mock(return_value=httpx.Response(200, json=body))

        out = await client.get_retrieval(ITEM, RETRIEVAL)

    assert (str(out.state), out.source_revision_id) == ("kept", REVISION)
    assert isinstance(out.file, KeptFileOut)
    assert out.file.content_fingerprint == "e" * 64


async def test_get_of_a_missing_one_raises_not_found(client):
    envelope = {"detail": {"kind": "lookup", "message": "not found", "errors": [], "data": None}}
    with respx.mock:
        respx.get(f"{URL}/{RETRIEVAL}").mock(return_value=httpx.Response(404, json=envelope))

        with pytest.raises(NotFound):
            await client.get_retrieval(ITEM, RETRIEVAL)


async def test_list_returns_a_page(client):
    body = {
        "items": [_retrieval(), _retrieval("failed", reason="http_error", http_status=404)],
        "has_more": True,
        "limit": 2,
        "offset": 4,
    }
    with respx.mock:
        route = respx.get(URL).mock(return_value=httpx.Response(200, json=body))

        page = await client.list_retrievals(ITEM, limit=2, offset=4)

    assert dict(route.calls.last.request.url.params) == {"limit": "2", "offset": "4"}
    assert isinstance(page, PageRetrievalOut)
    assert [str(r.state) for r in page.items] == ["queued", "failed"]
    assert page.items[1].http_status == 404
    assert page.has_more is True


async def test_list_leaves_paging_to_the_server_by_default(client):
    body = {"items": [], "has_more": False, "limit": 100, "offset": 0}
    with respx.mock:
        route = respx.get(URL).mock(return_value=httpx.Response(200, json=body))

        await client.list_retrievals(ITEM)

    assert not route.calls.last.request.url.params


async def test_get_source_revision_reads_one_with_its_file(client):
    body = {
        "source_revision_id": REVISION,
        "info_source_id": "01HZZ00000000000000000000S",
        "content_fingerprint": "sha256:" + "a" * 64,
        "captured_at": _TS,
        "content_size_bytes": 11,
        "content_media_type": "text/plain",
        "content_cache_uri": None,
        "content_cache_expires_at": None,
        "file": FILE,
    }
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/source-revisions/{REVISION}").mock(
            return_value=httpx.Response(200, json=body)
        )

        out = await client.get_source_revision(REVISION)

    assert isinstance(out, SourceRevisionOut)
    assert out.source_revision_id == REVISION
    assert out.file.size_bytes == 2048
