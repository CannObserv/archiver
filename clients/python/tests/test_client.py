"""respx-mocked tests for ArchiverClient v2 endpoints."""

import json

import httpx
import pytest
import respx

from archiver_client import (
    AuthError,
    Conflict,
    NotFound,
    ServerError,
    ValidationError,
)
from archiver_client.generated.models.domain_out import DomainOut
from archiver_client.generated.models.page_domain_out import PageDomainOut

BASE_URL = "http://archiver.test"

_TS = "2026-05-04T00:00:00Z"


def _info_item_payload(info_item_id: str = "01HZZ00000000000000000000A") -> dict:
    return {
        "info_item_id": info_item_id,
        "name": "X",
        "description": None,
        "owner": None,
        "rep_fields": {},
        "watch_spec": {"schema_version": 1},
        "created_at": _TS,
        "updated_at": _TS,
    }


def _rep_spec_out_payload(
    assignment_id: str = "01HZZ00000000000000000000C",
    rep_spec_id: str = "01HZZ00000000000000000000D",
) -> dict:
    return {
        "id": assignment_id,
        "rep_spec_id": rep_spec_id,
        "activated_at": _TS,
        "deactivated_at": None,
        "public_url": None,
    }


def _source_revision_payload(
    source_revision_id: str = "01HZZ00000000000000000000E",
    info_source_id: str = "01HZZ00000000000000000000F",
) -> dict:
    return {
        "source_revision_id": source_revision_id,
        "info_source_id": info_source_id,
        "content_fingerprint": "sha256:abc",
        "captured_at": _TS,
        "content_cache_uri": None,
        "content_cache_expires_at": None,
        "content_media_type": None,
        "content_size_bytes": None,
    }


def _info_item_source_out_payload(
    info_source_id: str = "01HZZ00000000000000000000F",
    *,
    binding_id: str = "01HZZ00000000000000000000T",
    is_active: bool = True,
    deactivated_at: str | None = None,
) -> dict:
    return {
        "id": binding_id,
        "info_source_id": info_source_id,
        "is_active": is_active,
        "created_at": _TS,
        "deactivated_at": deactivated_at,
    }


def _top_info_source_payload(
    info_source_id: str = "01HZZ00000000000000000000F",
    url: str = "https://example.com/p",
    source_specs: list | None = None,
) -> dict:
    return {
        "info_source_id": info_source_id,
        "url": url,
        "source_specs": source_specs
        if source_specs is not None
        else [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}],
        "domain_name": "example.com",
        "created_at": _TS,
    }


def _domain_payload(
    name: str = "example.com",
    *,
    notes: str | None = None,
    is_active: bool = True,
    archived_at: str | None = None,
    min_interval_seconds: float = 1.0,
    default_watch_spec: dict | None = None,
) -> dict:
    return {
        "id": "01HZZ0000000000000000000AA",
        "name": name,
        "notes": notes,
        "is_active": is_active,
        "archived_at": archived_at,
        "min_interval_seconds": min_interval_seconds,
        "default_watch_spec": default_watch_spec,
        "created_at": _TS,
        "updated_at": _TS,
    }


# --- InfoItem endpoints ---


@pytest.mark.asyncio
async def test_create_info_item(client):
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(201, json=_info_item_payload())
        )
        out = await client.create_info_item(name="X")
    assert out.name == "X"
    assert out.rep_fields is not None


@pytest.mark.asyncio
async def test_get_info_item(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A").mock(
            return_value=httpx.Response(200, json=_info_item_payload())
        )
        out = await client.get_info_item("01HZZ00000000000000000000A")
    assert out.name == "X"
    assert str(out.info_item_id) == "01HZZ00000000000000000000A"


@pytest.mark.asyncio
async def test_list_info_items(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [
                        _info_item_payload("01HZZ00000000000000000000A"),
                        _info_item_payload("01HZZ00000000000000000000B"),
                    ],
                    "has_more": False,
                    "limit": 100,
                    "offset": 0,
                },
            )
        )
        out = await client.list_info_items()
    assert out.has_more is False
    assert out.limit == 100
    assert out.offset == 0
    assert len(out.items) == 2
    assert out.items[0].name == "X"


@pytest.mark.asyncio
async def test_list_info_items_forwards_pagination_params(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [_info_item_payload("01HZZ00000000000000000000A")],
                    "has_more": True,
                    "limit": 1,
                    "offset": 2,
                },
            )
        )
        out = await client.list_info_items(limit=1, offset=2)
    assert route.calls.last.request.url.params.get("limit") == "1"
    assert route.calls.last.request.url.params.get("offset") == "2"
    assert out.has_more is True
    assert out.limit == 1
    assert out.offset == 2


@pytest.mark.asyncio
async def test_get_info_item_404_raises_not_found(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items/missing").mock(
            return_value=httpx.Response(
                404,
                json={
                    "detail": {
                        "kind": "lookup",
                        "message": "InfoItem not found",
                        "errors": [],
                    }
                },
            )
        )
        with pytest.raises(NotFound):
            await client.get_info_item("missing")


@pytest.mark.asyncio
async def test_get_info_item_401_raises_auth_error(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items/x").mock(
            return_value=httpx.Response(
                401,
                json={
                    "detail": {
                        "kind": "auth",
                        "message": "Invalid API key",
                        "errors": [],
                    }
                },
            )
        )
        with pytest.raises(AuthError):
            await client.get_info_item("x")


@pytest.mark.asyncio
async def test_get_info_item_422_raises_validation_error(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-items/bad-id").mock(
            return_value=httpx.Response(
                422,
                json={
                    "detail": {
                        "kind": "domain",
                        "message": "info_item_id is not a valid ULID",
                        "errors": [
                            {
                                "path": "/info_item_id",
                                "message": "not a valid ULID",
                                "code": "invalid_ulid",
                            }
                        ],
                    }
                },
            )
        )
        with pytest.raises(ValidationError):
            await client.get_info_item("bad-id")


@pytest.mark.asyncio
async def test_get_info_item_include_deactivated_forwards_param(client):
    """include_deactivated=True must be forwarded as a query param."""
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A").mock(
            return_value=httpx.Response(200, json=_info_item_payload())
        )
        await client.get_info_item("01HZZ00000000000000000000A", include_deactivated=True)
    assert route.calls.last.request.url.params.get("include_deactivated") == "true"


