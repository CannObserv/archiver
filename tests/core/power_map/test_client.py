"""The Power Map adapter's status mapping, over a mocked transport (archiver#304).

The transport is ``httpx2.MockTransport``: the SDK runs on httpx2 since
power-map v0.73.0 (#519), and an httpx object inside it breaks on use. Outages
raise httpx2's exceptions, which is what the real transport raises.

The SDK returns a ``Response`` for every documented status and ``None``-parsed
for the rest; turning that into ``Snapshot | NotModified | Merged | Gone`` or a
typed "unavailable" is the adapter's whole job. CI never calls live Power Map.
"""

import json
from datetime import UTC, datetime

import httpx2
import pytest

from src.core.power_map import (
    DEFAULT_BASE_URL,
    Gone,
    Merged,
    NotModified,
    OrgHit,
    PowerMapClient,
    PowerMapUnavailableError,
    Snapshot,
    power_map_from_env,
)
from src.core.power_map import client as client_module

ORG_ID = "01JPM00000000000000000000A"
WINNER_ID = "01JPM00000000000000000000B"


def _org_body(**overrides) -> dict:
    body = {
        "id": ORG_ID,
        "lifespan": {"start": None, "end": None},
        "active": True,
        "created_at": "2026-01-01T00:00:00Z",
        "updated_at": "2026-09-30T12:00:00Z",
        "name": "Washington State Liquor and Cannabis Board",
        "acronym": "WSLCB",
        "slug": "wslcb",
        "archived_at": None,
        "succeeded_by": None,
        # Required since power-map v0.81.0 / v0.84.0 (#519): from_dict pops them.
        "org_kind_slug": None,
        "org_kind_source": None,
        "parent_ownership": "none",
    }
    body.update(overrides)
    return body


def _client(handler) -> PowerMapClient:
    return PowerMapClient("https://pm.test", "k3y", transport=httpx2.MockTransport(handler))


async def test_200_is_a_snapshot_carrying_the_etag():
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["path"] = request.url.path
        seen["key"] = request.headers.get("x-api-key")
        seen["auth"] = request.headers.get("authorization")
        return httpx2.Response(200, json=_org_body(), headers={"ETag": '"v7"'})

    result = await _client(handler).get_org(ORG_ID)

    assert isinstance(result, Snapshot)
    org = result.org
    assert org.pm_org_id == ORG_ID
    assert org.name == "Washington State Liquor and Cannabis Board"
    assert org.acronym == "WSLCB"
    assert org.active is True
    assert org.archived_at is None
    assert org.succeeded_by is None
    assert org.pm_updated_at == datetime(2026, 9, 30, 12, tzinfo=UTC)
    assert org.etag == '"v7"'
    # connect(): X-API-Key, never the generated default's Bearer header.
    assert seen == {"path": f"/api/v1/orgs/{ORG_ID}", "key": "k3y", "auth": None}


async def test_200_without_acronym_or_etag_maps_to_none():
    def handler(request):
        return httpx2.Response(200, json=_org_body(acronym=None))

    result = await _client(handler).get_org(ORG_ID)

    assert isinstance(result, Snapshot)
    assert result.org.acronym is None
    assert result.org.etag is None


async def test_a_conditional_get_sends_if_none_match_and_304_is_not_modified():
    seen: dict = {}

    def handler(request):
        seen["inm"] = request.headers.get("if-none-match")
        return httpx2.Response(304)

    result = await _client(handler).get_org(ORG_ID, etag='"v7"')

    assert isinstance(result, NotModified)
    assert seen["inm"] == '"v7"'


async def test_410_with_merged_into_is_merged():
    def handler(request):
        body = {
            "id": ORG_ID,
            "entity_type": "organization",
            "deleted_at": "2026-10-01T00:00:00Z",
            "merged_into": WINNER_ID,
        }
        return httpx2.Response(410, json=body)

    result = await _client(handler).get_org(ORG_ID)

    assert result == Merged(winner=WINNER_ID)


async def test_410_with_null_merged_into_is_gone():
    def handler(request):
        body = {
            "id": ORG_ID,
            "entity_type": "organization",
            "deleted_at": "2026-10-01T00:00:00Z",
            "merged_into": None,
        }
        return httpx2.Response(410, json=body)

    assert isinstance(await _client(handler).get_org(ORG_ID), Gone)


async def test_404_is_gone():
    def handler(request):
        return httpx2.Response(404, json={"detail": "not found"})

    assert isinstance(await _client(handler).get_org(ORG_ID), Gone)


