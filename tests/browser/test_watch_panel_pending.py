"""The Watcher panel's paused item in real Chromium (archiver#603, #604).

What the HTML tests can't see:

- **A muted pill on the panel** (#603). ``.badge--muted`` and ``.watch-panel``
  once shared ``--color-surface-alt``, so Paused and Resume pending read as bare
  grey text. Only computed styles show it, in both themes.
- **Resume pending clearing by itself** (#604). The poll's 204s and its one
  swap are pinned by ``tests/dashboard/test_watcher_section.py``; here, Watcher's
  applied state is seeded and the badge must go without a reload, with one
  toast, as the swapped-in live region may not be announced.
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
#: Three ticks: one to land, two of slack on a loaded runner.
OUTCOME_MS = (TOGGLE_POLL_SECONDS * 3) * 1000
#: After the swap: a toast it fired, and any second one, has time to arrive.
SETTLE_MS = 1_500


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """A resume announced just now; Watcher still reports the item paused, unchecked."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name="browser-tier resume pending", watch_active=True)
        source = InfoSource(url="https://pending-tier.example.test/page", source_specs=_SPECS)
        s.add_all([item, source])
        await s.flush()
        item.announced_at = datetime.now(UTC)
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        await s.flush()
        await s.execute(
            text(
                "INSERT INTO information.watch_status (info_item_id, applied_generation,"
                " applied_active, health, occurred_at)"
                " VALUES (:id, :gen, false, 'unknown', now())"
            ),
            {"id": str(item.info_item_id), "gen": item.announcement_generation},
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


async def _background(page: Page, selector: str) -> str:
    return await page.locator(selector).first.evaluate("(e) => getComputedStyle(e).backgroundColor")


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_muted_badge_stands_out_from_the_panel(
    open_page: OpenPage, item_id: str, scheme: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}", color_scheme=scheme)
    await page.locator(f"{PANEL} .badge--muted", has_text="Paused").wait_for()

    panel = await _background(page, PANEL)
    for label in ("NOT CHECKED YET", "Paused", "Resume pending"):
        badge = page.locator(f"{PANEL} .badge--muted", has_text=label)
        background = await badge.evaluate("(e) => getComputedStyle(e).backgroundColor")
        assert background != panel, f"{label!r} is the panel's own colour ({scheme})"


async def test_resume_pending_clears_without_a_reload(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(f"{PANEL} .badge--muted", has_text="Resume pending").wait_for()
    await page.evaluate(
        """() => {
            window.__flashes = [];
            document.addEventListener("showFlash", (e) => window.__flashes.push(e.detail.body));
        }"""
    )
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)

    # Watcher's status frame, seeded: the resume applied, the item checked.
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE information.watch_status SET applied_active = true, health = 'ok',"
                " last_attempt_at = now(), last_observed_at = now() WHERE info_item_id = :id"
            ),
            {"id": item_id},
        )

    await page.wait_for_function(
        f"!document.querySelector('{PANEL}').innerText.includes('Resume pending')",
        timeout=OUTCOME_MS,
    )
    assert await page.locator(f"{PANEL} .badge--muted", has_text="Paused").count() == 0
    assert await page.locator(f"{PANEL} .watch-panel__header button", has_text="Pause").count() == 1
    assert await page.locator("#watch-toggle-poll").count() == 0, "the poll outlived the pending"
    assert navigations == [], "the badge cleared by reloading the page"
    # The landing is announced once, by the poll's own answer (HTMX.md).
    await page.wait_for_timeout(SETTLE_MS)
    flashes = await page.evaluate("window.__flashes")
    assert flashes == ["Watcher resumed this item."]


async def test_check_nows_block_reason_sits_beside_it(open_page: OpenPage, item_id: str) -> None:
    """#603: the reason reads as the disabled button's label, on its line, to its left."""
    page = await open_page(f"/dashboard/info-items/{item_id}")
    button = page.locator("#watch-check button")
    await button.wait_for()
    assert await button.is_disabled()

    b = await button.bounding_box()
    r = await page.locator("#watch-check-blocked").bounding_box()
    assert b is not None and r is not None
    assert r["x"] + r["width"] <= b["x"], "the reason should sit left of the button"
    middle = r["y"] + r["height"] / 2
    assert b["y"] <= middle <= b["y"] + b["height"], "the reason should share the button's line"


async def test_an_open_editor_holds_the_poll_until_it_closes(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    """CR 2: the landing swaps the whole section, editors included. A tick waits
    while either editor is open, so an unsaved choice isn't discarded under the
    operator; Cancel lets the next tick land it."""
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(f"{PANEL} .badge--muted", has_text="Resume pending").wait_for()
    await page.get_by_role("button", name="Edit cadence").click()
    select = page.locator(f"{PANEL} select[name='interval']")
    await select.wait_for()
    await select.select_option("1h")

    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE information.watch_status SET applied_active = true, health = 'ok'"
                " WHERE info_item_id = :id"
            ),
            {"id": item_id},
        )

    await page.wait_for_timeout(OUTCOME_MS)
    assert await select.is_visible(), "the poll swapped the open editor away"
    assert await select.input_value() == "1h"

    await select.locator("xpath=ancestor::form").get_by_role("button", name="Cancel").click()
    await page.wait_for_function(
        f"!document.querySelector('{PANEL}').innerText.includes('Resume pending')",
        timeout=OUTCOME_MS,
    )