@pytest.mark.asyncio
async def test_deactivate_info_source_binding(client):
    """Happy path: returns deactivated InfoItemSourceOut with is_active=False."""
    payload = _info_item_source_out_payload(is_active=False, deactivated_at=_TS)
    with respx.mock:
        respx.delete(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A"
            f"/info-sources/01HZZ00000000000000000000F"
        ).mock(return_value=httpx.Response(200, json=payload))
        out = await client.deactivate_info_source_binding(
            "01HZZ00000000000000000000A", "01HZZ00000000000000000000F"
        )
    assert out.is_active is False
    assert out.deactivated_at is not None


@pytest.mark.asyncio
async def test_deactivate_info_source_binding_404_raises_not_found(client):
    with respx.mock:
        respx.delete(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/info-sources/missing"
        ).mock(
            return_value=httpx.Response(
                404,
                json={
                    "detail": {
                        "kind": "lookup",
                        "message": "Active binding not found",
                        "errors": [],
                    }
                },
            )
        )
        with pytest.raises(NotFound):
            await client.deactivate_info_source_binding("01HZZ00000000000000000000A", "missing")


# --- RepSpec assignment endpoints ---


@pytest.mark.asyncio
async def test_assign_rep_spec(client):
    with respx.mock:
        respx.post(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/rep-spec-assignments"
        ).mock(return_value=httpx.Response(201, json=_rep_spec_out_payload()))
        out = await client.assign_rep_spec(
            "01HZZ00000000000000000000A", "01HZZ00000000000000000000D"
        )
    assert out.rep_spec_id == "01HZZ00000000000000000000D"
    assert out.deactivated_at is None


_REP_FIELDS_URL = f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/rep-fields"


_WATCH_SPEC_URL = f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/watch-spec"


@pytest.mark.asyncio
async def test_set_watch_spec_puts_the_whole_document(client):
    """archiver#364: the item-cadence import's write path."""
    doc = {"schema_version": 1, "interval": "6h"}
    with respx.mock:
        route = respx.put(_WATCH_SPEC_URL).mock(
            return_value=httpx.Response(200, json={**_info_item_payload(), "watch_spec": doc})
        )
        out = await client.set_watch_spec("01HZZ00000000000000000000A", doc)
    assert json.loads(route.calls.last.request.content) == {"document": doc}
    assert out.watch_spec.to_dict() == doc


@pytest.mark.asyncio
async def test_set_watch_spec_refusal_raises_validation_error(client):
    with respx.mock:
        respx.put(_WATCH_SPEC_URL).mock(
            return_value=httpx.Response(
                422,
                json={
                    "detail": {
                        "kind": "domain",
                        "message": "watch_spec failed schema validation",
                        "errors": [{"path": "/interval", "message": "does not match"}],
                    }
                },
            )
        )
        with pytest.raises(ValidationError):
            await client.set_watch_spec(
                "01HZZ00000000000000000000A", {"schema_version": 1, "interval": "x"}
            )


_ITEM_URL = f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A"


_TAGS_URL = f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/tags"


@pytest.mark.asyncio
async def test_set_tags_puts_the_whole_set_and_returns_the_item(client):
    """archiver#362 D3: the tag import's write path."""
    with respx.mock:
        route = respx.put(_TAGS_URL).mock(
            return_value=httpx.Response(200, json={**_info_item_payload(), "tags": ["a", "b"]})
        )
        out = await client.set_tags("01HZZ00000000000000000000A", ["b", "a"])
    assert json.loads(route.calls.last.request.content) == {"tags": ["b", "a"]}
    assert out.tags == ["a", "b"]


@pytest.mark.asyncio
async def test_set_tags_refusal_raises_validation_error(client):
    with respx.mock:
        respx.put(_TAGS_URL).mock(
            return_value=httpx.Response(
                422,
                json={
                    "detail": {
                        "kind": "schema",
                        "message": "tags failed validation",
                        "errors": [{"path": "/tags/0", "message": "holds a comma"}],
                    }
                },
            )
        )
        with pytest.raises(ValidationError):
            await client.set_tags("01HZZ00000000000000000000A", ["a,b"])


@pytest.mark.asyncio
async def test_set_tags_on_a_missing_item_raises_not_found(client):
    with respx.mock:
        respx.put(_TAGS_URL).mock(
            return_value=httpx.Response(
                404, json={"detail": {"kind": "lookup", "message": "InfoItem not found"}}
            )
        )
        with pytest.raises(NotFound):
            await client.set_tags("01HZZ00000000000000000000A", ["a"])


@pytest.mark.asyncio
async def test_archive_info_item_posts_and_returns_the_item(client):
    """archiver#361: the watch lifecycle's archive; ``archived_at`` rides the item."""
    with respx.mock:
        route = respx.post(f"{_ITEM_URL}/archive").mock(
            return_value=httpx.Response(200, json={**_info_item_payload(), "archived_at": _TS})
        )
        out = await client.archive_info_item("01HZZ00000000000000000000A")
    assert route.called
    assert out.archived_at is not None


@pytest.mark.asyncio
async def test_restore_info_item_posts_and_returns_the_item(client):
    with respx.mock:
        route = respx.post(f"{_ITEM_URL}/restore").mock(
            return_value=httpx.Response(200, json={**_info_item_payload(), "archived_at": None})
        )
        out = await client.restore_info_item("01HZZ00000000000000000000A")
    assert route.called
    assert out.archived_at is None


@pytest.mark.asyncio
async def test_archive_of_a_missing_item_raises_not_found(client):
    with respx.mock:
        respx.post(f"{_ITEM_URL}/archive").mock(
            return_value=httpx.Response(
                404, json={"detail": {"kind": "lookup", "message": "InfoItem not found"}}
            )
        )
        with pytest.raises(NotFound):
            await client.archive_info_item("01HZZ00000000000000000000A")


@pytest.mark.asyncio
async def test_list_info_items_forwards_the_archived_filter(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(
                200, json={"items": [], "has_more": False, "limit": 100, "offset": 0}
            )
        )
        await client.list_info_items(archived=True)
        assert route.calls.last.request.url.params.get("archived") == "true"
        await client.list_info_items()
        assert "archived" not in route.calls.last.request.url.params


