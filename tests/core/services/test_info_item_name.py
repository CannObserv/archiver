"""Renaming an InfoItem (archiver#474): the name rule and the locked write.

The rule is the API's create limit, read off the column rather than restated:
stripped, then non-blank and at most 200 characters. The write locks the row
``FOR NO KEY UPDATE`` so the old name it reports is the one it replaced, and a
save of the same name writes nothing - no ``updated_at`` bump.
"""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker
from ulid import ULID

from src.api.schemas.info_item import InfoItemCreate
from src.core.models import InfoItem
from src.core.services.info_item_name import (
    MAX_NAME_LENGTH,
    InfoItemNameError,
    InfoItemNotFoundError,
    normalize_name,
    rename_info_item,
)

# --- The rule ---


def test_the_limit_is_the_columns_and_the_api_creates_with_the_same_one():
    assert MAX_NAME_LENGTH == InfoItem.__table__.c.name.type.length == 200
    (max_len,) = [
        m.max_length
        for m in InfoItemCreate.model_fields["name"].metadata
        if getattr(m, "max_length", None)
    ]
    assert max_len == MAX_NAME_LENGTH


def test_a_name_is_stripped():
    assert normalize_name("  WSLCB - Rules  ") == "WSLCB - Rules"


@pytest.mark.parametrize("raw", ["", "   ", "\t\n"])
def test_a_blank_name_is_refused(raw):
    with pytest.raises(InfoItemNameError, match="blank"):
        normalize_name(raw)


@pytest.mark.parametrize("raw", ["a\x00b", "line one\nline two", "tab\there", "bell\x07"])
def test_a_control_character_is_refused(raw):
    """CR 1: Postgres refuses NUL (a 500, not a 422), and a newline or tab breaks
    the heading, title and notice subject. The tag rule's precedent."""
    with pytest.raises(InfoItemNameError, match="control character"):
        normalize_name(raw)


def test_surrounding_whitespace_is_stripped_not_refused():
    assert normalize_name("\n\t Name \r\n") == "Name"


def test_a_name_at_the_limit_is_kept_and_one_over_is_refused():
    assert normalize_name("x" * MAX_NAME_LENGTH) == "x" * MAX_NAME_LENGTH
    # Counted after the strip: surrounding spaces never push a name over.
    assert normalize_name(" " + "x" * MAX_NAME_LENGTH + " ") == "x" * MAX_NAME_LENGTH
    with pytest.raises(InfoItemNameError, match="200"):
        normalize_name("x" * (MAX_NAME_LENGTH + 1))


# --- The write ---


async def _item(session, **values) -> InfoItem:
    item = InfoItem(name="Old name", **values)
    session.add(item)
    await session.flush()
    return item


async def test_a_rename_stores_the_trimmed_name_and_reports_old_and_new(session):
    item = await _item(session)

    rename = await rename_info_item(session, item.info_item_id, "  New name ")

    assert rename is not None
    assert (rename.old_name, rename.new_name) == ("Old name", "New name")
    assert rename.item.name == "New name"
    await session.refresh(item)
    assert item.name == "New name"


async def test_the_same_name_writes_nothing(session):
    stamp = datetime(2026, 1, 1, tzinfo=UTC)
    item = await _item(session, updated_at=stamp)

    rename = await rename_info_item(session, item.info_item_id, " Old name ")

    assert rename is None
    await session.refresh(item)
    assert item.updated_at == stamp


async def test_a_rename_bumps_updated_at(session):
    stamp = datetime(2026, 1, 1, tzinfo=UTC)
    item = await _item(session, updated_at=stamp)

    await rename_info_item(session, item.info_item_id, "New name")

    await session.refresh(item)
    assert item.updated_at > stamp


async def test_an_archived_item_can_be_renamed(session):
    item = await _item(session, archived_at=datetime.now(UTC))

    rename = await rename_info_item(session, item.info_item_id, "New name")

    assert rename is not None and rename.item.name == "New name"


async def test_a_bad_name_is_refused_before_anything_is_read(session):
    item = await _item(session)

    with pytest.raises(InfoItemNameError):
        await rename_info_item(session, item.info_item_id, "   ")

    await session.refresh(item)
    assert item.name == "Old name"


async def test_an_unknown_item_is_not_found(session):
    with pytest.raises(InfoItemNotFoundError):
        await rename_info_item(session, ULID(), "New name")


async def test_two_racing_renames_each_report_the_name_they_replaced(test_engine, committed_rows):
    """The lock: without it both read "Old name", and the second's audit line
    would name a name that was already gone. Last write wins either way."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as setup:
        item = InfoItem(name="Old name")
        setup.add(item)
        await setup.commit()
        item_id = item.info_item_id
        committed_rows.append((InfoItem, item_id))

    first_locked = asyncio.Event()
    olds: dict[str, str] = {}

    async def _rename(name: str, *, hold: bool) -> None:
        async with factory() as s:
            rename = await rename_info_item(s, item_id, name)
            olds[name] = rename.old_name
            if hold:
                first_locked.set()
                await asyncio.sleep(0.2)  # the second rename must wait on the lock
            await s.commit()

    async def _second() -> None:
        await first_locked.wait()
        await _rename("Second", hold=False)

    await asyncio.gather(_rename("First", hold=True), _second())

    assert olds == {"First": "Old name", "Second": "First"}
    async with factory() as check:
        assert (await check.get(InfoItem, item_id)).name == "Second"
