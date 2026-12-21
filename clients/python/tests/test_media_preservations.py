"""Media preservation through the SDK (archiver#662, SDK 5.26.0; kept_uri 5.29.0, #700)."""

import json

import httpx
import pytest
import respx

from archiver_client import MediaPreservationOut, NotFound, ValidationError

from .conftest import BASE_URL

_TS = "2026-12-19T00:00:00Z"
ITEM = "01HZZ00000000000000000000A"
PRESERVATION = "01HZZ00000000000000000000P"
URL = f"{BASE_URL}/api/v1/info-items/{ITEM}/media-preservations"


def _output(name: str, status: str | None = None) -> dict:
    return {
        "output": name,
        "status": status,
        "content_fingerprint": None,
        "uri": None,
        "public_url": None,
        "media_type": None,
        "size_bytes": None,
        "source_sha256": None,
        "method": None,
        "reason": None,
        "detail": None,
    }


def _preservation(state: str = "queued", outputs: list | None = None) -> dict:
    return {
        "preservation_id": PRESERVATION,
        "info_item_id": ITEM,
        "info_source_id": "01HZZ00000000000000000000S",
        "url": "https://tvw.org/watch/x",
        "kind": "video",
        "refresh": False,
        "state": state,
        "reason": None,
        "detail": None,
        "outputs": outputs or [_output("full"), _output("analysis-audio/1")],
        "destination": None,
        "command_id": None,
        "attempt": None,
        "tools": None,
        "fetched": None,
        "created_at": _TS,
        "issued_at": None,
        "closed_at": None,
    }


@pytest.mark.parametrize("status", [202, 200])
async def test_request_sends_the_body_and_returns_the_preservation(client, status):
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(status, json=_preservation()))

        out = await client.request_media_preservation(
            ITEM, outputs=["full", "analysis-audio/1"], kind="video"
        )

    assert json.loads(route.calls.last.request.content) == {
        "outputs": ["full", "analysis-audio/1"],
        "kind": "video",
        "refresh": False,
    }
    assert isinstance(out, MediaPreservationOut)
    assert out.preservation_id == PRESERVATION
    assert [o.output for o in out.outputs] == ["full", "analysis-audio/1"]
    assert str(out.state) == "queued"


async def test_request_names_a_source_and_refresh(client):
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(202, json=_preservation()))

        await client.request_media_preservation(
            ITEM,
            outputs=["analysis-audio/1"],
            info_source_id="01HZZ00000000000000000000S",
            refresh=True,
        )

    assert json.loads(route.calls.last.request.content) == {
        "outputs": ["analysis-audio/1"],
        "info_source_id": "01HZZ00000000000000000000S",
        "refresh": True,
    }


async def test_an_unknown_output_is_refused_before_sending(client):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(URL)

        with pytest.raises(ValueError):
            await client.request_media_preservation(ITEM, outputs=["thumbnail"])

    assert not route.called


async def test_a_refusal_raises_validation_error(client):
    envelope = {
        "detail": {
            "kind": "domain",
            "message": "no media assignment",
            "errors": [{"path": "/outputs", "message": "x", "code": "no_media_assignment"}],
            "data": None,
        }
    }
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(422, json=envelope))

        with pytest.raises(ValidationError):
            await client.request_media_preservation(ITEM, outputs=["audio_track"])


async def test_get_reads_one_back(client):
    body = _preservation("stored", [_output("analysis-audio/1", "stored")])
    with respx.mock:
        respx.get(f"{URL}/{PRESERVATION}").mock(return_value=httpx.Response(200, json=body))

        out = await client.get_media_preservation(ITEM, PRESERVATION)

    assert str(out.state) == "stored"
    assert str(out.outputs[0].status) == "stored"


async def test_get_reads_each_outputs_kept_copy(client):
    """archiver#700, SDK 5.29.0: the permanent copy, as Replicator reported it."""
    kept = "gs://co-gcs-replicator/blobs/" + "a" * 64 + ".bin"
    full = _output("full", "stored") | {"kept_uri": kept}
    body = _preservation("stored", [full, _output("analysis-audio/1", "stored")])
    with respx.mock:
        respx.get(f"{URL}/{PRESERVATION}").mock(return_value=httpx.Response(200, json=body))

        out = await client.get_media_preservation(ITEM, PRESERVATION)

    assert out.outputs[0].kept_uri == kept
    assert not out.outputs[1].kept_uri


async def test_get_reads_a_kind_mismatch(client):
    """archiver#699, SDK 5.28.0: the server's verdict on the caller's ``kind``."""
    body = _preservation("stored", [_output("full", "stored")])
    body["kind_mismatch"] = "asked as video, but full was stored as audio/mpeg"
    with respx.mock:
        respx.get(f"{URL}/{PRESERVATION}").mock(return_value=httpx.Response(200, json=body))

        out = await client.get_media_preservation(ITEM, PRESERVATION)

    assert out.kind_mismatch == body["kind_mismatch"]


async def test_a_server_before_the_kind_check_still_parses(client):
    """A 4.62 server sends no ``kind_mismatch``: optional, so the read still works."""
    with respx.mock:
        respx.get(f"{URL}/{PRESERVATION}").mock(
            return_value=httpx.Response(200, json=_preservation("stored"))
        )

        out = await client.get_media_preservation(ITEM, PRESERVATION)

    assert not out.kind_mismatch


async def test_get_of_a_missing_one_raises_not_found(client):
    envelope = {"detail": {"kind": "lookup", "message": "not found", "errors": [], "data": None}}
    with respx.mock:
        respx.get(f"{URL}/{PRESERVATION}").mock(return_value=httpx.Response(404, json=envelope))

        with pytest.raises(NotFound):
            await client.get_media_preservation(ITEM, PRESERVATION)