@pytest.mark.asyncio
async def test_set_rep_fields_puts_the_whole_bag(client):
    bag = {"org": {"title": "WA LCB"}}
    with respx.mock:
        route = respx.put(_REP_FIELDS_URL).mock(
            return_value=httpx.Response(200, json={**_info_item_payload(), "rep_fields": bag})
        )
        out = await client.set_rep_fields("01HZZ00000000000000000000A", bag)
    sent = json.loads(route.calls.last.request.content)
    assert sent == {"rep_fields": bag, "allow_destination_change": False}
    assert out.rep_fields.to_dict() == bag


@pytest.mark.asyncio
async def test_set_rep_fields_sends_the_destination_override(client):
    with respx.mock:
        route = respx.put(_REP_FIELDS_URL).mock(
            return_value=httpx.Response(200, json=_info_item_payload())
        )
        await client.set_rep_fields("01HZZ00000000000000000000A", {}, allow_destination_change=True)
    assert json.loads(route.calls.last.request.content)["allow_destination_change"] is True


@pytest.mark.asyncio
async def test_set_rep_fields_refusal_raises_validation_error_with_refusals(client):
    refusals = [{"rep_spec_name": "Org spec", "code": "rep_fields_incomplete"}]
    with respx.mock:
        respx.put(_REP_FIELDS_URL).mock(
            return_value=httpx.Response(
                422,
                json={
                    "detail": {
                        "kind": "domain",
                        "message": "rep_fields would break the active assignment",
                        "errors": [
                            {
                                "path": "/rep_fields/org/title_slug",
                                "message": "required field org.title_slug missing or null",
                                "code": "rep_fields_incomplete",
                            }
                        ],
                        "data": {"refusals": refusals},
                    }
                },
            )
        )
        with pytest.raises(ValidationError) as exc_info:
            await client.set_rep_fields("01HZZ00000000000000000000A", {})
    assert exc_info.value.data == {"refusals": refusals}


@pytest.mark.asyncio
async def test_set_rep_fields_destination_move_raises_conflict(client):
    with respx.mock:
        respx.put(_REP_FIELDS_URL).mock(
            return_value=httpx.Response(
                409,
                json={
                    "detail": {
                        "kind": "conflict",
                        "message": "rep_fields would move where active assignments render",
                        "errors": [],
                        "data": {"moves": [{"before": "a/old/x", "after": "a/new/x"}]},
                    }
                },
            )
        )
        with pytest.raises(Conflict):
            await client.set_rep_fields("01HZZ00000000000000000000A", {"org": {"title": "New"}})


@pytest.mark.asyncio
async def test_deactivate_rep_spec_assignment(client):
    with respx.mock:
        respx.delete(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/rep-spec-assignments/01HZZ00000000000000000000C"
        ).mock(return_value=httpx.Response(204))
        result = await client.deactivate_rep_spec_assignment(
            "01HZZ00000000000000000000A", "01HZZ00000000000000000000C"
        )
    assert result is None


@pytest.mark.asyncio
async def test_deactivate_rep_spec_assignment_404_raises_not_found(client):
    with respx.mock:
        respx.delete(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/rep-spec-assignments/missing"
        ).mock(
            return_value=httpx.Response(
                404,
                json={
                    "detail": {
                        "kind": "lookup",
                        "message": "RepSpec assignment not found",
                        "errors": [],
                    }
                },
            )
        )
        with pytest.raises(NotFound):
            await client.deactivate_rep_spec_assignment("01HZZ00000000000000000000A", "missing")


@pytest.mark.asyncio
async def test_set_public_url(client):
    payload = _rep_spec_out_payload()
    payload["public_url"] = "https://s3.example.com/replicated/foo.pdf"
    with respx.mock:
        respx.patch(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/rep-spec-assignments/01HZZ00000000000000000000C"
        ).mock(return_value=httpx.Response(200, json=payload))
        out = await client.set_public_url(
            "01HZZ00000000000000000000A",
            "01HZZ00000000000000000000C",
            "https://s3.example.com/replicated/foo.pdf",
        )
    assert out.public_url == "https://s3.example.com/replicated/foo.pdf"


# --- InfoSource binding ---


@pytest.mark.asyncio
async def test_add_info_source(client):
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/info-sources").mock(
            return_value=httpx.Response(201, json=_info_item_source_out_payload())
        )
        out = await client.add_info_source(
            "01HZZ00000000000000000000A",
            "01HZZ00000000000000000000F",
        )
    assert out.info_source_id == "01HZZ00000000000000000000F"
    assert out.id == "01HZZ00000000000000000000T"
    assert out.is_active is True


@pytest.mark.asyncio
async def test_a_binding_from_a_pre_4_29_server_has_no_id(client):
    """Servers before archiver#392 send no ``id``; the SDK must still parse them."""
    payload = _info_item_source_out_payload()
    del payload["id"]
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/info-sources").mock(
            return_value=httpx.Response(201, json=payload)
        )
        out = await client.add_info_source(
            "01HZZ00000000000000000000A",
            "01HZZ00000000000000000000F",
        )
    assert out.info_source_id == "01HZZ00000000000000000000F"
    assert not out.id


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [200, 201])
async def test_replace_primary_source(client, status):
    """archiver#45: one PUT is the swap; 201 on first assignment, 200 otherwise."""
    with respx.mock:
        route = respx.put(
            f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/primary-source"
        ).mock(return_value=httpx.Response(status, json=_info_item_source_out_payload()))
        out = await client.replace_primary_source(
            "01HZZ00000000000000000000A",
            "01HZZ00000000000000000000F",
        )
    assert json.loads(route.calls.last.request.content) == {
        "info_source_id": "01HZZ00000000000000000000F"
    }
    assert out.info_source_id == "01HZZ00000000000000000000F"
    assert out.is_active is True


@pytest.mark.asyncio
async def test_replace_primary_source_404_raises_not_found(client):
    with respx.mock:
        respx.put(f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/primary-source").mock(
            return_value=httpx.Response(
                404,
                json={
                    "detail": {"kind": "lookup", "message": "InfoSource not found", "errors": []}
                },
            )
        )
        with pytest.raises(NotFound):
            await client.replace_primary_source(
                "01HZZ00000000000000000000A", "01HZZ00000000000000000000F"
            )


