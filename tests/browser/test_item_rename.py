"""#474's in-place rename, by keyboard in real Chromium.

What the HTML tests can't see:

- **Keyboard flow and focus.** Edit opens the input focused; Escape and Cancel
  restore the stored name and return focus to Edit; Save swaps the row, which
  destroys the Save that was pressed, so focus lands on ``#info-item-heading``.
- **The title.** htmx lifts the answer's top-level ``<title>`` into
  ``document.title``: the tab names the new name with no reload.
- **The inline refusal.** A blank save leaves the typed value on screen beside
  the error, stores nothing, and keeps the title.
- **The row's shape** (#583). The Organization row's: the readout spans the
  row with Edit at its right edge, at 1280 px and at #400's 390 px, and the
  page doesn't scroll sideways.
"""

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Page
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem
from tests.browser.conftest import DESKTOP, PHONE, OpenPage

_NAME = "WSLCB - Rules"
_SUFFIX = " - Cannabis Observer"


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """One committed item, deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name=_NAME)
        s.add(item)
        await s.commit()
        iid = item.info_item_id
    try:
        yield str(iid)
    finally:
        async with factory() as s:
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == iid))
            await s.commit()


async def _stored(test_engine, item_id: str) -> str:
    factory = async_sessionmaker(test_engine)
    async with factory() as s:
        return await s.scalar(select(InfoItem.name).where(InfoItem.info_item_id == item_id))


async def _focused_on(page: Page, element_id: str) -> None:
    await page.wait_for_function(
        f"document.activeElement && document.activeElement.id === {element_id!r}"
    )


async def _bound(page: Page) -> None:
    """Wait until htmx has processed the row's form (#485: it binds ~20 ms late)."""
    await page.wait_for_function(
        """() => {
            const f = document.querySelector('#ii-name form');
            return f && f['htmx-internal-data'] && f['htmx-internal-data'].firstInitCompleted;
        }"""
    )


async def _open_editor(page: Page) -> None:
    await page.get_by_role("button", name="Edit name").focus()
    await page.keyboard.press("Enter")
    await _focused_on(page, "ii-name-input")


async def test_rename_by_keyboard_cancel_then_save(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await _bound(page)
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)
    assert await page.title() == _NAME + _SUFFIX

    # Escape: the typed value is dropped, focus back on Edit.
    await _open_editor(page)
    await page.keyboard.press("ControlOrMeta+A")
    await page.keyboard.type("Discarded")
    await page.keyboard.press("Escape")
    await _focused_on(page, "ii-name-edit")
    assert await page.locator("#ii-name-input").input_value() == _NAME

    # Cancel by keyboard: the same.
    await _open_editor(page)
    await page.keyboard.type(" more")
    await page.keyboard.press("Tab")  # Cancel
    await page.keyboard.press("Enter")
    await _focused_on(page, "ii-name-edit")
    assert await page.locator("#ii-name-input").input_value() == _NAME
    assert await _stored(test_engine, item_id) == _NAME

    # Save with Enter: heading, title and focus all move, no reload.
    await _open_editor(page)
    await page.keyboard.press("ControlOrMeta+A")
    await page.keyboard.type("  WSLCB - Board Rules  ")
    await page.keyboard.press("Enter")
    await _focused_on(page, "info-item-heading")

    assert await page.locator("#info-item-heading").inner_text() == "WSLCB - Board Rules"
    assert await page.title() == "WSLCB - Board Rules" + _SUFFIX
    assert navigations == [], "a native submit reloaded the page"
    assert await _stored(test_engine, item_id) == "WSLCB - Board Rules"


async def test_a_blank_save_is_refused_inline(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await _bound(page)

    await _open_editor(page)
    await page.keyboard.press("ControlOrMeta+A")
    await page.keyboard.type("   ")
    await page.keyboard.press("Enter")

    await page.locator("#ii-name-error", has_text="blank").wait_for()
    assert await page.locator("#ii-name-input").is_visible()
    assert await page.locator("#ii-name-input").input_value() == "   "
    assert await page.title() == _NAME + _SUFFIX
    assert await _stored(test_engine, item_id) == _NAME

    # Cancel clears the error with the edit.
    await page.get_by_role("button", name="Cancel").click()
    assert await page.locator("#ii-name-error").inner_text() == ""


@pytest.mark.parametrize("width", [DESKTOP, PHONE])
async def test_the_readout_spans_the_row_with_edit_at_its_right_edge(
    open_page: OpenPage, test_engine, item_id: str, width: int
) -> None:
    """#583: the Organization row's shape - the readout takes the row, Edit sits
    at its right edge, level with it - and the heading carries no control."""
    long_name = "Washington State Liquor and Cannabis Board - " + "Rulemaking " * 12
    factory = async_sessionmaker(test_engine)
    async with factory() as s:
        item = await s.get(InfoItem, item_id)
        item.name = long_name.strip()
        await s.commit()

    page = await open_page(f"/dashboard/info-items/{item_id}", width=width)

    row = await page.locator("#ii-name").bounding_box()
    readout = await page.locator("#ii-name .field-row__readout").bounding_box()
    edit = await page.locator("#ii-name-edit").bounding_box()
    assert row is not None and readout is not None and edit is not None
    # Edit at the far right of the row, beside the readout rather than below it.
    assert abs((edit["x"] + edit["width"]) - (row["x"] + row["width"])) < 2
    assert edit["x"] >= readout["x"] + readout["width"]
    assert edit["y"] < readout["y"] + readout["height"]
    # The readout takes the rest of the row.
    assert readout["width"] > row["width"] - edit["width"] - 40
    header = page.locator(".entity-card__header")
    assert await header.get_by_role("button", name="Edit name").count() == 0
    overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow == 0
