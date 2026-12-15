"""The identifier tables' database rules (archiver#661).

The type's two "one-…" flags are copied onto each identifier row and pinned to
the type by a composite FK, so two partial unique indexes can enforce them:
a partial index cannot read another table. These tests reach the database,
because the rules live there and a service bug must not be able to skip them.
"""

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from src.core.models import IdentifierType, InfoItem, InfoItemIdentifier

ULID_A = "01M478GDK3377JY5DJW1AC5TV7"
ULID_B = "01M478GDK3377JY5DJW1AC5TV8"


async def _co_ulid(session) -> IdentifierType:
    return (
        await session.execute(select(IdentifierType).where(IdentifierType.slug == "co_ulid"))
    ).scalar_one()


async def _item(session, name: str = "Item") -> InfoItem:
    item = InfoItem(name=name)
    session.add(item)
    await session.flush()
    return item


def _ident(item: InfoItem, t: IdentifierType, value: str) -> InfoItemIdentifier:
    return InfoItemIdentifier(
        info_item_id=item.info_item_id,
        type_id=t.id,
        value=value,
        one_item_per_value=t.one_item_per_value,
        one_value_per_item=t.one_value_per_item,
    )


async def _plain_type(session, slug: str, **flags) -> IdentifierType:
    t = IdentifierType(slug=slug, display_name=slug, full_name=slug, **flags)
    session.add(t)
    await session.flush()
    return t


async def test_the_migration_seeds_co_ulid(session):
    t = await _co_ulid(session)

    assert t.entity_type == "info_item"
    assert (t.one_item_per_value, t.one_value_per_item, t.immutable) == (True, True, True)
    assert t.value_pattern == "^[0-9A-HJKMNP-TV-Z]{26}$"


async def test_a_one_item_type_refuses_a_second_holder(session):
    t = await _co_ulid(session)
    a, b = await _item(session, "a"), await _item(session, "b")
    session.add(_ident(a, t, ULID_A))
    await session.flush()

    session.add(_ident(b, t, ULID_A))
    with pytest.raises(IntegrityError, match="uq_info_item_identifiers_one_item_per_value"):
        await session.flush()


async def test_a_one_value_type_refuses_a_second_value_on_one_item(session):
    t = await _co_ulid(session)
    a = await _item(session)
    session.add(_ident(a, t, ULID_A))
    await session.flush()

    session.add(_ident(a, t, ULID_B))
    with pytest.raises(IntegrityError, match="uq_info_item_identifiers_one_value_per_item"):
        await session.flush()


async def test_a_repeatable_type_shares_a_value_across_items(session):
    t = await _plain_type(session, "db_shared_type")
    a, b = await _item(session, "a"), await _item(session, "b")

    session.add_all([_ident(a, t, "v"), _ident(b, t, "v"), _ident(a, t, "w")])
    await session.flush()


async def test_an_item_never_holds_one_pair_twice(session):
    t = await _plain_type(session, "db_pair_type")
    a = await _item(session)
    session.add(_ident(a, t, "v"))
    await session.flush()

    session.add(_ident(a, t, "v"))
    with pytest.raises(IntegrityError, match="uq_info_item_identifiers_item_type_value"):
        await session.flush()


async def test_a_row_cannot_disown_its_types_flags(session):
    t = await _co_ulid(session)
    a = await _item(session)
    row = _ident(a, t, ULID_A)
    row.one_item_per_value = False

    session.add(row)
    with pytest.raises(IntegrityError, match="fk_info_item_identifiers_type_flags"):
        await session.flush()


async def test_deleting_the_item_deletes_its_identifiers(session):
    t = await _co_ulid(session)
    a = await _item(session)
    session.add(_ident(a, t, ULID_A))
    await session.flush()

    await session.delete(a)
    await session.flush()
    session.expunge_all()

    left = (
        await session.execute(select(InfoItemIdentifier).where(InfoItemIdentifier.value == ULID_A))
    ).all()
    assert left == []


async def test_a_type_in_use_cannot_be_deleted(session):
    t = await _plain_type(session, "db_in_use_type")
    a = await _item(session)
    session.add(_ident(a, t, "v"))
    await session.flush()

    await session.delete(t)
    with pytest.raises(IntegrityError):
        await session.flush()


@pytest.mark.parametrize("slug", ["Upper", "1lead", "has-dash"])
async def test_the_slug_check_refuses_a_malformed_slug(session, slug):
    session.add(IdentifierType(slug=slug, display_name="x", full_name="x"))
    with pytest.raises(IntegrityError, match="ck_identifier_types_slug"):
        await session.flush()


async def test_the_entity_type_check_admits_only_info_item(session):
    session.add(
        IdentifierType(slug="db_other_entity", display_name="x", full_name="x", entity_type="org")
    )
    with pytest.raises(IntegrityError, match="ck_identifier_types_entity_type"):
        await session.flush()