# --- SourceRevision endpoints ---


@pytest.mark.asyncio
async def test_post_source_revision(client):
    import datetime

    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/source-revisions").mock(
            return_value=httpx.Response(201, json=_source_revision_payload())
        )
        out = await client.post_source_revision(
            info_source_id="01HZZ00000000000000000000F",
            content_fingerprint="sha256:abc",
            captured_at=datetime.datetime(2026, 5, 4, tzinfo=datetime.UTC),
        )
    assert out.content_fingerprint == "sha256:abc"
    assert out.source_revision_id == "01HZZ00000000000000000000E"


@pytest.mark.asyncio
async def test_post_source_revision_with_client_supplied_ulid(client):
    """Client-supplied source_revision_id is forwarded in the request body."""
    import datetime
    import json

    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/source-revisions").mock(
            return_value=httpx.Response(201, json=_source_revision_payload())
        )
        await client.post_source_revision(
            info_source_id="01HZZ00000000000000000000F",
            content_fingerprint="sha256:abc",
            captured_at=datetime.datetime(2026, 5, 4, tzinfo=datetime.UTC),
            source_revision_id="01JV0000000000000000000000",
        )
    sent = json.loads(route.calls[0].request.content)
    assert sent["source_revision_id"] == "01JV0000000000000000000000"


@pytest.mark.asyncio
async def test_a_source_revision_reads_its_kept_file(client):
    """The raw file behind the revision (archiver#714, SDK 5.30.0)."""
    import datetime

    from archiver_client import KeptFileOut

    payload = _source_revision_payload()
    payload["file"] = {
        "content_fingerprint": "e" * 64,
        "uri": f"gs://co-gcs-replicator/blobs/{'e' * 64}.bin",
        "size_bytes": 2048,
        "media_type": "application/pdf",
        "media_type_mismatch": None,
    }
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/source-revisions").mock(
            return_value=httpx.Response(200, json=payload)
        )
        out = await client.post_source_revision(
            info_source_id="01HZZ00000000000000000000F",
            content_fingerprint="sha256:abc",
            captured_at=datetime.datetime(2026, 5, 4, tzinfo=datetime.UTC),
        )
    assert isinstance(out.file, KeptFileOut)
    assert out.file.content_fingerprint == "e" * 64
    assert out.file.size_bytes == 2048


@pytest.mark.asyncio
async def test_a_source_revision_from_a_server_without_file_still_reads(client):
    """A 4.66 server sends no ``file``: optional, so the read still works."""
    with respx.mock:
        respx.patch(f"{BASE_URL}/api/v1/source-revisions/01HZZ00000000000000000000E").mock(
            return_value=httpx.Response(200, json=_source_revision_payload())
        )
        out = await client.patch_source_revision_cache("01HZZ00000000000000000000E")
    assert not out.file


@pytest.mark.asyncio
async def test_patch_source_revision_cache(client):
    payload = _source_revision_payload()
    payload["content_cache_uri"] = "s3://bucket/key"
    with respx.mock:
        respx.patch(f"{BASE_URL}/api/v1/source-revisions/01HZZ00000000000000000000E").mock(
            return_value=httpx.Response(200, json=payload)
        )
        out = await client.patch_source_revision_cache(
            "01HZZ00000000000000000000E",
            content_cache_uri="s3://bucket/key",
        )
    assert out.content_cache_uri == "s3://bucket/key"


# --- Bind revision ---


# --- Top-level InfoSource endpoints ---


@pytest.mark.asyncio
async def test_create_info_source(client):
    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/info-sources").mock(
            return_value=httpx.Response(201, json=_top_info_source_payload()),
        )
        out = await client.create_info_source(
            "https://example.com/p",
            [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}],
        )
    sent_body = route.calls[0].request.read()
    assert b'"url"' in sent_body
    assert b'"source_specs"' in sent_body
    assert out.url == "https://example.com/p"
    assert len(out.source_specs) == 1


@pytest.mark.asyncio
async def test_get_info_source(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/info-sources/01HZZ00000000000000000000F").mock(
            return_value=httpx.Response(200, json=_top_info_source_payload())
        )
        out = await client.get_info_source("01HZZ00000000000000000000F")
    assert out.info_source_id == "01HZZ00000000000000000000F"
    assert out.domain_name == "example.com"


@pytest.mark.asyncio
async def test_list_info_sources_no_filter(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-sources").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [_top_info_source_payload()],
                    "has_more": False,
                    "limit": 100,
                    "offset": 0,
                },
            )
        )
        out = await client.list_info_sources()
    assert out.has_more is False
    assert out.limit == 100
    assert out.offset == 0
    assert len(out.items) == 1
    # No query string when filter is omitted
    assert b"url" not in route.calls[0].request.url.query


@pytest.mark.asyncio
async def test_list_info_sources_filter_by_url(client):
    filter_url = "https://example.com/filter"
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-sources").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [_top_info_source_payload(url=filter_url)],
                    "has_more": False,
                    "limit": 100,
                    "offset": 0,
                },
            )
        )
        out = await client.list_info_sources(url=filter_url)
    assert len(out.items) == 1
    assert out.items[0].url == filter_url
    assert b"url" in route.calls[0].request.url.query


@pytest.mark.asyncio
async def test_list_info_sources_forwards_pagination_params(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/info-sources").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [_top_info_source_payload()],
                    "has_more": True,
                    "limit": 1,
                    "offset": 4,
                },
            )
        )
        out = await client.list_info_sources(limit=1, offset=4)
    assert route.calls.last.request.url.params.get("limit") == "1"
    assert route.calls.last.request.url.params.get("offset") == "4"
    assert out.has_more is True


@pytest.mark.asyncio
async def test_update_info_source_specs(client):
    new_specs = [
        {
            "schema_version": 1,
            "extraction": {"algorithm": "css", "selector": "#main"},
            "fingerprint": {},
        }
    ]
    with respx.mock:
        route = respx.patch(
            f"{BASE_URL}/api/v1/info-sources/01HZZ00000000000000000000F/source-specs"
        ).mock(
            return_value=httpx.Response(200, json=_top_info_source_payload(source_specs=new_specs)),
        )
        out = await client.update_info_source_specs("01HZZ00000000000000000000F", new_specs)
    sent_body = route.calls[0].request.read()
    assert b'"source_specs"' in sent_body
    assert [spec.to_dict() for spec in out.source_specs] == new_specs


