"""Information Item identifiers over the API (archiver#661).

Power Map's identifier pattern, ported: a catalog of identifier types
(``GET``/``POST /identifier-types``), any number of (type, value) pairs per item,
written at create or through ``POST``/``DELETE /info-items/{id}/identifiers``,
and found again by ``GET /info-items?identifier_type=&identifier_value=``.

``co_ulid`` is seeded: one item per value, one value per item, never removed,
26 uppercase Crockford base32 characters (WordPress's own rule, wp#1311).
"""

import pytest
from sqlalchemy import func, select, text

from src.core.models import ChangesOutboxRow

HEADERS = {"X-API-Key": "test-secret-key"}

ULID_A = "01M478GDK3377JY5DJW1AC5TV7"
ULID_B = "01M478GDK3377JY5DJW1AC5TV8"

_SPEC = {
    "schema_version": 1,
    "extraction": {"algorithm": "css", "selector": "body"},
    "fingerprint": {},
}


def _co_ulid(value: str) -> dict:
    return {"type_slug": "co_ulid", "value": value}


async def _create(client, **body) -> dict:
    body.setdefault("name", "Item")
    resp = await client.post("/api/v1/info-items", headers=HEADERS, json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _add_type(client, slug: str, **flags) -> dict:
    body = {
        "slug": slug,
        "display_name": slug.upper(),
        "full_name": f"The {slug} identifier",
        **flags,
    }
    resp = await client.post("/api/v1/identifier-types", headers=HEADERS, json=body)
    assert resp.status_code == 201, resp.text
    return resp.json()


def _ids(resp) -> list[str]:
    return [i["info_item_id"] for i in resp.json()["items"]]


def _codes(resp) -> list[str]:
    return [e.get("code") for e in resp.json()["detail"].get("errors", [])]


# ---------------------------------------------------------------------------
# The catalog
# ---------------------------------------------------------------------------


async def test_the_catalog_is_seeded_with_co_ulid(client):
    resp = await client.get("/api/v1/identifier-types", headers=HEADERS)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert set(body) == {"items", "has_more", "limit", "offset"}
    co = next(t for t in body["items"] if t["slug"] == "co_ulid")
    assert co["entity_type"] == "info_item"
    assert co["one_item_per_value"] is True
    assert co["one_value_per_item"] is True
    assert co["immutable"] is True
    assert co["value_pattern"] == "^[0-9A-HJKMNP-TV-Z]{26}$"
    assert co["display_name"] and co["full_name"]


async def test_the_catalog_lists_by_slug(client):
    await _add_type(client, "zz_test_type")
    await _add_type(client, "aa_test_type")

    resp = await client.get("/api/v1/identifier-types", headers=HEADERS)

    slugs = [t["slug"] for t in resp.json()["items"]]
    assert slugs == sorted(slugs)
    assert {"aa_test_type", "co_ulid", "zz_test_type"} <= set(slugs)


async def test_adding_a_type_defaults_to_a_repeatable_mutable_free_form_one(client):
    created = await _add_type(client, "plain_test_type")

    assert created["entity_type"] == "info_item"
    assert created["one_item_per_value"] is False
    assert created["one_value_per_item"] is False
    assert created["immutable"] is False
    assert created["value_pattern"] is None


async def test_a_taken_slug_is_a_409(client):
    resp = await client.post(
        "/api/v1/identifier-types",
        headers=HEADERS,
        json={"slug": "co_ulid", "display_name": "x", "full_name": "x"},
    )

    assert resp.status_code == 409, resp.text
    assert resp.json()["detail"]["data"] == {"slug": "co_ulid"}


@pytest.mark.parametrize("slug", ["Upper", "1lead", "has-dash", "", "a" * 65])
async def test_a_malformed_slug_is_a_422(client, slug):
    resp = await client.post(
        "/api/v1/identifier-types",
        headers=HEADERS,
        json={"slug": slug, "display_name": "x", "full_name": "x"},
    )

    assert resp.status_code == 422, resp.text


async def test_a_pattern_that_does_not_compile_is_a_422(client):
    resp = await client.post(
        "/api/v1/identifier-types",
        headers=HEADERS,
        json={"slug": "bad_pattern", "display_name": "x", "full_name": "x", "value_pattern": "("},
    )

    assert resp.status_code == 422, resp.text
    assert "/value_pattern" in [e["path"] for e in resp.json()["detail"]["errors"]]


# ---------------------------------------------------------------------------
# Create: identifiers and watch_active
# ---------------------------------------------------------------------------


async def test_create_with_a_co_ulid_answers_with_it(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])

    [ident] = item["identifiers"]
    assert ident["type_slug"] == "co_ulid"
    assert ident["value"] == ULID_A
    assert ident["id"] and ident["type_id"] and ident["created_at"]


