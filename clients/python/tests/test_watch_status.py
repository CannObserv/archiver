"""Watch status, its filters and a source's versions, through the SDK (archiver#745, 5.33.0)."""

import httpx
import pytest
import respx

from archiver_client import (
    InfoItemWatchOut,
    NotFound,
    PageSourceVersionOut,
    SourceVersionOut,
    ValidationError,
)
from archiver_client.generated.types import UNSET

from .conftest import BASE_URL

_TS = "2026-12-30T00:00:00Z"
ITEM = "01HZZ00000000000000000000A"
SOURCE = "01HZZ00000000000000000000S"
ITEMS_URL = f"{BASE_URL}/api/v1/info-items"
VERSIONS_URL = f"{BASE_URL}/api/v1/info-sources/{SOURCE}/revisions"
WATCH = {
    "status": "unhealthy",
    "applied_active": True,
    "interval": "1d",
    "interval_source": "item",
    "applied_interval": "6h",
    "last_attempt_at": _TS,
    "last_observed_at": None,
    "last_full_fetch_at": None,
    "last_changed_at": None,
    "health": "error",
    "health_reason": "http_status",
    "health_status_code": 503,
    "reported_at": _TS,
}


def _item(**values) -> dict:
    return {
        "info_item_id": ITEM,
        "name": "roster",
        "description": None,
        "owner": None,
        "rep_fields": {},
        "watch_spec": {"schema_version": 1},
        "created_at": _TS,
        "updated_at": _TS,
        **values,
    }


def _page(*items) -> dict:
    return {"items": list(items), "has_more": False, "limit": 100, "offset": 0}


async def test_an_item_carries_its_watch(client):
    with respx.mock:
        respx.get(f"{ITEMS_URL}/{ITEM}").mock(
            return_value=httpx.Response(200, json=_item(watch=WATCH))
        )
        item = await client.get_info_item(ITEM)

    assert isinstance(item.watch, InfoItemWatchOut)
    assert (item.watch.status, item.watch.health_status_code) == ("unhealthy", 503)


async def test_a_status_this_sdk_does_not_know_still_parses(client):
    with respx.mock:
        respx.get(f"{ITEMS_URL}/{ITEM}").mock(
            return_value=httpx.Response(200, json=_item(watch={**WATCH, "status": "new_key"}))
        )
        assert (await client.get_info_item(ITEM)).watch.status == "new_key"


async def test_an_item_from_an_older_server_has_no_watch(client):
    binding = {"info_source_id": SOURCE, "is_active": True, "created_at": _TS}
    with respx.mock:
        respx.get(f"{ITEMS_URL}/{ITEM}").mock(
            return_value=httpx.Response(200, json=_item(info_item_sources=[binding]))
        )
        item = await client.get_info_item(ITEM)

    assert item.watch is UNSET
    assert item.info_item_sources[0].url is UNSET


async def test_list_info_items_sends_the_filters(client):
    with respx.mock:
        route = respx.get(ITEMS_URL).mock(return_value=httpx.Response(200, json=_page()))
        await client.list_info_items(
            url="https://a.example/x",
            domain_name="a.example",
            watch_active=False,
            status="unhealthy",
        )
        await client.list_info_items()

    assert dict(route.calls[0].request.url.params) == {
        "url": "https://a.example/x",
        "domain_name": "a.example",
        "watch_active": "false",
        "status": "unhealthy",
    }
    assert dict(route.calls[1].request.url.params) == {}


async def test_an_unknown_status_filter_is_the_servers_to_refuse(client):
    body = {"detail": {"kind": "body", "message": "bad", "errors": []}}
    with respx.mock:
        respx.get(ITEMS_URL).mock(return_value=httpx.Response(422, json=body))
        with pytest.raises(ValidationError):
            await client.list_info_items(status="paused")


async def test_list_source_revisions(client):
    version = {
        "source_revision_id": "01HZZ00000000000000000000V",
        "info_source_id": SOURCE,
        "captured_at": _TS,
        "current": True,
        "content_fingerprint": "sha256:" + "a" * 64,
        "content_size_bytes": 1,
        "content_media_type": "text/plain",
        "source_media_type": "application/pdf",
        "file": None,
        "public_urls": ["https://pub.example/a"],
    }
    with respx.mock:
        route = respx.get(VERSIONS_URL).mock(return_value=httpx.Response(200, json=_page(version)))
        page = await client.list_source_revisions(SOURCE, limit=5, offset=10)

    assert dict(route.calls.last.request.url.params) == {"limit": "5", "offset": "10"}
    assert isinstance(page, PageSourceVersionOut)
    (row,) = page.items
    assert isinstance(row, SourceVersionOut)
    assert (row.current, row.public_urls) == (True, ["https://pub.example/a"])


async def test_list_source_revisions_of_no_source(client):
    body = {"detail": {"kind": "lookup", "message": "InfoSource not found", "errors": []}}
    with respx.mock:
        respx.get(VERSIONS_URL).mock(return_value=httpx.Response(404, json=body))
        with pytest.raises(NotFound):
            await client.list_source_revisions(SOURCE)