_CAPTURE_POLICY_URL = f"{BASE_URL}/api/v1/info-sources/01HZZ00000000000000000000F/capture-policy"


@pytest.mark.asyncio
async def test_set_capture_policy_patches_the_whole_policy(client):
    """archiver#380 slice C: the stored policy comes back with every default filled."""
    stored = {
        "viewport": {"width": 390, "height": 844},
        "full_page": False,
        "wait": {"kind": "delay", "selector": None, "seconds": 2.5},
        "on_revision": True,
    }
    with respx.mock:
        route = respx.patch(_CAPTURE_POLICY_URL).mock(
            return_value=httpx.Response(
                200, json={**_top_info_source_payload(), "capture_policy": stored}
            )
        )
        out = await client.set_capture_policy(
            "01HZZ00000000000000000000F",
            {
                "viewport": {"width": 390, "height": 844},
                "full_page": False,
                "wait": {"kind": "delay", "seconds": 2.5},
                "on_revision": True,
            },
        )
    sent = json.loads(route.calls.last.request.content)
    assert sent["capture_policy"]["on_revision"] is True
    assert sent["capture_policy"]["wait"] == {"kind": "delay", "seconds": 2.5}
    # Output is the stored document, a plain mapping (not re-validated).
    assert out.capture_policy.to_dict() == stored


@pytest.mark.asyncio
async def test_set_capture_policy_none_sends_null(client):
    with respx.mock:
        route = respx.patch(_CAPTURE_POLICY_URL).mock(
            return_value=httpx.Response(
                200, json={**_top_info_source_payload(), "capture_policy": None}
            )
        )
        out = await client.set_capture_policy("01HZZ00000000000000000000F", None)
    assert json.loads(route.calls.last.request.content) == {"capture_policy": None}
    assert out.capture_policy is None


_RENDER_URL = f"{BASE_URL}/api/v1/info-sources/01HZZ00000000000000000000F/render"


@pytest.mark.asyncio
async def test_set_render_sends_the_mode_and_the_acknowledgement(client):
    """archiver#379: the stored mode comes back on InfoSourceOut.render."""
    with respx.mock:
        route = respx.patch(_RENDER_URL).mock(
            return_value=httpx.Response(
                200, json={**_top_info_source_payload(), "render": "browser"}
            )
        )
        out = await client.set_render(
            "01HZZ00000000000000000000F", "browser", acknowledge_discontinuity=True
        )
    assert json.loads(route.calls.last.request.content) == {
        "render": "browser",
        "acknowledge_discontinuity": True,
    }
    assert out.render == "browser"


@pytest.mark.asyncio
async def test_set_render_sends_a_wait_and_reads_it_back(client):
    """archiver#615: the browser wait condition travels beside the mode."""
    wait = {"kind": "selector", "selector": "#t tbody tr, #t #no-data"}
    with respx.mock:
        route = respx.patch(_RENDER_URL).mock(
            return_value=httpx.Response(
                200, json={**_top_info_source_payload(), "render": "browser", "wait": wait}
            )
        )
        out = await client.set_render(
            "01HZZ00000000000000000000F",
            "browser",
            wait=wait,
            acknowledge_discontinuity=True,
        )
    assert json.loads(route.calls.last.request.content) == {
        "render": "browser",
        "wait": wait,
        "acknowledge_discontinuity": True,
    }
    assert out.wait.to_dict() == wait


@pytest.mark.asyncio
async def test_set_render_wait_none_clears_it(client):
    with respx.mock:
        route = respx.patch(_RENDER_URL).mock(
            return_value=httpx.Response(
                200, json={**_top_info_source_payload(), "render": "browser", "wait": None}
            )
        )
        out = await client.set_render(
            "01HZZ00000000000000000000F", "browser", wait=None, acknowledge_discontinuity=True
        )
    assert json.loads(route.calls.last.request.content)["wait"] is None
    assert out.wait is None


_FD_URL = f"{BASE_URL}/api/v1/info-sources/01HZZ00000000000000000000F/fetch-discontinuities"


@pytest.mark.asyncio
async def test_list_fetch_discontinuities_returns_the_page(client):
    """archiver#567: a source's acknowledged fetch changes, newest first."""
    row = {
        "fetch_discontinuity_id": "01J00000000000000000000001",
        "info_source_id": "01HZZ00000000000000000000F",
        "field": "render",
        "before_value": "http",
        "after_value": "browser",
        "domain_name": None,
        "changed_at": "2026-12-01T12:00:00Z",
        "surface": "api",
        "changed_by": "01J00000000000000000000002",
        "changed_by_key": "01J00000000000000000000003",
    }
    with respx.mock:
        route = respx.get(_FD_URL).mock(
            return_value=httpx.Response(
                200, json={"items": [row], "has_more": False, "limit": 10, "offset": 5}
            )
        )
        out = await client.list_fetch_discontinuities(
            "01HZZ00000000000000000000F", limit=10, offset=5
        )
    assert route.calls.last.request.url.params.get("limit") == "10"
    assert route.calls.last.request.url.params.get("offset") == "5"
    (item,) = out.items
    assert (item.field, item.before_value, item.after_value) == ("render", "http", "browser")
    assert item.changed_by_key == "01J00000000000000000000003"


@pytest.mark.asyncio
async def test_list_fetch_discontinuities_decodes_a_value_it_does_not_know(client):
    """CR 1: ``field`` and ``surface`` are open strings, so a vocabulary the server
    grows later (a header beyond user-agent, a new surface) still decodes here."""
    row = {
        "fetch_discontinuity_id": "01J00000000000000000000001",
        "info_source_id": "01HZZ00000000000000000000F",
        "field": "accept",
        "before_value": None,
        "after_value": "text/html",
        "domain_name": "example.com",
        "changed_at": "2026-12-01T12:00:00Z",
        "surface": "cli",
        "changed_by": None,
        "changed_by_key": None,
    }
    with respx.mock:
        respx.get(_FD_URL).mock(
            return_value=httpx.Response(
                200, json={"items": [row], "has_more": False, "limit": 100, "offset": 0}
            )
        )
        out = await client.list_fetch_discontinuities("01HZZ00000000000000000000F")
    (item,) = out.items
    assert (item.field, item.surface) == ("accept", "cli")


