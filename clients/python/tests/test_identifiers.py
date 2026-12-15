"""Information Item identifiers through the SDK (archiver#661, SDK 5.24.0)."""

import json

import httpx
import pytest
import respx

from archiver_client import (
    Conflict,
    IdentifierTypeOut,
    InfoItemIdentifierOut,
    PageIdentifierTypeOut,
)

from .conftest import BASE_URL

_TS = "2026-12-15T00:00:00Z"
ITEM = "01HZZ00000000000000000000A"
ULID_A = "01M478GDK3377JY5DJW1AC5TV7"


def _identifier(value: str = ULID_A) -> dict:
    return {
        "id": "01HZZ00000000000000000000I",
        "type_id": "01HZZ00000000000000000000T",
        "type_slug": "co_ulid",
        "value": value,
        "created_at": _TS,
    }


def _item(item_id: str = ITEM, identifiers: list | None = None) -> dict:
    body = {
        "info_item_id": item_id,
        "name": "X",
        "description": None,
        "owner": None,
        "rep_fields": {},
        "watch_spec": {"schema_version": 1},
        "watch_active": False,
        "created_at": _TS,
        "updated_at": _TS,
    }
    if identifiers is not None:
        body["identifiers"] = identifiers
    return body


def _type(slug: str = "co_ulid") -> dict:
    return {
        "id": "01HZZ00000000000000000000T",
        "slug": slug,
        "entity_type": "info_item",
        "display_name": "CO ULID",
        "full_name": "Cannabis Observer WordPress post ULID",
        "one_item_per_value": True,
        "one_value_per_item": True,
        "immutable": True,
        "value_pattern": "^[0-9A-HJKMNP-TV-Z]{26}$",
    }


def _page(items: list) -> dict:
    return {"items": items, "has_more": False, "limit": 100, "offset": 0}


async def test_create_sends_identifiers_and_watch_active(client):
    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(201, json=_item(identifiers=[_identifier()]))
        )
        out = await client.create_info_item(
            name="X",
            identifiers=[{"type_slug": "co_ulid", "value": ULID_A}],
            watch_active=False,
        )
    sent = json.loads(route.calls.last.request.content)
    assert sent["identifiers"] == [{"type_slug": "co_ulid", "value": ULID_A}]
    assert sent["watch_active"] is False
    assert out.identifiers[0].value == ULID_A
    assert out.watch_active is False


async def test_create_without_them_sends_neither(client):
    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(201, json=_item())
        )
        await client.create_info_item(name="X")
    sent = json.loads(route.calls.last.request.content)
    assert "identifiers" not in sent
    assert "watch_active" not in sent


async def test_create_refuses_an_identifier_key_it_would_drop(client):
    with pytest.raises(ValueError, match="typ"):
        await client.create_info_item(name="X", identifiers=[{"typ": "co_ulid", "value": "v"}])


async def test_an_older_server_without_identifiers_reads_as_none(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items/{ITEM}").mock(
            return_value=httpx.Response(200, json=_item())
        )
        out = await client.get_info_item(ITEM)
    assert not out.identifiers


async def test_list_forwards_the_lookup(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(200, json=_page([_item(identifiers=[_identifier()])]))
        )
        await client.list_info_items(identifier_type="co_ulid", identifier_value=ULID_A)
    params = route.calls.last.request.url.params
    assert params["identifier_type"] == "co_ulid"
    assert params["identifier_value"] == ULID_A


async def test_find_by_identifier_answers_the_holder(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(200, json=_page([_item(identifiers=[_identifier()])]))
        )
        out = await client.find_info_item_by_identifier("co_ulid", ULID_A)
    assert out is not None and out.info_item_id == ITEM
    assert route.calls.last.request.url.params["limit"] == "2"


async def test_find_by_identifier_answers_none_for_no_holder(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(200, json=_page([]))
        )
        out = await client.find_info_item_by_identifier("co_ulid", ULID_A)
    assert out is None


async def test_find_by_identifier_refuses_several_holders(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(
                200, json=_page([_item(), _item("01HZZ00000000000000000000B")])
            )
        )
        with pytest.raises(ValueError, match="list_info_items"):
            await client.find_info_item_by_identifier("shared", "v")


async def test_add_identifier_posts_one(client):
    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/info-items/{ITEM}/identifiers").mock(
            return_value=httpx.Response(201, json=_identifier())
        )
        out = await client.add_identifier(ITEM, type_slug="co_ulid", value=ULID_A)
    assert json.loads(route.calls.last.request.content) == {
        "type_slug": "co_ulid",
        "value": ULID_A,
    }
    assert isinstance(out, InfoItemIdentifierOut)


async def test_add_identifier_takes_the_already_held_200(client):
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/info-items/{ITEM}/identifiers").mock(
            return_value=httpx.Response(200, json=_identifier())
        )
        out = await client.add_identifier(ITEM, type_slug="co_ulid", value=ULID_A)
    assert out.value == ULID_A


async def test_a_taken_identifier_raises_conflict_with_the_holder(client):
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/info-items/{ITEM}/identifiers").mock(
            return_value=httpx.Response(
                409,
                json={
                    "detail": {
                        "kind": "conflict",
                        "message": "co_ulid value is held by 01HZZ00000000000000000000B",
                        "errors": [
                            {"path": "/value", "message": "held", "code": "identifier_taken"}
                        ],
                        "data": {
                            "type_slug": "co_ulid",
                            "holder_info_item_id": "01HZZ00000000000000000000B",
                        },
                    }
                },
            )
        )
        with pytest.raises(Conflict) as e:
            await client.add_identifier(ITEM, type_slug="co_ulid", value=ULID_A)
    assert e.value.data["holder_info_item_id"] == "01HZZ00000000000000000000B"


async def test_remove_identifier_deletes_by_id(client):
    with respx.mock:
        route = respx.delete(
            f"{BASE_URL}/api/v1/info-items/{ITEM}/identifiers/01HZZ00000000000000000000I"
        ).mock(return_value=httpx.Response(204))
        await client.remove_identifier(ITEM, "01HZZ00000000000000000000I")
    assert route.called


async def test_list_identifier_types(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/identifier-types").mock(
            return_value=httpx.Response(200, json=_page([_type()]))
        )
        out = await client.list_identifier_types()
    assert isinstance(out, PageIdentifierTypeOut)
    assert out.items[0].slug == "co_ulid"
    assert out.items[0].one_item_per_value is True


async def test_create_identifier_type(client):
    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/identifier-types").mock(
            return_value=httpx.Response(201, json=_type("new_type"))
        )
        out = await client.create_identifier_type(
            slug="new_type",
            display_name="New",
            full_name="A new type",
            one_item_per_value=True,
        )
    sent = json.loads(route.calls.last.request.content)
    assert sent["slug"] == "new_type"
    assert sent["one_item_per_value"] is True
    assert isinstance(out, IdentifierTypeOut)