async def test_an_item_without_identifiers_has_an_empty_list(client):
    item = await _create(client)

    assert item["identifiers"] == []


async def test_get_and_list_carry_the_identifiers(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])

    got = await client.get(f"/api/v1/info-items/{item['info_item_id']}", headers=HEADERS)
    listed = await client.get(
        "/api/v1/info-items",
        headers=HEADERS,
        params={"identifier_type": "co_ulid", "identifier_value": ULID_A},
    )

    assert [i["value"] for i in got.json()["identifiers"]] == [ULID_A]
    assert [i["value"] for i in listed.json()["items"][0]["identifiers"]] == [ULID_A]


async def test_find_info_items_carries_the_identifiers(client):
    await _create(client, name="Findable identifier item", identifiers=[_co_ulid(ULID_A)])

    resp = await client.get(
        "/api/v1/tools/find-info-items", headers=HEADERS, params={"q": "Findable identifier"}
    )

    assert [i["value"] for i in resp.json()[0]["identifiers"]] == [ULID_A]


async def test_create_refuses_an_unknown_type_and_writes_nothing(client, session):
    before = (await session.execute(text("select count(*) from information.info_items"))).scalar()

    resp = await client.post(
        "/api/v1/info-items",
        headers=HEADERS,
        json={"name": "x", "identifiers": [{"type_slug": "nope", "value": "1"}]},
    )

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["unknown_identifier_type"]
    assert resp.json()["detail"]["errors"][0]["path"] == "/identifiers/0/type_slug"
    after = (await session.execute(text("select count(*) from information.info_items"))).scalar()
    assert after == before


@pytest.mark.parametrize(
    "value", [ULID_A.lower(), ULID_A[:-1], ULID_A + "0", "01M478GDK3377JY5DJW1AC5TVI"]
)
async def test_create_refuses_a_co_ulid_off_the_pattern(client, value):
    resp = await client.post(
        "/api/v1/info-items",
        headers=HEADERS,
        json={"name": "x", "identifiers": [_co_ulid(value)]},
    )

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["identifier_value_invalid"]
    assert resp.json()["detail"]["errors"][0]["path"] == "/identifiers/0/value"


async def test_create_refuses_a_co_ulid_another_item_holds(client):
    holder = await _create(client, identifiers=[_co_ulid(ULID_A)])

    resp = await client.post(
        "/api/v1/info-items",
        headers=HEADERS,
        json={"name": "second", "identifiers": [_co_ulid(ULID_A)]},
    )

    assert resp.status_code == 409, resp.text
    assert _codes(resp) == ["identifier_taken"]
    assert resp.json()["detail"]["data"]["holder_info_item_id"] == holder["info_item_id"]


async def test_create_refuses_two_values_of_a_one_value_type(client):
    resp = await client.post(
        "/api/v1/info-items",
        headers=HEADERS,
        json={"name": "x", "identifiers": [_co_ulid(ULID_A), _co_ulid(ULID_B)]},
    )

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["identifier_conflict"]
    assert resp.json()["detail"]["errors"][0]["path"] == "/identifiers/1"


async def test_create_drops_an_exact_duplicate_pair(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A), _co_ulid(ULID_A)])

    assert [i["value"] for i in item["identifiers"]] == [ULID_A]


async def test_create_takes_several_values_of_a_repeatable_type(client):
    await _add_type(client, "repeat_test_type")

    item = await _create(
        client,
        identifiers=[
            {"type_slug": "repeat_test_type", "value": "b"},
            {"type_slug": "repeat_test_type", "value": "a"},
            _co_ulid(ULID_A),
        ],
    )

    pairs = [(i["type_slug"], i["value"]) for i in item["identifiers"]]
    assert pairs == [("co_ulid", ULID_A), ("repeat_test_type", "a"), ("repeat_test_type", "b")]


async def test_create_paused_announces_inactive_from_the_first_frame(client, session):
    item = await _create(
        client,
        watch_active=False,
        initial_url="https://paused-create.example.com/v",
        initial_source_specs=[_SPEC],
    )

    assert item["watch_active"] is False
    payloads = (
        (
            await session.execute(
                select(ChangesOutboxRow.payload).where(ChangesOutboxRow.topic == "info.registry")
            )
        )
        .scalars()
        .all()
    )
    mine = [p for p in payloads if p["info_item_id"] == item["info_item_id"]]
    assert len(mine) == 1
    assert mine[0]["active"] is False
    assert mine[0]["revoked"] is False