@pytest.mark.asyncio
async def test_list_fetch_discontinuities_sends_no_paging_by_default(client):
    with respx.mock:
        route = respx.get(_FD_URL).mock(
            return_value=httpx.Response(
                200, json={"items": [], "has_more": False, "limit": 100, "offset": 0}
            )
        )
        out = await client.list_fetch_discontinuities("01HZZ00000000000000000000F")
    assert dict(route.calls.last.request.url.params) == {}
    assert out.items == []


@pytest.mark.asyncio
async def test_set_render_outside_the_two_modes_raises_before_sending(client):
    with respx.mock:
        route = respx.patch(_RENDER_URL).mock(return_value=httpx.Response(200, json={}))
        with pytest.raises(ValueError, match="chrome"):
            await client.set_render("01HZZ00000000000000000000F", "chrome")
    assert not route.called


@pytest.mark.asyncio
async def test_set_render_unacknowledged_change_raises_conflict(client):
    data = {
        "info_source_id": "01HZZ00000000000000000000F",
        "render_before": "http",
        "render_after": "browser",
        "info_item_ids": [],
        "latest_source_media_type": "text/xml",
        "not_fetchable_media_type": "text/xml",
    }
    with respx.mock:
        route = respx.patch(_RENDER_URL).mock(
            return_value=httpx.Response(
                409,
                json={
                    "detail": {
                        "kind": "conflict",
                        "message": "changing render from http to browser is a fingerprint "
                        "discontinuity; resend with acknowledge_discontinuity to store it",
                        "errors": [
                            {
                                "path": "/render",
                                "message": "0 item(s)",
                                "code": "render_discontinuity",
                            }
                        ],
                        "data": data,
                    }
                },
            )
        )
        with pytest.raises(Conflict) as exc_info:
            await client.set_render("01HZZ00000000000000000000F", "browser")
    assert json.loads(route.calls.last.request.content)["acknowledge_discontinuity"] is False
    assert exc_info.value.data["not_fetchable_media_type"] == "text/xml"


@pytest.mark.asyncio
async def test_update_info_source_specs_not_found_raises(client):
    with respx.mock:
        respx.patch(f"{BASE_URL}/api/v1/info-sources/01HZZ00000000000000000000F/source-specs").mock(
            return_value=httpx.Response(
                404,
                json={
                    "detail": {
                        "kind": "lookup",
                        "message": "InfoSource not found",
                        "errors": [],
                        "data": {},
                    }
                },
            )
        )
        with pytest.raises(NotFound):
            await client.update_info_source_specs(
                "01HZZ00000000000000000000F",
                [
                    {
                        "schema_version": 1,
                        "extraction": {"algorithm": "full_page"},
                        "fingerprint": {},
                    }
                ],
            )


# --- Domain endpoints (typed, v4.2.0) ---


@pytest.mark.asyncio
async def test_list_domains_returns_typed_page(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/domains").mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [_domain_payload()],
                    "has_more": False,
                    "limit": 100,
                    "offset": 0,
                },
            )
        )
        out = await client.list_domains(is_active=True)
    assert isinstance(out, PageDomainOut)
    assert out.has_more is False
    assert len(out.items) == 1
    assert isinstance(out.items[0], DomainOut)
    assert out.items[0].name == "example.com"
    assert route.calls.last.request.url.params.get("is_active") == "true"


@pytest.mark.asyncio
async def test_list_domains_forwards_filters_and_pagination(client):
    with respx.mock:
        route = respx.get(f"{BASE_URL}/api/v1/domains").mock(
            return_value=httpx.Response(
                200,
                json={"items": [], "has_more": True, "limit": 5, "offset": 10},
            )
        )
        out = await client.list_domains(archived=True, limit=5, offset=10)
    params = route.calls.last.request.url.params
    assert params.get("archived") == "true"
    assert params.get("limit") == "5"
    assert params.get("offset") == "10"
    assert "is_active" not in params
    assert out.has_more is True


@pytest.mark.asyncio
async def test_get_domain_returns_typed_model(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(200, json=_domain_payload())
        )
        out = await client.get_domain("example.com")
    assert isinstance(out, DomainOut)
    assert out.name == "example.com"
    assert out.is_active is True
    assert out.archived_at is None


@pytest.mark.asyncio
async def test_get_domain_not_found_raises(client):
    with respx.mock:
        respx.get(f"{BASE_URL}/api/v1/domains/nope.example").mock(
            return_value=httpx.Response(
                404,
                json={
                    "detail": {
                        "kind": "lookup",
                        "message": "Domain not found",
                        "errors": [],
                        "data": {},
                    }
                },
            )
        )
        with pytest.raises(NotFound):
            await client.get_domain("nope.example")


@pytest.mark.asyncio
async def test_upsert_domain_sends_patch_body_and_returns_typed_model(client):
    with respx.mock:
        route = respx.patch(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(
                200, json=_domain_payload(notes="state portal", is_active=False)
            )
        )
        out = await client.upsert_domain("example.com", notes="state portal", is_active=False)
    sent_body = route.calls[0].request.read()
    assert b'"notes"' in sent_body
    assert b'"is_active"' in sent_body
    assert isinstance(out, DomainOut)
    assert out.notes == "state portal"
    assert out.is_active is False


@pytest.mark.asyncio
async def test_upsert_domain_omits_unset_fields(client):
    with respx.mock:
        route = respx.patch(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(200, json=_domain_payload())
        )
        await client.upsert_domain("example.com")
    sent_body = route.calls[0].request.read()
    assert b'"notes"' not in sent_body
    assert b'"is_active"' not in sent_body


@pytest.mark.asyncio
async def test_upsert_domain_sends_the_fetch_policy_fields(client):
    spec = {"schema_version": 1, "interval": "6h"}
    with respx.mock:
        route = respx.patch(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(
                200, json=_domain_payload(min_interval_seconds=2.5, default_watch_spec=spec)
            )
        )
        out = await client.upsert_domain(
            "example.com", min_interval_seconds=2.5, default_watch_spec=spec
        )
    assert json.loads(route.calls[0].request.read()) == {
        "min_interval_seconds": 2.5,
        "default_watch_spec": spec,
    }
    assert out.min_interval_seconds == 2.5
    assert out.default_watch_spec.to_dict() == spec


