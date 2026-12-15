"""The Overview's Identifiers row (archiver#664).

Each identifier the item holds, by its type's display name, the value verbatim
with Copy; an Add form (a type from the catalog and a value); and × on a value
of a mutable type. ``co_ulid`` is immutable, so its value carries a note in
place of ×. Add and remove go through ``info_item_identifiers``, the service the
API writes through, so a refusal is the API's rule in the dashboard's words: a
422 into the row's inline error, the typed value still on screen.
"""

import pytest
from sqlalchemy import inspect, select

from src.core.models import InfoItem, InfoItemIdentifier
from src.core.services import info_item_identifiers

_HEADERS = {"X-ExeDev-UserID": "ext-ids", "X-ExeDev-Email": "ids@example.com"}

ULID_A = "01M478GDK3377JY5DJW1AC5TV7"
ULID_B = "01M478GDK3377JY5DJW1AC5TV8"


async def _item(session, name: str = "Identifier row") -> InfoItem:
    item = InfoItem(name=name)
    session.add(item)
    await session.flush()
    return item


async def _hold(session, item: InfoItem, slug: str, value: str) -> InfoItemIdentifier:
    row, _ = await info_item_identifiers.add_identifier(session, item.info_item_id, slug, value)
    return row.identifier


async def _mutable_type(session, slug: str = "wa_bill") -> None:
    await info_item_identifiers.add_type(
        session,
        slug=slug,
        display_name="WA bill",
        full_name="Washington bill number",
        one_item_per_value=False,
        one_value_per_item=False,
        immutable=False,
        value_pattern=None,
    )


def _detail(item: InfoItem) -> str:
    return f"/dashboard/info-items/{item.info_item_id}"


def _add(item: InfoItem) -> str:
    return f"/dashboard/info-items/{item.info_item_id}/identifiers"


def _remove(item: InfoItem, identifier_id) -> str:
    return f"/dashboard/info-items/{item.info_item_id}/identifiers/{identifier_id}/remove"


async def _values(session, item: InfoItem) -> list[str]:
    # The identity key, not the attribute: a refusal rolls the shared session
    # back to its savepoint, expiring `item`, and a lazy load here has no greenlet.
    (item_id,) = inspect(item).identity
    return list(
        (
            await session.execute(
                select(InfoItemIdentifier.value)
                .where(InfoItemIdentifier.info_item_id == item_id)
                .order_by(InfoItemIdentifier.value)
            )
        ).scalars()
    )


# ---------------------------------------------------------------------------
# The row on the page
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_overview_shows_the_row_between_organization_and_tags(client, session):
    item = await _item(session)
    await _hold(session, item, "co_ulid", ULID_A)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert r.status_code == 200
    assert 'id="ii-identifiers"' in r.text
    assert "CO ULID" in r.text
    assert ULID_A in r.text
    assert r.text.index('id="ii-org"') < r.text.index('id="ii-identifiers"')
    assert r.text.index('id="ii-identifiers"') < r.text.index('id="ii-tags"')


@pytest.mark.asyncio
async def test_a_value_carries_copy(client, session):
    item = await _item(session)
    await _hold(session, item, "co_ulid", ULID_A)

    r = await client.get(_detail(item), headers=_HEADERS)

    # The shared copyable macro: the value bound as data, never spliced into JS.
    assert f'"v": "{ULID_A}"' in r.text


@pytest.mark.asyncio
async def test_an_item_without_identifiers_says_so(client, session):
    item = await _item(session)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert "No identifiers" in r.text


@pytest.mark.asyncio
async def test_the_add_form_offers_the_catalog_and_targets_the_inline_error(client, session):
    item = await _item(session)
    await _mutable_type(session)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert f'hx-post="{_add(item)}"' in r.text
    assert 'hx-target="#ii-identifiers"' in r.text
    assert 'hx-target-422="#ii-identifiers-error"' in r.text
    assert 'id="ii-identifiers-error"' in r.text
    assert '<option value="co_ulid">CO ULID</option>' in r.text
    assert '<option value="wa_bill">WA bill</option>' in r.text


@pytest.mark.asyncio
async def test_an_immutable_value_has_no_remove_and_says_why(client, session):
    item = await _item(session)
    ident = await _hold(session, item, "co_ulid", ULID_A)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert _remove(item, ident.id) not in r.text
    assert "never removed" in r.text


@pytest.mark.asyncio
async def test_a_mutable_value_has_a_remove_naming_it(client, session):
    item = await _item(session)
    await _mutable_type(session)
    ident = await _hold(session, item, "wa_bill", "HB 1234")

    r = await client.get(_detail(item), headers=_HEADERS)

    assert f'hx-post="{_remove(item, ident.id)}"' in r.text
    assert 'aria-label="Remove WA bill HB 1234"' in r.text


# ---------------------------------------------------------------------------
# Add
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_add_stores_and_answers_with_the_row(client, session):
    item = await _item(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": ULID_A}
    )

    assert r.status_code == 200
    assert 'id="ii-identifiers"' in r.text
    assert ULID_A in r.text
    assert await _values(session, item) == [ULID_A]
    # Focus back in the value input, for the next one.
    assert '"ii-identifiers-value"' in r.text


@pytest.mark.asyncio
async def test_add_keeps_the_chosen_type_selected(client, session):
    # The catalog sorts co_ulid first: a reset select would send the next value
    # of another type against co_ulid's pattern (CR 3).
    item = await _item(session)
    await _mutable_type(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "wa_bill", "value": "HB 1001"}
    )

    assert r.status_code == 200
    assert '<option value="wa_bill" selected>' in r.text
    assert '<option value="co_ulid">' in r.text


