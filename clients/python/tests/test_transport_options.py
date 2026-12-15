"""``ArchiverClient(headers=, httpx_args=)``: the off-VM caller's hooks (archiver#665, SDK 5.25.0).

An off-VM caller (the CLI) reaches Archiver through the exe.dev proxy with an
``X-Exedev-Authorization`` header and mounts its own async transport. Neither may
displace ``X-API-Key``, and ``repr`` never shows a header value.
"""

from __future__ import annotations

import httpx
import pytest

from archiver_client import ArchiverClient
from archiver_client.tools import validate_rep_spec

BASE_URL = "http://archiver.test"
API_KEY = "co_secretkey"
TOKEN_HEADER = "X-Exedev-Authorization"
TOKEN = "Bearer exe0.payload.signature"
_EMPTY_PAGE = {"items": [], "has_more": False, "limit": 100, "offset": 0}


class _Recorder(httpx.AsyncBaseTransport):
    """A caller-mounted transport: records each request, answers from a fixed body."""

    def __init__(self, body: dict) -> None:
        self.requests: list[httpx.Request] = []
        self._body = body

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json=self._body)


def _client(transport: httpx.AsyncBaseTransport, **kwargs) -> ArchiverClient:
    return ArchiverClient(
        base_url=BASE_URL, api_key=API_KEY, httpx_args={"transport": transport}, **kwargs
    )


async def test_headers_and_transport_reach_the_request_beside_the_api_key():
    recorder = _Recorder(_EMPTY_PAGE)
    async with _client(recorder, headers={TOKEN_HEADER: TOKEN}) as client:
        page = await client.list_identifier_types()

    assert page.items == []
    (request,) = recorder.requests
    assert request.url == f"{BASE_URL}/api/v1/identifier-types"
    assert request.headers[TOKEN_HEADER] == TOKEN
    assert request.headers.get_list("X-API-Key") == [API_KEY]


async def test_the_tools_path_carries_them_too():
    recorder = _Recorder({"valid": True, "errors": []})
    async with _client(recorder, headers={TOKEN_HEADER: TOKEN}) as client:
        result = await validate_rep_spec(client, document={})

    assert result.valid is True
    (request,) = recorder.requests
    assert request.headers[TOKEN_HEADER] == TOKEN
    assert request.headers.get_list("X-API-Key") == [API_KEY]


async def test_without_either_the_client_is_unchanged():
    recorder = _Recorder(_EMPTY_PAGE)
    async with _client(recorder) as client:
        await client.list_identifier_types()

    (request,) = recorder.requests
    assert TOKEN_HEADER not in request.headers
    assert request.headers.get_list("X-API-Key") == [API_KEY]


@pytest.mark.parametrize("name", ["X-API-Key", "x-api-key", "X-Api-Key"])
def test_a_header_named_x_api_key_is_refused_in_any_case(name):
    with pytest.raises(ValueError, match="X-API-Key"):
        ArchiverClient(base_url=BASE_URL, api_key=API_KEY, headers={name: "other"})


@pytest.mark.parametrize(
    "key", ["base_url", "cookies", "headers", "timeout", "verify", "follow_redirects"]
)
def test_an_httpx_arg_the_client_already_sets_is_refused(key):
    with pytest.raises(ValueError, match=key):
        ArchiverClient(base_url=BASE_URL, api_key=API_KEY, httpx_args={key: None})


async def test_the_callers_mappings_are_copied_not_mutated():
    headers = {TOKEN_HEADER: TOKEN}
    httpx_args = {"transport": _Recorder(_EMPTY_PAGE)}
    async with ArchiverClient(
        base_url=BASE_URL, api_key=API_KEY, headers=headers, httpx_args=httpx_args
    ) as client:
        await client.list_identifier_types()

    assert headers == {TOKEN_HEADER: TOKEN}
    assert list(httpx_args) == ["transport"]


def test_repr_shows_no_header_value():
    client = ArchiverClient(base_url=BASE_URL, api_key=API_KEY, headers={TOKEN_HEADER: TOKEN})

    text = repr(client)

    assert "exe0" not in text
    assert "payload" not in text
    assert API_KEY not in text