async def test_create_paused_issues_no_watch_check(client, session):
    item = await _create(
        client,
        watch_active=False,
        initial_url="https://paused-create.example.com/w",
        initial_source_specs=[_SPEC],
    )

    checks = (
        await session.execute(
            select(func.count())
            .select_from(ChangesOutboxRow)
            .where(ChangesOutboxRow.topic == "info.watch-check")
        )
    ).scalar()
    rows = (
        await session.execute(
            text("select count(*) from information.watch_check_commands where info_item_id = :i"),
            {"i": item["info_item_id"]},
        )
    ).scalar()
    assert checks == 0
    assert rows == 0


async def test_a_bare_paused_item_announces_inactive_once_bound(client, session):
    item = await _create(client, watch_active=False)
    src = await client.post(
        "/api/v1/info-sources",
        headers=HEADERS,
        json={"url": "https://paused-create.example.com/x", "source_specs": [_SPEC]},
    )
    await client.post(
        f"/api/v1/info-items/{item['info_item_id']}/info-sources",
        headers=HEADERS,
        json={"info_source_id": src.json()["info_source_id"]},
    )

    payloads = (
        (
            await session.execute(
                select(ChangesOutboxRow.payload).where(ChangesOutboxRow.topic == "info.registry")
            )
        )
        .scalars()
        .all()
    )
    [mine] = [p for p in payloads if p["info_item_id"] == item["info_item_id"]]
    assert mine["active"] is False


async def test_create_without_watch_active_keeps_no_opinion(client):
    item = await _create(client)

    assert item["watch_active"] is None


async def test_create_active_true_is_stored(client):
    item = await _create(client, watch_active=True)

    assert item["watch_active"] is True


# ---------------------------------------------------------------------------
# Lookup
# ---------------------------------------------------------------------------


async def test_lookup_finds_the_holder_and_only_it(client):
    holder = await _create(client, identifiers=[_co_ulid(ULID_A)])
    await _create(client, identifiers=[_co_ulid(ULID_B)])
    await _create(client)

    resp = await client.get(
        "/api/v1/info-items",
        headers=HEADERS,
        params={"identifier_type": "co_ulid", "identifier_value": ULID_A},
    )

    assert resp.status_code == 200, resp.text
    assert _ids(resp) == [holder["info_item_id"]]
    assert resp.json()["has_more"] is False


async def test_lookup_of_an_unheld_value_is_an_empty_page(client):
    resp = await client.get(
        "/api/v1/info-items",
        headers=HEADERS,
        params={"identifier_type": "co_ulid", "identifier_value": ULID_B},
    )

    assert resp.status_code == 200, resp.text
    assert resp.json()["items"] == []


async def test_lookup_returns_every_holder_of_a_repeatable_value(client):
    await _add_type(client, "shared_test_type")
    a = await _create(client, identifiers=[{"type_slug": "shared_test_type", "value": "v"}])
    b = await _create(client, identifiers=[{"type_slug": "shared_test_type", "value": "v"}])

    resp = await client.get(
        "/api/v1/info-items",
        headers=HEADERS,
        params={"identifier_type": "shared_test_type", "identifier_value": "v"},
    )

    assert sorted(_ids(resp)) == sorted([a["info_item_id"], b["info_item_id"]])


async def test_lookup_combines_with_archived(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])
    await client.post(f"/api/v1/info-items/{item['info_item_id']}/archive", headers=HEADERS)

    params = {"identifier_type": "co_ulid", "identifier_value": ULID_A}
    archived = await client.get(
        "/api/v1/info-items", headers=HEADERS, params={**params, "archived": "true"}
    )
    live = await client.get(
        "/api/v1/info-items", headers=HEADERS, params={**params, "archived": "false"}
    )

    assert _ids(archived) == [item["info_item_id"]]
    assert _ids(live) == []


@pytest.mark.parametrize(
    "params",
    [{"identifier_type": "co_ulid"}, {"identifier_value": ULID_A}],
)
async def test_lookup_needs_both_parameters(client, params):
    resp = await client.get("/api/v1/info-items", headers=HEADERS, params=params)

    assert resp.status_code == 422, resp.text


