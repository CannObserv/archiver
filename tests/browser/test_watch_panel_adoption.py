"""A cadence save that Watcher adopts after the panel refreshed, in real Chromium (archiver#618).

The save's one ``watcherUpdated`` refresh landed 0.1 s before Watcher's report in
production (2026-12-06), and nothing re-read the panel after it, so it held "gen 3
announced · 2 applied, drift" until a reload. The HTML tests pin the poll, its 204s
and its swap (``tests/dashboard/test_watcher_section.py``). Here: the real save,
then Watcher's report lands while the page is open, and the panel must reach ✓
without a reload and without a second toast.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from playwright.async_api import Page
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem, InfoItemSource, InfoSource, WatchStatus
from src.dashboard.watch_panel import TOGGLE_POLL_SECONDS
from tests.browser.conftest import OpenPage, htmx_bound

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]
PANEL = "#watcher-section"
SELECT = f"{PANEL} select[name='interval']"
OTHER = f"{PANEL} input[name='interval_other']"
#: Three ticks: one to land, two of slack on a loaded runner.
OUTCOME_MS = (TOGGLE_POLL_SECONDS * 3) * 1000
#: After the swap: any toast it fired has time to arrive.
SETTLE_MS = 1_500


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """Watched hourly, Watcher in step with it."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(
            name="browser-tier adoption poll",
            watch_active=True,
            watch_spec={"schema_version": 1, "interval": "1h"},
        )
        source = InfoSource(url="https://adoption.example.test/page", source_specs=_SPECS)
        s.add_all([item, source])
        await s.flush()
        item.announcement_generation, item.announced_at = 2, datetime.now(UTC)
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        s.add(
            WatchStatus(
                info_item_id=item.info_item_id,
                applied_generation=2,
                applied_active=True,
                applied_interval="1h",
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


async def _save_45m(page: Page) -> None:
    await page.get_by_role("button", name="Edit cadence").click()
    await page.locator(SELECT).wait_for()
    await htmx_bound(page, PANEL)
    await page.locator(SELECT).select_option("other")
    await page.locator(OTHER).fill("45m")
    await page.locator(PANEL).get_by_role("button", name="Save", exact=True).click()


async def test_watcher_adopting_the_save_lands_without_a_reload(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await _save_45m(page)

    # The save's refresh: announced, Watcher not yet in step.
    drift = page.locator(f"{PANEL} .badge", has_text="drift")
    await drift.wait_for()
    await page.evaluate(
        """() => {
            window.__flashes = [];
            document.addEventListener("showFlash", (e) => window.__flashes.push(e.detail.body));
        }"""
    )
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)

    # Watcher's report, seeded: the new generation and interval applied.
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE information.watch_status ws SET applied_generation ="
                " i.announcement_generation, applied_interval = '45m', occurred_at = now()"
                " FROM information.info_items i"
                " WHERE ws.info_item_id = i.info_item_id AND i.info_item_id = :id"
            ),
            {"id": item_id},
        )

    await drift.wait_for(state="detached", timeout=OUTCOME_MS)
    assert await page.locator("#watch-adoption-poll").count() == 0, "the poll outlived it"
    assert await page.locator(f"{PANEL} .badge", has_text="announced").count() == 0
    assert "~45 min" in await page.locator(PANEL).inner_text()
    assert navigations == [], "the panel moved on by reloading the page"
    await page.wait_for_timeout(SETTLE_MS)
    assert await page.evaluate("window.__flashes") == [], "the save already toasted"
