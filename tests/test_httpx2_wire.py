"""The suite's httpx2 stand-in (archiver#519, #520): see ``tests/httpx2_wire.py``."""

import httpx
import httpx2
import pytest


async def test_an_unrouted_request_fails_the_test_and_never_leaves(httpx2_wire) -> None:
    async with httpx2.AsyncClient() as client:
        with pytest.raises(AssertionError, match="unrouted httpx2 request: GET https://pm.test/x"):
            await client.get("https://pm.test/x")
    assert [str(r.url) for r in httpx2_wire.calls] == ["https://pm.test/x"]


async def test_a_route_answers_every_call_and_records_it(httpx2_wire) -> None:
    route = httpx2_wire.route("GET", "http://n.test/a", httpx2.Response(200, json={"ok": True}))
    async with httpx2.AsyncClient() as client:
        first = await client.get("http://n.test/a", headers={"X-API-Key": "k"})
        second = await client.get("http://n.test/a")
    assert first.json() == second.json() == {"ok": True}
    assert len(route.calls) == 2
    assert route.calls[0].headers["X-API-Key"] == "k"


async def test_a_route_raises_the_httpx2_exception_it_was_given(httpx2_wire) -> None:
    httpx2_wire.route("POST", "http://n.test/a", httpx2.ConnectError("refused"))
    async with httpx2.AsyncClient() as client:
        with pytest.raises(httpx2.ConnectError):
            await client.post("http://n.test/a", json={})


async def test_a_route_can_answer_from_the_request(httpx2_wire) -> None:
    httpx2_wire.route("POST", "http://n.test/a", lambda r: httpx2.Response(201, content=r.content))
    async with httpx2.AsyncClient() as client:
        response = await client.post("http://n.test/a", content=b"echo")
    assert (response.status_code, response.content) == (201, b"echo")


async def test_httpx_and_respx_are_untouched(httpx2_wire, respx_mock) -> None:
    respx_mock.get("https://own.test/").mock(return_value=httpx.Response(204))
    async with httpx.AsyncClient() as client:
        assert (await client.get("https://own.test/")).status_code == 204
    assert httpx2_wire.calls == []


async def test_a_mock_transport_bypasses_the_wire(httpx2_wire) -> None:
    transport = httpx2.MockTransport(lambda r: httpx2.Response(200))
    async with httpx2.AsyncClient(transport=transport) as client:
        assert (await client.get("https://pm.test/x")).status_code == 200
    assert httpx2_wire.calls == []


def test_a_sync_request_is_refused_too(httpx2_wire) -> None:
    """The generated Power Map SDK has sync calls too: they never leave either."""
    with httpx2.Client() as client:
        with pytest.raises(AssertionError, match="unrouted httpx2 request: GET https://pm.test/s"):
            client.get("https://pm.test/s")
    assert [str(r.url) for r in httpx2_wire.calls] == ["https://pm.test/s"]


def test_a_sync_route_answers(httpx2_wire) -> None:
    httpx2_wire.route("GET", "https://pm.test/s", httpx2.Response(204))
    with httpx2.Client() as client:
        assert client.get("https://pm.test/s").status_code == 204