@pytest.mark.asyncio
async def test_upsert_domain_none_cadence_clears_and_omitted_leaves_it(client):
    with respx.mock:
        route = respx.patch(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(200, json=_domain_payload())
        )
        await client.upsert_domain("example.com", default_watch_spec=None)
        await client.upsert_domain("example.com")
    assert json.loads(route.calls[0].request.read()) == {"default_watch_spec": None}
    assert json.loads(route.calls[1].request.read()) == {}


@pytest.mark.asyncio
async def test_delete_domain_returns_none(client):
    with respx.mock:
        respx.delete(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(204)
        )
        out = await client.delete_domain("example.com")
    assert out is None


@pytest.mark.asyncio
async def test_delete_domain_conflict_raises(client):
    with respx.mock:
        respx.delete(f"{BASE_URL}/api/v1/domains/example.com").mock(
            return_value=httpx.Response(
                409,
                json={
                    "detail": {
                        "kind": "conflict",
                        "message": "InfoSources reference this domain",
                        "errors": [],
                        "data": {},
                    }
                },
            )
        )
        with pytest.raises(Conflict):
            await client.delete_domain("example.com")


@pytest.mark.asyncio
async def test_archive_domain_returns_typed_model(client):
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/domains/example.com/archive").mock(
            return_value=httpx.Response(200, json=_domain_payload(archived_at=_TS))
        )
        out = await client.archive_domain("example.com")
    assert isinstance(out, DomainOut)
    assert out.archived_at is not None


@pytest.mark.asyncio
async def test_restore_domain_returns_typed_model(client):
    with respx.mock:
        respx.post(f"{BASE_URL}/api/v1/domains/example.com/restore").mock(
            return_value=httpx.Response(200, json=_domain_payload())
        )
        out = await client.restore_domain("example.com")
    assert isinstance(out, DomainOut)
    assert out.archived_at is None


# --- Power Map org link (archiver#304) ---

_ORG_URL = f"{BASE_URL}/api/v1/info-items/01HZZ00000000000000000000A/org"
_PM_ORG_ID = "01JPM00000000000000000000A"


def _org_payload() -> dict:
    return {
        "pm_org_id": _PM_ORG_ID,
        "name": "Washington State Liquor and Cannabis Board",
        "acronym": "WSLCB",
        "active": True,
        "archived_at": None,
        "succeeded_by": None,
        "merged_into": None,
        "renamed_from": None,
        "renamed_at": None,
        "missing_since": None,
        "checked_at": _TS,
    }


@pytest.mark.asyncio
async def test_set_org_links_and_returns_the_org(client):
    with respx.mock:
        route = respx.put(_ORG_URL).mock(
            return_value=httpx.Response(
                200,
                json={**_info_item_payload(), "pm_org_id": _PM_ORG_ID, "org": _org_payload()},
            )
        )
        out = await client.set_org("01HZZ00000000000000000000A", _PM_ORG_ID)
    assert json.loads(route.calls.last.request.content) == {
        "pm_org_id": _PM_ORG_ID,
        "allow_destination_change": False,
    }
    assert out.pm_org_id == _PM_ORG_ID
    assert out.org.name == "Washington State Liquor and Cannabis Board"


@pytest.mark.asyncio
async def test_set_org_none_unlinks_with_an_explicit_null(client):
    with respx.mock:
        route = respx.put(_ORG_URL).mock(
            return_value=httpx.Response(200, json=_info_item_payload())
        )
        await client.set_org("01HZZ00000000000000000000A", None, allow_destination_change=True)
    assert json.loads(route.calls.last.request.content) == {
        "pm_org_id": None,
        "allow_destination_change": True,
    }


@pytest.mark.asyncio
async def test_set_org_power_map_down_raises_server_error(client):
    with respx.mock:
        respx.put(_ORG_URL).mock(
            return_value=httpx.Response(
                503,
                json={
                    "detail": {
                        "kind": "server",
                        "message": "Power Map unavailable: request timed out",
                        "errors": [],
                        "data": {"reason": "request timed out", "retry_after": None},
                    }
                },
            )
        )
        with pytest.raises(ServerError) as exc_info:
            await client.set_org("01HZZ00000000000000000000A", _PM_ORG_ID)
    assert exc_info.value.data["reason"] == "request timed out"


@pytest.mark.asyncio
async def test_create_info_item_sends_pm_org_id(client):
    with respx.mock:
        route = respx.post(f"{BASE_URL}/api/v1/info-items").mock(
            return_value=httpx.Response(201, json=_info_item_payload())
        )
        await client.create_info_item(name="X", pm_org_id=_PM_ORG_ID)
    assert json.loads(route.calls.last.request.content)["pm_org_id"] == _PM_ORG_ID


_PROFILE_URL = f"{_ITEM_URL}/temporal-profile"
_PROFILE_BODY = {
    "profile_type": "event",
    "reference_date": "2026-11-15",
    "rules": [{"days_before": 7, "interval": "1h"}],
    "post_action": "deactivate",
}


def _profile_payload(**overrides) -> dict:
    return {
        "info_item_id": "01HZZ00000000000000000000A",
        "date_range_start": None,
        "date_range_end": None,
        "is_active": True,
        "resolved_interval": "1h",
        "evaluated_on": "2026-11-10",
        "fired_at": None,
        "created_at": _TS,
        "updated_at": _TS,
        **_PROFILE_BODY,
        **overrides,
    }


@pytest.mark.asyncio
async def test_set_temporal_profile_puts_the_whole_document(client):
    """archiver#365: a create-or-replace; the response carries today's result."""
    with respx.mock:
        route = respx.put(_PROFILE_URL).mock(
            return_value=httpx.Response(200, json=_profile_payload())
        )
        out = await client.set_temporal_profile("01HZZ00000000000000000000A", _PROFILE_BODY)
    sent = json.loads(route.calls.last.request.content)
    assert sent["reference_date"] == "2026-11-15"
    assert sent["rules"] == [{"days_before": 7, "interval": "1h"}]
    assert out.resolved_interval == "1h"