async def test_429_is_unavailable_and_carries_retry_after():
    def handler(request):
        return httpx2.Response(429, json={"detail": "slow down"}, headers={"Retry-After": "7"})

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert exc.value.retry_after == 7.0
    assert "429" in exc.value.reason


@pytest.mark.parametrize("status", [500, 502, 503])
async def test_5xx_is_unavailable(status):
    def handler(request):
        return httpx2.Response(status, text="upstream sad")

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert str(status) in exc.value.reason
    assert exc.value.retry_after is None


@pytest.mark.parametrize("status", [401, 403])
async def test_a_rejected_key_is_unavailable(status):
    def handler(request):
        return httpx2.Response(status, json={"detail": "no"})

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert "API key" in exc.value.reason


async def test_a_timeout_is_unavailable():
    def handler(request):
        raise httpx2.ReadTimeout("slow", request=request)

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert "timed out" in exc.value.reason


async def test_a_connection_error_is_unavailable():
    def handler(request):
        raise httpx2.ConnectError("refused", request=request)

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert exc.value.reason == "transport error (ConnectError)"


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (httpx2.ConnectError("refused"), "transport error (ConnectError)"),
        (httpx2.ReadTimeout("slow"), "request timed out"),
    ],
)
async def test_a_search_outage_is_unavailable(error, reason):
    def handler(request):
        raise error

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).search_orgs("liquor")

    assert exc.value.reason == reason


async def test_a_body_missing_a_field_power_map_requires_is_unavailable():
    """v0.84.0 made ``parent_ownership`` required: a server behind the pin is unreadable."""
    body = _org_body()
    del body["parent_ownership"]

    def handler(request):
        return httpx2.Response(200, json=body)

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert exc.value.reason == "unreadable response (KeyError)"


async def test_the_timeout_reaches_the_request():
    seen: dict = {}

    def handler(request):
        seen.update(request.extensions["timeout"])
        return httpx2.Response(404, json={"detail": "not found"})

    await _client(handler).get_org(ORG_ID)

    assert seen == {"connect": 5.0, "read": 5.0, "write": 5.0, "pool": 5.0}


async def test_a_200_that_is_not_an_org_is_unavailable():
    def handler(request):
        return httpx2.Response(200, text="<html>proxy login</html>")

    with pytest.raises(PowerMapUnavailableError):
        await _client(handler).get_org(ORG_ID)


async def test_search_orgs_returns_plain_hits_excluding_archived():
    seen: dict = {}

    def handler(request):
        seen["params"] = dict(request.url.params)
        body = {
            "data": [
                {
                    "id": ORG_ID,
                    "lifespan": {"start": None, "end": None},
                    "name": "Washington State Liquor and Cannabis Board",
                    "acronym": "WSLCB",
                    # Required since power-map v0.81.0 (#519).
                    "org_kind_slug": "regulator",
                    "org_kind_source": "manual",
                },
                {
                    "id": WINNER_ID,
                    "lifespan": {"start": None, "end": None},
                    "name": None,
                    "org_kind_slug": None,
                    "org_kind_source": None,
                },
            ],
            "meta": {"limit": 10, "offset": 0, "count": 2, "has_more": False},
        }
        return httpx2.Response(200, json=body)

    hits = await _client(handler).search_orgs("liquor", limit=10)

    assert hits == [
        OrgHit(
            pm_org_id=ORG_ID,
            name="Washington State Liquor and Cannabis Board",
            acronym="WSLCB",
            archived_at=None,
            succeeded_by=None,
        ),
        OrgHit(pm_org_id=WINNER_ID, name=None, acronym=None, archived_at=None, succeeded_by=None),
    ]
    assert seen["params"]["q"] == "liquor"
    assert seen["params"]["limit"] == "10"
    assert seen["params"]["include_archived"] == "false"


async def test_search_orgs_429_is_unavailable():
    def handler(request):
        return httpx2.Response(429, json={"detail": "slow down"})

    with pytest.raises(PowerMapUnavailableError):
        await _client(handler).search_orgs("liquor")


def test_from_env_is_dormant_without_a_key(monkeypatch):
    monkeypatch.delenv("ARCHIVER_POWER_MAP_API_KEY", raising=False)
    assert power_map_from_env() is None
    monkeypatch.setenv("ARCHIVER_POWER_MAP_API_KEY", "  ")
    assert power_map_from_env() is None
    monkeypatch.delenv("ARCHIVER_POWER_MAP_API_KEY")
    monkeypatch.setenv("ARCHIVER_POWER_MAP_BASE_URL", "https://pm.test")
    assert power_map_from_env() is None


