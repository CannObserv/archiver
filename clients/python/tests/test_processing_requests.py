"""Processing requests through the SDK (archiver#662, SDK 5.27.0)."""

import json

import httpx
import pytest
import respx

from archiver_client import NotFound, ProcessingRequestOut, ValidationError

from .conftest import BASE_URL

_TS = "2026-12-19T00:00:00Z"
REQUEST = "01HZZ00000000000000000000R"
URL = f"{BASE_URL}/api/v1/processing-requests"
ANALYSIS = "a" * 64
ALIGNMENT = {"segments": [{"key": "s1", "offset_us": 1250000}]}


def _request(state: str = "queued", *, output: dict | None = None, inline=None) -> dict:
    return {
        "request_id": REQUEST,
        "processor": "audio_features",
        "info_source_id": "01HZZ00000000000000000000S",
        "inputs": [{"uri": f"gs://co-gcs-replicator/blobs/{ANALYSIS}.bin", "digest": ANALYSIS}],
        "spec": {"algorithm_version": 1},
        "spec_fingerprint": "spec1:sha256:" + "b" * 64,
        "media_type": "audio/ogg",
        "state": state,
        "reason": None,
        "detail": None,
        "output": output,
        "output_inline": inline,
        "output_inline_reason": None,
        "command_id": None,
        "attempt": None,
        "created_at": _TS,
        "issued_at": None,
        "closed_at": None,
    }


@pytest.mark.parametrize("status", [202, 200])
async def test_request_sends_the_body_and_returns_the_request(client, status):
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(status, json=_request()))

        out = await client.request_processing("audio_features", inputs=[ANALYSIS])

    assert json.loads(route.calls.last.request.content) == {
        "processor": "audio_features",
        "inputs": [ANALYSIS],
    }
    assert isinstance(out, ProcessingRequestOut)
    assert out.request_id == REQUEST
    assert str(out.state) == "queued"


async def test_request_sends_a_spec_whole(client):
    spec = {"segments": [{"key": "s1", "start_us": 0, "end_us": 60000000}], "tolerance_ms": 80}
    with respx.mock:
        route = respx.post(URL).mock(return_value=httpx.Response(202, json=_request()))

        await client.request_processing("align", inputs=["c" * 64, "d" * 64], spec=spec)

    assert json.loads(route.calls.last.request.content) == {
        "processor": "align",
        "inputs": ["c" * 64, "d" * 64],
        "spec": spec,
    }


async def test_an_unknown_processor_is_refused_before_sending(client):
    with respx.mock(assert_all_called=False) as mock:
        route = mock.post(URL)

        with pytest.raises(ValueError):
            await client.request_processing("extract", inputs=[ANALYSIS])

    assert not route.called


async def test_a_refusal_raises_validation_error(client):
    envelope = {
        "detail": {
            "kind": "domain",
            "message": "no stored analysis copy",
            "errors": [{"path": "/inputs", "message": "x", "code": "unknown_input"}],
            "data": None,
        }
    }
    with respx.mock:
        respx.post(URL).mock(return_value=httpx.Response(422, json=envelope))

        with pytest.raises(ValidationError):
            await client.request_processing("audio_features", inputs=["f" * 64])


async def test_get_reads_one_back_with_its_output_inline(client):
    output = {
        "empty": False,
        "digest": "sha256:" + "e" * 64,
        "uri": f"gs://co-gcs-processor/blobs/{'e' * 64}.bin",
        "size_bytes": 64,
        "media_type": "application/vnd.cannobserv.alignment+json",
        "processor_version": "0.54.10+1",
        "spec_fingerprint": "spec1:sha256:" + "b" * 64,
        "spec_schema_version": 1,
    }
    body = _request("stored", output=output, inline=ALIGNMENT)
    with respx.mock:
        respx.get(f"{URL}/{REQUEST}").mock(return_value=httpx.Response(200, json=body))

        out = await client.get_processing_request(REQUEST)

    assert str(out.state) == "stored"
    assert out.output.digest == "sha256:" + "e" * 64
    assert out.output_inline == ALIGNMENT


async def test_get_of_a_missing_one_raises_not_found(client):
    envelope = {"detail": {"kind": "lookup", "message": "not found", "errors": [], "data": None}}
    with respx.mock:
        respx.get(f"{URL}/{REQUEST}").mock(return_value=httpx.Response(404, json=envelope))

        with pytest.raises(NotFound):
            await client.get_processing_request(REQUEST)
