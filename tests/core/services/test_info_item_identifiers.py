"""The identifier service's race path (archiver#661).

A writer that passes the holder check and then loses the insert to the unique
index (another transaction committed the value in between) must answer as the
check would have: ``identifier_taken`` naming the holder, never a 500. The
race is staged by blinding the pre-check once, so the index is what refuses.
"""

import pytest
from sqlalchemy import select

from src.core.models import IdentifierType, InfoItem
from src.core.services import info_item_identifiers as svc

ULID_A = "01M478GDK3377JY5DJW1AC5TV7"
ULID_B = "01M478GDK3377JY5DJW1AC5TV8"


async def _item(session, name: str) -> InfoItem:
    item = InfoItem(name=name)
    session.add(item)
    await session.flush()
    return item


def _blind_once(monkeypatch, name: str) -> None:
    """Make ``svc.<name>`` answer None on its first call only: the check races."""
    real = getattr(svc, name)
    calls = {"n": 0}

    async def blinded(*args, **kwargs):
        calls["n"] += 1
        return None if calls["n"] == 1 else await real(*args, **kwargs)

    monkeypatch.setattr(svc, name, blinded)


async def test_a_holder_race_lost_at_the_index_is_identifier_taken(session, monkeypatch):
    holder = await _item(session, "holder")
    await svc.add_identifier(session, holder.info_item_id, "co_ulid", ULID_A)
    late = await _item(session, "late")
    _blind_once(monkeypatch, "_holder")

    with pytest.raises(svc.IdentifierTakenError) as e:
        await svc.add_identifier(session, late.info_item_id, "co_ulid", ULID_A)

    assert e.value.holder == holder.info_item_id
    # The savepoint kept the session usable.
    assert (await session.execute(select(IdentifierType.slug).limit(1))).scalar_one()


async def test_a_held_value_race_lost_at_the_index_is_identifier_conflict(session, monkeypatch):
    item = await _item(session, "item")
    await svc.add_identifier(session, item.info_item_id, "co_ulid", ULID_A)
    _blind_once(monkeypatch, "_held_value")

    with pytest.raises(svc.IdentifierConflictError) as e:
        await svc.add_identifier(session, item.info_item_id, "co_ulid", ULID_B)

    assert e.value.existing_value == ULID_A


async def test_a_create_race_lost_at_the_index_keeps_its_index(session, monkeypatch):
    holder = await _item(session, "holder")
    resolved = await svc.resolve_for_create(session, [("co_ulid", ULID_A)])
    await svc.add_identifier(session, holder.info_item_id, "co_ulid", ULID_A)
    late = await _item(session, "late")

    with pytest.raises(svc.IdentifierTakenError) as e:
        await svc.attach_for_create(session, late.info_item_id, resolved)

    assert e.value.index == 0
    assert e.value.holder == holder.info_item_id


async def test_add_type_refuses_a_taken_slug_and_a_bad_pattern(session):
    with pytest.raises(svc.SlugTakenError):
        await svc.add_type(
            session,
            slug="co_ulid",
            display_name="x",
            full_name="x",
            one_item_per_value=False,
            one_value_per_item=False,
            immutable=False,
            value_pattern=None,
        )
    with pytest.raises(svc.PatternInvalidError):
        await svc.add_type(
            session,
            slug="svc_bad_pattern",
            display_name="x",
            full_name="x",
            one_item_per_value=False,
            one_value_per_item=False,
            immutable=False,
            value_pattern="[",
        )


@pytest.mark.asyncio
async def test_all_types_is_the_whole_catalog_by_slug(session):
    """The dashboard's Add form offers every type (archiver#664)."""
    await svc.add_type(
        session,
        slug="aa_first",
        display_name="AA",
        full_name="Sorts first",
        one_item_per_value=False,
        one_value_per_item=False,
        immutable=False,
        value_pattern=None,
    )

    slugs = [t.slug for t in await svc.all_types(session)]

    assert slugs == sorted(slugs)
    assert {"aa_first", "co_ulid"} <= set(slugs)