def test_from_env_defaults_the_base_url(monkeypatch):
    monkeypatch.setenv("ARCHIVER_POWER_MAP_API_KEY", "k3y")
    monkeypatch.delenv("ARCHIVER_POWER_MAP_BASE_URL", raising=False)
    client = power_map_from_env()
    assert client is not None
    assert client.base_url == DEFAULT_BASE_URL == "https://power-map.exe.xyz"


def test_from_env_honours_a_base_url_override(monkeypatch):
    monkeypatch.setenv("ARCHIVER_POWER_MAP_API_KEY", "k3y")
    monkeypatch.setenv("ARCHIVER_POWER_MAP_BASE_URL", "https://pm.test/")
    client = power_map_from_env()
    assert client is not None
    assert client.base_url == "https://pm.test"


@pytest.mark.parametrize("value", ["nan", "inf", "-5", "Wed, 21 Oct 2026 07:28:00 GMT"])
async def test_a_malformed_retry_after_is_dropped(value):
    """CR 4: the route rounds retry_after into a header; nan/inf would 500 it."""

    def handler(request):
        return httpx2.Response(429, json={"detail": "slow"}, headers={"Retry-After": value})

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).get_org(ORG_ID)

    assert exc.value.retry_after is None


# ---------------------------------------------------------------------------
# batch_get_orgs (archiver#332): one POST for up to 100 orgs
# ---------------------------------------------------------------------------

GONE_ID = "01JPM00000000000000000000G"
NOT_FOUND_ID = "01JPM00000000000000000000N"
SAME_ID = "01JPM00000000000000000000S"


def _ok(pm_org_id: str = ORG_ID, etag: str = '"v7"') -> dict:
    return {"outcome": "ok", "id": pm_org_id, "etag": etag, "org": _org_body(id=pm_org_id)}


def _batch(*results: dict) -> httpx2.Response:
    return httpx2.Response(200, json={"results": list(results)})


class _Warnings:
    def __init__(self) -> None:
        self.records: list[tuple[str, dict]] = []

    def __call__(self, message, *args, extra=None, **kwargs) -> None:
        self.records.append((message, extra or {}))


@pytest.fixture
def client_warnings(monkeypatch) -> _Warnings:
    spy = _Warnings()
    monkeypatch.setattr(client_module.logger, "warning", spy)
    return spy


async def test_batch_maps_each_outcome_as_get_org_would():
    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["method"] = request.method
        seen["path"] = request.url.path
        seen["key"] = request.headers.get("x-api-key")
        seen["body"] = json.loads(request.content)
        return _batch(
            _ok(),
            {"outcome": "not_modified", "id": SAME_ID, "etag": '"s1"'},
            {
                "outcome": "merged",
                "id": WINNER_ID,
                "merged_into": ORG_ID,
                "deleted_at": "2026-10-01T00:00:00Z",
            },
            {"outcome": "gone", "id": GONE_ID, "deleted_at": "2026-10-01T00:00:00Z"},
            {"outcome": "not_found", "id": NOT_FOUND_ID},
        )

    results = await _client(handler).batch_get_orgs(
        {ORG_ID: None, SAME_ID: '"s1"', WINNER_ID: '"w0"', GONE_ID: None, NOT_FOUND_ID: None}
    )

    assert seen == {
        "method": "POST",
        "path": "/api/v1/orgs/batch-get",
        "key": "k3y",
        "body": {
            "ids": [ORG_ID, SAME_ID, WINNER_ID, GONE_ID, NOT_FOUND_ID],
            "etags": {SAME_ID: '"s1"', WINNER_ID: '"w0"'},
        },
    }
    snapshot = results[ORG_ID]
    assert isinstance(snapshot, Snapshot)
    assert snapshot.org.pm_org_id == ORG_ID
    assert snapshot.org.name == "Washington State Liquor and Cannabis Board"
    assert snapshot.org.pm_updated_at == datetime(2026, 9, 30, 12, tzinfo=UTC)
    # The ETag rides in the body, not a header.
    assert snapshot.org.etag == '"v7"'
    assert results[SAME_ID] == NotModified()
    assert results[WINNER_ID] == Merged(winner=ORG_ID)
    assert results[GONE_ID] == Gone()
    assert results[NOT_FOUND_ID] == Gone()
    assert list(results) == [ORG_ID, SAME_ID, WINNER_ID, GONE_ID, NOT_FOUND_ID]


async def test_batch_without_etags_sends_none():
    seen: dict = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return _batch(_ok())

    await _client(handler).batch_get_orgs({ORG_ID: None})

    assert seen["body"] == {"ids": [ORG_ID]}


