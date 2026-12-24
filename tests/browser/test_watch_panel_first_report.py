"""An item registered unwatched, before Watcher's first report, in real Chromium (archiver#613).

The wizard's redirect renders the panel before Watcher's first status frame, so a
unwatched registration landed on ``no_status``. That state had no toggle, and #603's
blocked Check now said to resume. The HTML tests pin the Start watching button, the
poll's 204s and its one swap (``tests/dashboard/test_watcher_section.py``). Here:
the report lands while the page is open, and the panel must reach ``watching``
without a reload and without a toast.
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from playwright.async_api import Page
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem, InfoItemSource, InfoSource, WatchStatus
from src.dashboard.watch_panel import TOGGLE_POLL_SECONDS
from tests.browser.conftest import OpenPage

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]
PANEL = "#watcher-section"
HEADER = f"{PANEL} .watch-panel__header"
#: Three ticks: one to land, two of slack on a loaded runner.
OUTCOME_MS = (TOGGLE_POLL_SECONDS * 3) * 1000
#: After the swap: any toast it fired has time to arrive.
SETTLE_MS = 1_500


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """Registered unwatched just now; Watcher hasn't reported on it."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name="browser-tier registered unwatched", watch_active=False)
        source = InfoSource(url="https://first-report.example.test/page", source_specs=_SPECS)
        s.add_all([item, source])
        await s.flush()
        item.announced_at = datetime.now(UTC)
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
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


async def _record(page: Page) -> list[str]:
    """Collect toasts, and main-frame navigations (a reload would hide the bug)."""
    await page.evaluate(
        """() => {
            window.__flashes = [];
            document.addEventListener("showFlash", (e) => window.__flashes.push(e.detail.body));
        }"""
    )
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)
    return navigations


async def test_resume_is_offered_before_the_first_report(open_page: OpenPage, item_id: str) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(f"{PANEL} .badge--muted", has_text="NO STATUS YET").wait_for()

    resume = page.locator(f"{HEADER} button", has_text="Start watching")
    assert await resume.count() == 1
    assert await resume.is_enabled()


async def test_the_first_report_lands_without_a_reload(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(f"{PANEL} .badge--muted", has_text="NO STATUS YET").wait_for()
    navigations = await _record(page)

    # Watcher's first status frame, seeded: unwatched as announced, never checked.
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO information.watch_status (info_item_id, applied_generation,"
                " applied_active, health, occurred_at)"
                " SELECT info_item_id, announcement_generation, false, 'unknown', now()"
                " FROM information.info_items WHERE info_item_id = :id"
            ),
            {"id": item_id},
        )

    await page.wait_for_function(
        f"!document.querySelector('{PANEL}').innerText.includes('NO STATUS YET')",
        timeout=OUTCOME_MS,
    )
    assert await page.locator(f"{PANEL} .badge--muted", has_text="NOT CHECKED YET").count() == 1
    assert await page.locator(f"{HEADER} button", has_text="Start watching").count() == 1
    assert await page.locator("#watch-report-poll").count() == 0, "the poll outlived the report"
    assert navigations == [], "the panel moved on by reloading the page"
    await page.wait_for_timeout(SETTLE_MS)
    assert await page.evaluate("window.__flashes") == [], "a first report is not a toast"
