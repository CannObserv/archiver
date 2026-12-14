"""The Overview's Tags row spans its row, in real Chromium (archiver#652).

What the HTML tests can't see: the add control's width. The row was already
full-bleed; its input was a fixed 18rem. Now the input grows to take the row
beside Add, as Name's input does, and still fits the card at 390 px and 320 px
(#636's lesson: an 18rem control overflowed at 320 px).
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem
from tests.browser.conftest import DESKTOP, NARROW, PHONE, OpenPage, htmx_bound


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """One committed item with two tags, deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name="WSLCB - Tags", tags=["rules", "wslcb"])
        s.add(item)
        await s.commit()
        iid = item.info_item_id
    try:
        yield str(iid)
    finally:
        async with factory() as s:
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == iid))
            await s.commit()


@pytest.mark.parametrize("width", [DESKTOP, PHONE, NARROW])
async def test_the_tag_input_spans_the_row_and_fits_the_card(
    open_page: OpenPage, item_id: str, width: int
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}", width=width)
    await htmx_bound(page, "#ii-tags")

    row = await page.locator("#ii-tags").bounding_box()
    field = await page.locator("#ii-tags-input").bounding_box()
    add = (
        await page.locator("#ii-tags").get_by_role("button", name="Add", exact=True).bounding_box()
    )
    card = await page.locator("section[aria-label='Overview'] .entity-card").bounding_box()
    assert row is not None and field is not None and add is not None and card is not None

    # The input and Add share one line and take the row between them.
    assert add["x"] >= field["x"] + field["width"]
    assert add["y"] < field["y"] + field["height"]
    assert abs((add["x"] + add["width"]) - (row["x"] + row["width"])) < 2
    assert field["width"] > row["width"] * 0.6
    # Both inside the card, and the page doesn't scroll sideways.
    assert add["x"] + add["width"] <= card["x"] + card["width"]
    overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow == 0