async def test_lookup_refuses_an_unknown_type(client):
    resp = await client.get(
        "/api/v1/info-items",
        headers=HEADERS,
        params={"identifier_type": "nope", "identifier_value": "x"},
    )

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["unknown_identifier_type"]
    assert resp.json()["detail"]["errors"][0]["path"] == "/identifier_type"


# ---------------------------------------------------------------------------
# The sub-resource
# ---------------------------------------------------------------------------


def _sub(item_id: str) -> str:
    return f"/api/v1/info-items/{item_id}/identifiers"


async def test_post_adds_an_identifier(client):
    item = await _create(client)

    resp = await client.post(_sub(item["info_item_id"]), headers=HEADERS, json=_co_ulid(ULID_A))

    assert resp.status_code == 201, resp.text
    assert resp.json()["value"] == ULID_A
    got = await client.get(f"/api/v1/info-items/{item['info_item_id']}", headers=HEADERS)
    assert [i["value"] for i in got.json()["identifiers"]] == [ULID_A]


async def test_post_of_a_pair_the_item_holds_is_a_200_with_the_same_row(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])
    [held] = item["identifiers"]

    resp = await client.post(_sub(item["info_item_id"]), headers=HEADERS, json=_co_ulid(ULID_A))

    assert resp.status_code == 200, resp.text
    assert resp.json()["id"] == held["id"]


async def test_post_refuses_a_second_value_of_a_one_value_type(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])

    resp = await client.post(_sub(item["info_item_id"]), headers=HEADERS, json=_co_ulid(ULID_B))

    assert resp.status_code == 409, resp.text
    assert _codes(resp) == ["identifier_conflict"]
    assert resp.json()["detail"]["data"]["existing_value"] == ULID_A


async def test_post_refuses_a_value_another_item_holds(client):
    holder = await _create(client, identifiers=[_co_ulid(ULID_A)])
    item = await _create(client)

    resp = await client.post(_sub(item["info_item_id"]), headers=HEADERS, json=_co_ulid(ULID_A))

    assert resp.status_code == 409, resp.text
    assert _codes(resp) == ["identifier_taken"]
    assert resp.json()["detail"]["data"]["holder_info_item_id"] == holder["info_item_id"]


async def test_post_refuses_an_unknown_type_and_a_bad_value(client):
    item = await _create(client)

    unknown = await client.post(
        _sub(item["info_item_id"]), headers=HEADERS, json={"type_slug": "nope", "value": "x"}
    )
    bad = await client.post(_sub(item["info_item_id"]), headers=HEADERS, json=_co_ulid("abc"))

    assert unknown.status_code == 422
    assert _codes(unknown) == ["unknown_identifier_type"]
    assert unknown.json()["detail"]["errors"][0]["path"] == "/type_slug"
    assert bad.status_code == 422
    assert _codes(bad) == ["identifier_value_invalid"]
    assert bad.json()["detail"]["errors"][0]["path"] == "/value"


async def test_post_on_a_missing_item_is_a_404(client):
    resp = await client.post(
        _sub("01M478GDK3377JY5DJW1AC5TV9"), headers=HEADERS, json=_co_ulid(ULID_A)
    )

    assert resp.status_code == 404, resp.text


@pytest.mark.parametrize("value", ["", " ", "x" * 1025])
async def test_post_refuses_an_empty_or_oversized_value(client, value):
    item = await _create(client)
    await _add_type(client, "free_test_type")

    resp = await client.post(
        _sub(item["info_item_id"]),
        headers=HEADERS,
        json={"type_slug": "free_test_type", "value": value},
    )

    assert resp.status_code == 422, resp.text


async def test_identifiers_announce_nothing(client, session):
    item = await _create(
        client, initial_url="https://ident-quiet.example.com/", initial_source_specs=[_SPEC]
    )
    before = (await session.execute(select(func.count()).select_from(ChangesOutboxRow))).scalar()

    await client.post(_sub(item["info_item_id"]), headers=HEADERS, json=_co_ulid(ULID_A))

    after = (await session.execute(select(func.count()).select_from(ChangesOutboxRow))).scalar()
    assert after == before


async def test_delete_removes_a_mutable_identifier(client):
    await _add_type(client, "removable_test_type")
    item = await _create(client, identifiers=[{"type_slug": "removable_test_type", "value": "v"}])
    [ident] = item["identifiers"]

    resp = await client.delete(f"{_sub(item['info_item_id'])}/{ident['id']}", headers=HEADERS)

    assert resp.status_code == 204, resp.text
    got = await client.get(f"/api/v1/info-items/{item['info_item_id']}", headers=HEADERS)
    assert got.json()["identifiers"] == []