@pytest.mark.asyncio
async def test_add_trims_a_pasted_value(client, session):
    item = await _item(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": f"  {ULID_A}\n"}
    )

    assert r.status_code == 200
    assert await _values(session, item) == [ULID_A]


@pytest.mark.asyncio
async def test_adding_a_held_pair_again_changes_nothing(client, session):
    item = await _item(session)
    await _hold(session, item, "co_ulid", ULID_A)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": ULID_A}
    )

    assert r.status_code == 200
    assert await _values(session, item) == [ULID_A]


@pytest.mark.asyncio
async def test_a_blank_value_is_refused(client, session):
    item = await _item(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": "  \x00 "}
    )

    assert r.status_code == 422
    assert 'id="ii-identifiers-error"' in r.text
    assert "No value given" in r.text
    assert await _values(session, item) == []


@pytest.mark.asyncio
async def test_a_value_off_the_pattern_is_refused_with_the_rule(client, session):
    item = await _item(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": ULID_A.lower()}
    )

    assert r.status_code == 422
    assert 'id="ii-identifiers-error"' in r.text
    assert "not a valid CO ULID" in r.text
    assert await _values(session, item) == []


@pytest.mark.asyncio
async def test_a_value_another_item_holds_is_refused_naming_the_holder(client, session):
    holder = await _item(session, "The Holder")
    await _hold(session, holder, "co_ulid", ULID_A)
    item = await _item(session)

    holder_id = holder.info_item_id

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": ULID_A}
    )

    assert r.status_code == 422
    assert f'href="/dashboard/info-items/{holder_id}"' in r.text
    assert "The Holder" in r.text
    assert await _values(session, item) == []


@pytest.mark.asyncio
async def test_a_second_value_of_a_one_value_type_is_refused_naming_the_first(client, session):
    item = await _item(session)
    await _hold(session, item, "co_ulid", ULID_A)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "co_ulid", "value": ULID_B}
    )

    assert r.status_code == 422
    assert ULID_A in r.text
    assert "one value" in r.text
    assert await _values(session, item) == [ULID_A]


@pytest.mark.asyncio
async def test_an_unknown_type_is_refused(client, session):
    item = await _item(session)

    r = await client.post(_add(item), headers=_HEADERS, data={"type_slug": "nope", "value": "x"})

    assert r.status_code == 422
    assert "unknown identifier type" in r.text


@pytest.mark.asyncio
async def test_a_nul_in_the_type_is_refused_not_a_500(client, session):
    # Postgres text refuses NUL: bound as the slug it raised, and the add 500ed (CR 1).
    item = await _item(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "nope\x00", "value": "x"}
    )

    assert r.status_code == 422
    assert "unknown identifier type" in r.text


@pytest.mark.asyncio
async def test_a_value_past_the_column_is_refused(client, session):
    item = await _item(session)
    await _mutable_type(session)

    r = await client.post(
        _add(item), headers=_HEADERS, data={"type_slug": "wa_bill", "value": "x" * 1025}
    )

    assert r.status_code == 422
    assert "1024" in r.text
    assert await _values(session, item) == []


@pytest.mark.asyncio
async def test_add_on_an_unknown_item_is_a_404(client, session):
    r = await client.post(
        "/dashboard/info-items/01M478GDK3377JY5DJW1AC5TV9/identifiers",
        headers=_HEADERS,
        data={"type_slug": "co_ulid", "value": ULID_A},
    )

    assert r.status_code == 404


# ---------------------------------------------------------------------------
# Remove
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_remove_drops_a_mutable_value_and_answers_with_the_row(client, session):
    item = await _item(session)
    await _mutable_type(session)
    ident = await _hold(session, item, "wa_bill", "HB 1234")

    r = await client.post(_remove(item, ident.id), headers=_HEADERS)

    assert r.status_code == 200
    assert 'id="ii-identifiers"' in r.text
    assert "No identifiers" in r.text
    assert await _values(session, item) == []
    # Focus to the row's label: the × that was clicked is gone.
    assert '"ii-identifiers-heading"' in r.text


@pytest.mark.asyncio
async def test_removing_an_immutable_value_is_refused(client, session):
    item = await _item(session)
    ident = await _hold(session, item, "co_ulid", ULID_A)

    r = await client.post(_remove(item, ident.id), headers=_HEADERS)

    assert r.status_code == 422
    assert 'id="ii-identifiers-error"' in r.text
    assert "never removed" in r.text
    assert await _values(session, item) == [ULID_A]


@pytest.mark.asyncio
async def test_removing_one_already_gone_answers_with_the_row(client, session):
    """A stale tab: the identifier went elsewhere first. Nothing changes."""
    item = await _item(session)

    r = await client.post(_remove(item, "01M478GDK3377JY5DJW1AC5TV9"), headers=_HEADERS)

    assert r.status_code == 200
    assert 'id="ii-identifiers"' in r.text


@pytest.mark.asyncio
async def test_removing_an_id_that_is_not_a_ulid_answers_with_the_row(client, session):
    """A mangled post: nothing to find, so nothing changes, as for one already gone."""
    item = await _item(session)

    r = await client.post(_remove(item, "not-a-ulid"), headers=_HEADERS)

    assert r.status_code == 200
    assert 'id="ii-identifiers"' in r.text