@pytest.mark.parametrize("count", [0, 101])
async def test_batch_refuses_a_chunk_power_map_would_422(count):
    """1-100 ids is the caller's job to keep (it chunks); a wrong size never reaches the wire."""

    def handler(request):  # pragma: no cover - must not be called
        raise AssertionError("sent")

    ids = {f"01JPM{n:021d}": None for n in range(count)}
    with pytest.raises(ValueError, match="1-100"):
        await _client(handler).batch_get_orgs(ids)


async def test_batch_429_is_unavailable_and_carries_retry_after():
    def handler(request):
        return httpx2.Response(429, json={"detail": "slow down"}, headers={"Retry-After": "7"})

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).batch_get_orgs({ORG_ID: None})

    assert (exc.value.reason, exc.value.retry_after) == ("rate limited (HTTP 429)", 7.0)


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (401, "Power Map rejected archiver's API key (HTTP 401)"),
        (403, "Power Map rejected archiver's API key (HTTP 403)"),
        (422, "unexpected HTTP 422"),
        (500, "unexpected HTTP 500"),
        (503, "unexpected HTTP 503"),
    ],
)
async def test_batch_status_failures_are_unavailable(status, reason):
    def handler(request):
        if status == 422:
            return httpx2.Response(422, json={"detail": [{"loc": ["body"], "msg": "x"}]})
        return httpx2.Response(status, json={"detail": "no"})

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).batch_get_orgs({ORG_ID: None})

    assert (exc.value.reason, exc.value.retry_after) == (reason, None)


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (httpx2.ConnectError("refused"), "transport error (ConnectError)"),
        (httpx2.ReadTimeout("slow"), "request timed out"),
    ],
)
async def test_batch_transport_failures_are_unavailable(error, reason):
    def handler(request):
        raise error

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).batch_get_orgs({ORG_ID: None})

    assert exc.value.reason == reason


async def test_batch_an_unknown_outcome_fails_the_whole_call():
    """A new outcome is a breaking change (power-map#654); the SDK fails the whole
    response on it. Every org in the call is unanswered - loud, writes nothing, no crash."""

    def handler(request):
        return _batch(_ok(), {"outcome": "quarantined", "id": SAME_ID})

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).batch_get_orgs({ORG_ID: None, SAME_ID: None})

    assert exc.value.reason == "unreadable response (ValueError)"


async def test_batch_an_ok_missing_a_required_field_fails_the_whole_call():
    """A pin ahead of Power Map's build: the SDK falls through every variant to
    not_found's const check, so one unreadable org fails the call (#519's constraint)."""
    bad = _ok(SAME_ID)
    del bad["org"]["parent_ownership"]

    def handler(request):
        return _batch(_ok(), bad)

    with pytest.raises(PowerMapUnavailableError) as exc:
        await _client(handler).batch_get_orgs({ORG_ID: None, SAME_ID: None})

    assert exc.value.reason == "unreadable response (ValueError)"


async def test_batch_a_200_that_is_not_a_batch_is_unavailable():
    def handler(request):
        return httpx2.Response(200, text="<html>proxy login</html>")

    with pytest.raises(PowerMapUnavailableError):
        await _client(handler).batch_get_orgs({ORG_ID: None})


async def test_batch_an_asked_id_with_no_result_is_left_out(client_warnings):
    """Don't trust the count: the caller reads an absent id as no answer."""

    def handler(request):
        return _batch(_ok())

    results = await _client(handler).batch_get_orgs({ORG_ID: None, SAME_ID: None})

    assert list(results) == [ORG_ID]
    ((message, extra),) = client_warnings.records
    assert message == "Power Map batch response left out asked orgs"
    assert extra == {"pm_org_ids": [SAME_ID]}


async def test_batch_a_result_for_an_id_not_asked_is_dropped(client_warnings):
    def handler(request):
        return _batch(_ok(), _ok(WINNER_ID))

    results = await _client(handler).batch_get_orgs({ORG_ID: None})

    assert list(results) == [ORG_ID]
    ((message, extra),) = client_warnings.records
    assert message == "Power Map batch response answered orgs not asked"
    assert extra == {"pm_org_ids": [WINNER_ID]}


async def test_batch_a_repeated_result_keeps_the_first(client_warnings):
    def handler(request):
        return _batch(_ok(etag='"first"'), _ok(etag='"second"'))

    results = await _client(handler).batch_get_orgs({ORG_ID: None})

    snapshot = results[ORG_ID]
    assert isinstance(snapshot, Snapshot)
    assert snapshot.org.etag == '"first"'
