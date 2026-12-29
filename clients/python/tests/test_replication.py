"""Copying an item's current version, through the SDK (archiver#748, SDK 5.32.0)."""

import json

import httpx
import pytest
import respx

from archiver_client import (
    InfoItemRepSpecAssignedOut,
    InfoItemRepSpecDetailOut,
    NotFound,
    ReplicateNowOut,
    ReplicationCommandOut,
    ValidationError,
)

from .conftest import BASE_URL

_TS = "2026-12-29T00:00:00Z"
ITEM = "01HZZ00000000000000000000A"
ASSIGNMENT = "01HZZ00000000000000000000R"
SPEC = "01HZZ00000000000000000000D"
COMMAND = "01HZZ00000000000000000000C"
ASSIGN_URL = f"{BASE_URL}/api/v1/info-items/{ITEM}/rep-spec-assignments"
URL = f"{ASSIGN_URL}/{ASSIGNMENT}"


def _command(state: str = "requested", **values) -> dict:
    return {
        "command_id": COMMAND,
        "state": state,
        "reason": None,
        "detail": None,
        "source_revision_id": "01HZZ00000000000000000000V",
        "captured_at": "2026-11-09T00:00:00Z",
        "destination": "rosters/a.html",
        "public_url": None,
        "issued_at": _TS,
        "closed_at": None,
        **values,
    }


def _assignment(**values) -> dict:
    return {
        "id": ASSIGNMENT,
        "rep_spec_id": SPEC,
        "activated_at": _TS,
        "deactivated_at": None,
        "public_url": None,
        **values,
    }


@pytest.mark.parametrize("status", [202, 200])
async def test_replicate_returns_the_command_new_or_not(client, status):
    with respx.mock:
        route = respx.post(f"{URL}/replicate").mock(
            return_value=httpx.Response(status, json=_command())
        )

        out = await client.replicate_assignment(ITEM, ASSIGNMENT)

    assert json.loads(route.calls.last.request.content) == {"refresh": False}
    assert isinstance(out, ReplicationCommandOut)
    assert (out.command_id, str(out.state)) == (COMMAND, "requested")


async def test_replicate_sends_refresh(client):
    with respx.mock:
        route = respx.post(f"{URL}/replicate").mock(
            return_value=httpx.Response(202, json=_command())
        )

        await client.replicate_assignment(ITEM, ASSIGNMENT, refresh=True)

    assert json.loads(route.calls.last.request.content) == {"refresh": True}


async def test_a_refusal_raises_with_its_code(client):
    envelope = {
        "detail": {
            "kind": "domain",
            "message": "expired",
            "errors": [{"path": "", "message": "expired", "code": "blob_expired_locally"}],
            "data": {"command_id": COMMAND},
        }
    }
    with respx.mock:
        respx.post(f"{URL}/replicate").mock(return_value=httpx.Response(422, json=envelope))

        with pytest.raises(ValidationError) as caught:
            await client.replicate_assignment(ITEM, ASSIGNMENT)

    assert caught.value.errors[0]["code"] == "blob_expired_locally"
    assert caught.value.data == {"command_id": COMMAND}


async def test_get_reads_the_assignment_and_its_latest_command(client):
    body = _assignment(command=_command("complete", public_url="https://pub.example/a"))
    with respx.mock:
        route = respx.get(URL).mock(return_value=httpx.Response(200, json=body))

        out = await client.get_rep_spec_assignment(ITEM, ASSIGNMENT)

    assert not route.calls.last.request.url.params
    assert isinstance(out, InfoItemRepSpecDetailOut)
    assert (out.id, out.command.public_url) == (ASSIGNMENT, "https://pub.example/a")


async def test_get_names_the_command_to_follow(client):
    with respx.mock:
        route = respx.get(URL).mock(
            return_value=httpx.Response(200, json=_assignment(command=None))
        )

        out = await client.get_rep_spec_assignment(ITEM, ASSIGNMENT, command_id=COMMAND)

    assert dict(route.calls.last.request.url.params) == {"command_id": COMMAND}
    assert out.command is None


async def test_get_of_an_unknown_assignment_is_not_found(client):
    envelope = {"detail": {"kind": "lookup", "message": "Assignment not found", "errors": []}}
    with respx.mock:
        respx.get(URL).mock(return_value=httpx.Response(404, json=envelope))

        with pytest.raises(NotFound):
            await client.get_rep_spec_assignment(ITEM, ASSIGNMENT)


async def test_assign_sends_replicate_now_only_when_asked(client):
    with respx.mock:
        route = respx.post(ASSIGN_URL).mock(
            return_value=httpx.Response(201, json=_assignment(replicate_now=None))
        )

        plain = await client.assign_rep_spec(ITEM, SPEC)
        assert json.loads(route.calls.last.request.content) == {"rep_spec_id": SPEC}
        await client.assign_rep_spec(ITEM, SPEC, replicate_now=True)

    assert json.loads(route.calls.last.request.content) == {
        "rep_spec_id": SPEC,
        "replicate_now": True,
    }
    assert isinstance(plain, InfoItemRepSpecAssignedOut)
    assert plain.replicate_now is None


async def test_assign_reports_a_refused_copy_without_raising(client):
    refused = {
        "outcome": "refused",
        "code": "no_revision",
        "message": "not captured yet",
        "command": None,
    }
    with respx.mock:
        respx.post(ASSIGN_URL).mock(
            return_value=httpx.Response(201, json=_assignment(replicate_now=refused))
        )

        out = await client.assign_rep_spec(ITEM, SPEC, replicate_now=True)

    assert out.id == ASSIGNMENT
    assert isinstance(out.replicate_now, ReplicateNowOut)
    assert (str(out.replicate_now.outcome), out.replicate_now.code) == ("refused", "no_revision")