@pytest.mark.asyncio
async def test_get_temporal_profile_returns_it(client):
    with respx.mock:
        respx.get(_PROFILE_URL).mock(return_value=httpx.Response(200, json=_profile_payload()))
        out = await client.get_temporal_profile("01HZZ00000000000000000000A")
    assert out.profile_type == "event"


@pytest.mark.asyncio
async def test_delete_temporal_profile_returns_none(client):
    with respx.mock:
        route = respx.delete(_PROFILE_URL).mock(return_value=httpx.Response(204))
        assert await client.delete_temporal_profile("01HZZ00000000000000000000A") is None
    assert route.called


@pytest.mark.asyncio
async def test_an_item_without_a_profile_raises_not_found(client):
    with respx.mock:
        respx.get(_PROFILE_URL).mock(
            return_value=httpx.Response(
                404, json={"detail": {"kind": "lookup", "message": "TemporalProfile not found"}}
            )
        )
        with pytest.raises(NotFound):
            await client.get_temporal_profile("01HZZ00000000000000000000A")


@pytest.mark.asyncio
async def test_a_refused_profile_raises_validation_error(client):
    with respx.mock:
        respx.put(_PROFILE_URL).mock(
            return_value=httpx.Response(
                422,
                json={
                    "detail": {
                        "kind": "schema",
                        "message": "temporal profile failed validation",
                        "errors": [{"path": "reference_date", "message": "the window ended"}],
                    }
                },
            )
        )
        with pytest.raises(ValidationError):
            await client.set_temporal_profile("01HZZ00000000000000000000A", _PROFILE_BODY)


# --- notification subscriptions (archiver#363) ---

_SUBS_URL = f"{BASE_URL}/api/v1/notification-subscriptions"
_SUB_ID = "01HZZ00000000000000000000S"
_SUB_BODY = {
    "title": "Ops",
    "scope": "global",
    "events": ["change_detected", "watch_error"],
    "remote_channel_id": "01M5APS9R7A0QEDB9522MRA4CT",
}


def _subscription_payload(**overrides) -> dict:
    return {
        "id": _SUB_ID,
        "domain_id": None,
        "domain": None,
        "info_item_id": None,
        "content_config": None,
        "is_active": True,
        "imported_watcher_id": None,
        "created_at": _TS,
        "updated_at": _TS,
        **_SUB_BODY,
        **overrides,
    }


@pytest.mark.asyncio
async def test_create_notification_subscription_posts_the_body(client):
    body = _SUB_BODY | {
        "content_config": {"default": {"include_domain": True}},
        "imported_watcher_id": "01KQN12MHJJHFETN2XMDF98GHA",
    }
    with respx.mock:
        route = respx.post(_SUBS_URL).mock(
            return_value=httpx.Response(
                201,
                json=_subscription_payload(
                    content_config=body["content_config"],
                    imported_watcher_id=body["imported_watcher_id"],
                ),
            )
        )
        out = await client.create_notification_subscription(body)
    assert json.loads(route.calls.last.request.content) == body
    assert out.id == _SUB_ID
    assert out.imported_watcher_id == "01KQN12MHJJHFETN2XMDF98GHA"
    assert out.content_config.to_dict() == {"default": {"include_domain": True}}


@pytest.mark.asyncio
async def test_list_notification_subscriptions_forwards_the_filters(client):
    with respx.mock:
        route = respx.get(_SUBS_URL).mock(
            return_value=httpx.Response(
                200,
                json={
                    "items": [_subscription_payload()],
                    "has_more": False,
                    "limit": 50,
                    "offset": 0,
                },
            )
        )
        page = await client.list_notification_subscriptions(
            scope="domain", domain="a.example.com", is_active=True, limit=50
        )
    params = route.calls.last.request.url.params
    assert params["scope"] == "domain"
    assert params["domain"] == "a.example.com"
    assert params["is_active"] == "true"
    assert params["limit"] == "50"
    assert "info_item_id" not in params and "offset" not in params
    assert [s.id for s in page.items] == [_SUB_ID]


@pytest.mark.asyncio
async def test_get_notification_subscription(client):
    with respx.mock:
        respx.get(f"{_SUBS_URL}/{_SUB_ID}").mock(
            return_value=httpx.Response(200, json=_subscription_payload())
        )
        out = await client.get_notification_subscription(_SUB_ID)
    assert out.title == "Ops"


@pytest.mark.asyncio
async def test_update_notification_subscription_sends_only_the_changes_null_included(client):
    with respx.mock:
        route = respx.patch(f"{_SUBS_URL}/{_SUB_ID}").mock(
            return_value=httpx.Response(200, json=_subscription_payload(is_active=False))
        )
        out = await client.update_notification_subscription(
            _SUB_ID, {"is_active": False, "content_config": None}
        )
    assert json.loads(route.calls.last.request.content) == {
        "is_active": False,
        "content_config": None,
    }
    assert out.is_active is False


@pytest.mark.asyncio
async def test_delete_notification_subscription_returns_none(client):
    with respx.mock:
        route = respx.delete(f"{_SUBS_URL}/{_SUB_ID}").mock(return_value=httpx.Response(204))
        assert await client.delete_notification_subscription(_SUB_ID) is None
    assert route.called


@pytest.mark.asyncio
async def test_a_duplicate_import_key_raises_conflict(client):
    with respx.mock:
        respx.post(_SUBS_URL).mock(
            return_value=httpx.Response(
                409, json={"detail": {"kind": "conflict", "message": "already imported"}}
            )
        )
        with pytest.raises(Conflict):
            await client.create_notification_subscription(_SUB_BODY)


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["scope", "domain", "imported_watcher_id", "titel"])
async def test_update_notification_subscription_refuses_a_key_it_cannot_send(client, key):
    """The generated model drops unknown keys, so a re-scope would 200 unchanged (#363)."""
    with respx.mock:
        route = respx.patch(f"{_SUBS_URL}/{_SUB_ID}")
        with pytest.raises(ValueError, match=key):
            await client.update_notification_subscription(_SUB_ID, {key: "x"})
    assert not route.called


@pytest.mark.asyncio
async def test_create_notification_subscription_refuses_an_unknown_key(client):
    with respx.mock:
        route = respx.post(_SUBS_URL)
        with pytest.raises(ValueError, match="channel_hint"):
            await client.create_notification_subscription(_SUB_BODY | {"channel_hint": "#ops"})
    assert not route.called