async def test_delete_refuses_an_immutable_identifier(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])
    [ident] = item["identifiers"]

    resp = await client.delete(f"{_sub(item['info_item_id'])}/{ident['id']}", headers=HEADERS)

    assert resp.status_code == 409, resp.text
    assert _codes(resp) == ["identifier_locked"]
    got = await client.get(f"/api/v1/info-items/{item['info_item_id']}", headers=HEADERS)
    assert [i["value"] for i in got.json()["identifiers"]] == [ULID_A]


async def test_delete_of_another_items_identifier_is_a_404(client):
    await _add_type(client, "other_test_type")
    owner = await _create(client, identifiers=[{"type_slug": "other_test_type", "value": "v"}])
    other = await _create(client)
    [ident] = owner["identifiers"]

    resp = await client.delete(f"{_sub(other['info_item_id'])}/{ident['id']}", headers=HEADERS)

    assert resp.status_code == 404, resp.text


async def test_deleting_the_item_frees_its_co_ulid(client):
    item = await _create(client, identifiers=[_co_ulid(ULID_A)])

    gone = await client.delete(f"/api/v1/info-items/{item['info_item_id']}", headers=HEADERS)
    again = await client.post(
        "/api/v1/info-items",
        headers=HEADERS,
        json={"name": "re-registered", "identifiers": [_co_ulid(ULID_A)]},
    )

    assert gone.status_code == 204
    assert again.status_code == 201, again.text


# ---------------------------------------------------------------------------
# A NUL byte (archiver#669, caught once by #650's handler)
# ---------------------------------------------------------------------------

_NUL = "text may not contain a NUL character"
_NUL_REFUSAL = {
    "kind": "body",
    "message": _NUL,
    "errors": [{"path": "", "message": _NUL, "code": "nul_character"}],
}


async def test_a_nul_in_an_added_type_slug_is_a_422(client):
    item = await _create(client)

    resp = await client.post(
        f"/api/v1/info-items/{item['info_item_id']}/identifiers",
        headers=HEADERS,
        json={"type_slug": "co\x00ulid", "value": ULID_A},
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == _NUL_REFUSAL


async def test_a_nul_in_a_free_form_value_is_a_422(client):
    # No pattern to refuse it first: the value reaches the insert.
    await _add_type(client, "wa_bill")
    item = await _create(client)

    resp = await client.post(
        f"/api/v1/info-items/{item['info_item_id']}/identifiers",
        headers=HEADERS,
        json={"type_slug": "wa_bill", "value": "HB\x001001"},
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == _NUL_REFUSAL


async def test_a_nul_in_a_create_s_type_slug_is_a_422(client):
    resp = await client.post(
        "/api/v1/info-items",
        headers=HEADERS,
        json={"name": "Item", "identifiers": [{"type_slug": "co\x00ulid", "value": ULID_A}]},
    )

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == _NUL_REFUSAL


@pytest.mark.parametrize(
    "params",
    [
        {"identifier_type": "co\x00ulid", "identifier_value": ULID_A},
        {"identifier_type": "co_ulid", "identifier_value": "01M4\x00"},
    ],
    ids=["type", "value"],
)
async def test_a_nul_in_the_lookup_is_a_422(client, params):
    resp = await client.get("/api/v1/info-items", headers=HEADERS, params=params)

    assert resp.status_code == 422, resp.text
    assert resp.json()["detail"] == _NUL_REFUSAL


# ---------------------------------------------------------------------------
# The contract
# ---------------------------------------------------------------------------


async def test_openapi_shows_the_lookup_identifiers_and_watch_active(client):
    spec = (await client.get("/openapi.json")).json()

    params = {p["name"] for p in spec["paths"]["/api/v1/info-items"]["get"]["parameters"]}
    create = spec["components"]["schemas"]["InfoItemCreate"]["properties"]
    out = spec["components"]["schemas"]["InfoItemOut"]["properties"]
    assert {"identifier_type", "identifier_value"} <= params
    assert "identifiers" in create
    assert "watch_active" in create
    assert "identifiers" in out
    assert "/api/v1/identifier-types" in spec["paths"]
    assert "/api/v1/info-items/{info_item_id}/identifiers" in spec["paths"]
    assert "/api/v1/info-items/{info_item_id}/identifiers/{identifier_id}" in spec["paths"]
