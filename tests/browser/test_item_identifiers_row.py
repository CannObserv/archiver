"""The Overview's Identifiers row, in real Chromium (archiver#664).

What the HTML tests can't see: focus after each swap, a refusal landing beside
the input that still holds the typed value, and the row's fit. A held
``co_ulid`` line is its type, 26 characters of code, Copy and the locked note;
it and the Add form (a select, an input, Add) fit the card at 390 px and 320 px
(#636's lesson).
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import IdentifierType, InfoItem
from src.core.services import info_item_identifiers
from tests.browser.conftest import DESKTOP, NARROW, PHONE, OpenPage, htmx_bound

ULID_A = "01M478GDK3377JY5DJW1AC5TV7"
ULID_B = "01M478GDK3377JY5DJW1AC5TV8"


@pytest.fixture
async def items(test_engine) -> AsyncIterator[dict[str, str]]:
    """Committed items, deleted afterwards (identifiers cascade), and a mutable type.

    ``held`` holds a co_ulid and a WA bill; ``bare`` holds nothing.
    """
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        await info_item_identifiers.add_type(
            s,
            slug="wa_bill_browser",
            display_name="WA bill",
            full_name="Washington bill number",
            one_item_per_value=False,
            one_value_per_item=False,
            immutable=False,
            value_pattern=None,
        )
        held, bare = InfoItem(name="WSLCB - Held"), InfoItem(name="WSLCB - Bare")
        s.add_all([held, bare])
        await s.flush()
        await info_item_identifiers.add_identifier(s, held.info_item_id, "co_ulid", ULID_A)
        await info_item_identifiers.add_identifier(
            s, held.info_item_id, "wa_bill_browser", "HB 1234"
        )
        await s.commit()
        ids = {"held": held.info_item_id, "bare": bare.info_item_id}
    try:
        yield {k: str(v) for k, v in ids.items()}
    finally:
        async with factory() as s:
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id.in_(list(ids.values()))))
            await s.execute(delete(IdentifierType).where(IdentifierType.slug == "wa_bill_browser"))
            await s.commit()


async def _focused_id(page) -> str:
    return await page.evaluate("document.activeElement && document.activeElement.id")


async def test_add_by_keyboard_refusal_then_success(open_page: OpenPage, items) -> None:
    page = await open_page(f"/dashboard/info-items/{items['bare']}")
    await htmx_bound(page, "#ii-identifiers")
    value = page.locator("#ii-identifiers-value")

    # Off the pattern: the refusal lands beside the input, which keeps the value.
    await value.focus()
    await page.keyboard.type(ULID_B.lower())
    await page.keyboard.press("Enter")
    error = page.locator("#ii-identifiers-error")
    await error.get_by_text("not a valid CO ULID").wait_for()
    assert await value.input_value() == ULID_B.lower()

    # Corrected: the row swaps in with the value, focus back in the input.
    await value.fill(ULID_B)
    await page.keyboard.press("Enter")
    await page.locator("#ii-identifiers .identifier-list").get_by_text(ULID_B).wait_for()
    await page.wait_for_function("document.activeElement.id === 'ii-identifiers-value'")
    assert await page.locator("#ii-identifiers-value").input_value() == ""


async def test_remove_by_keyboard_moves_focus_to_the_label(open_page: OpenPage, items) -> None:
    page = await open_page(f"/dashboard/info-items/{items['held']}")
    await htmx_bound(page, "#ii-identifiers")
    row = page.locator("#ii-identifiers")

    # co_ulid offers no ×, only its note; the WA bill's × removes it.
    assert await row.get_by_role("button", name=f"Remove CO ULID {ULID_A}").count() == 0
    await row.get_by_text("Locked: never removed once set").wait_for()
    await row.get_by_role("button", name="Remove WA bill HB 1234").focus()
    await page.keyboard.press("Enter")

    await page.wait_for_function("document.activeElement.id === 'ii-identifiers-heading'")
    assert await row.get_by_text("HB 1234").count() == 0
    assert await row.get_by_text(ULID_A).count() == 1
    assert await _focused_id(page) == "ii-identifiers-heading"


@pytest.mark.parametrize("width", [DESKTOP, PHONE, NARROW])
async def test_the_row_fits_the_card(open_page: OpenPage, items, width: int) -> None:
    page = await open_page(f"/dashboard/info-items/{items['held']}", width=width)
    await htmx_bound(page, "#ii-identifiers")

    card = await page.locator("section[aria-label='Overview'] .entity-card").bounding_box()
    add = (
        await page.locator("#ii-identifiers")
        .get_by_role("button", name="Add", exact=True)
        .bounding_box()
    )
    field = await page.locator("#ii-identifiers-value").bounding_box()
    assert card is not None and add is not None and field is not None

    assert add["x"] + add["width"] <= card["x"] + card["width"]
    # The value input is a usable width, not squeezed to nothing beside the select.
    assert field["width"] >= 120
    overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow == 0
