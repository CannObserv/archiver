"""The cadence editor's Other… field in real Chromium (archiver#614).

HTML tests pin the markup and the parser (``tests/dashboard/test_watcher_section.py``,
``tests/dashboard/test_cadence.py``); vitest pins the listener in happy-dom. Here:
that keyboard arrowing onto Other… reveals the field without taking focus from
the select (WCAG 3.2.2 - a closed select fires ``change`` per arrow key), that a
typed interval saves, that Cancel puts the field back, and that a refusal toasts.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from playwright.async_api import Page
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem, InfoItemSource, InfoSource, WatchStatus
from tests.browser.conftest import OpenPage, htmx_bound

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]
PANEL = "#watcher-section"
SELECT = f"{PANEL} select[name='interval']"
OTHER = f"{PANEL} input[name='interval_other']"


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """Watched hourly, Watcher reporting it applied."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(
            name="browser-tier cadence other",
            watch_active=True,
            watch_spec={"schema_version": 1, "interval": "1h"},
        )
        source = InfoSource(url="https://cadence-other.example.test/page", source_specs=_SPECS)
        s.add_all([item, source])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        s.add(
            WatchStatus(
                info_item_id=item.info_item_id,
                applied_generation=item.announcement_generation,
                applied_active=True,
                health="ok",
                occurred_at=datetime.now(UTC),
            )
        )
        await s.commit()
        iid, sid = item.info_item_id, source.info_source_id
    try:
        yield str(iid)
    finally:
        async with factory() as s:
            await s.execute(delete(WatchStatus).where(WatchStatus.info_item_id == iid))
            await s.execute(delete(InfoItemSource).where(InfoItemSource.info_item_id == iid))
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id == sid))
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == iid))
            await s.commit()


async def _stored_interval(test_engine, item_id: str) -> str | None:
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        spec = (
            await s.execute(select(InfoItem.watch_spec).where(InfoItem.info_item_id == item_id))
        ).scalar_one()
    return spec.get("interval")


async def _edit(open_page: OpenPage, item_id: str) -> Page:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.get_by_role("button", name="Edit cadence").click()
    await page.locator(SELECT).wait_for()
    await htmx_bound(page, PANEL)
    return page


async def _arrow_to_other(page: Page) -> None:
    """From Hourly: 6h, 1d, 7d, then Other… - each arrow a `change` in Chromium."""
    await page.locator(SELECT).focus()
    for _ in range(4):
        await page.keyboard.press("ArrowDown")
    assert await page.locator(SELECT).input_value() == "other"


async def test_arrowing_onto_other_reveals_the_field_and_keeps_focus(
    open_page: OpenPage, item_id: str
) -> None:
    page = await _edit(open_page, item_id)
    assert not await page.locator(OTHER).is_visible()

    await _arrow_to_other(page)

    assert await page.locator(OTHER).is_visible()
    assert await page.evaluate("document.activeElement.name") == "interval"
    await page.keyboard.press("Tab")
    assert await page.evaluate("document.activeElement.name") == "interval_other"


async def test_a_typed_interval_saves(open_page: OpenPage, test_engine, item_id: str) -> None:
    page = await _edit(open_page, item_id)
    await _arrow_to_other(page)
    await page.locator(OTHER).fill("45m")
    await page.locator(PANEL).get_by_role("button", name="Save", exact=True).click()

    await page.locator(f"{PANEL} .field-row__readout", has_text="~45 min").wait_for()
    assert await _stored_interval(test_engine, item_id) == "45m"


async def test_cancel_puts_the_field_back(open_page: OpenPage, item_id: str) -> None:
    page = await _edit(open_page, item_id)
    await _arrow_to_other(page)
    await page.locator(OTHER).fill("2h")
    await page.locator(PANEL).get_by_role("button", name="Cancel", exact=True).click()
    await page.get_by_role("button", name="Edit cadence").click()

    assert await page.locator(SELECT).input_value() == "1h"
    assert await page.locator(OTHER).input_value() == ""
    assert not await page.locator(OTHER).is_visible()


async def test_under_a_minute_toasts_and_writes_nothing(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await _edit(open_page, item_id)
    await _arrow_to_other(page)
    await page.locator(OTHER).fill("30s")
    await page.locator(PANEL).get_by_role("button", name="Save", exact=True).click()

    await page.get_by_text("Watcher checks at most once a minute").first.wait_for()
    assert await _stored_interval(test_engine, item_id) == "1h"
