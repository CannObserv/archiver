"""#485's Check now, a Watcher header control, by keyboard in real Chromium.

What the HTML tests can't see:

- **Keyboard order and focus.** Check now sits beside Pause, a Tab apart. Its
  section refresh destroys the button, so focus must land on
  ``#watcher-heading``, as Pause's does.
- **The unwinding.** "Check requested" on the click; Health badged pending;
  then, once a reply is seeded (8001 has no Watcher, so the done rung is a row
  written here), the poll's one toast and a section refresh that moves Last
  attempted and Last observed without a reload. That is #485's observation 1.
  The toast is counted once the refresh has settled, so a re-render that toasts
  would show. A *second tick* toasting is not visible here - the refresh
  replaces the control well inside a tick - so the inert terminal body that
  rules it out is pinned by ``tests/dashboard/test_watch_check.py``
  (``test_the_terminal_poll_toasts_refreshes_the_section_and_stops``).
- **The phone width.** At #400's 390 px the in-flow header wraps inside the
  panel, and the page doesn't scroll sideways.

The server runs with check-now on (``tests/browser/server.py``).
"""

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Page
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    WatchCheckCommand,
    WatchStatus,
)
from src.dashboard.watch_check_view import POLL_SECONDS
from tests.browser.conftest import PHONE, OpenPage

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]
HEADER = "#watcher-section .watch-panel__header"
#: Long enough for one poll tick to land, and for a second to show a duplicate.
OUTCOME_MS = (POLL_SECONDS * 3) * 1000
#: After the refresh lands: time for a toast its render fired to arrive.
SETTLE_MS = 1_500


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """One committed, watched item reported healthy two hours ago; deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name="browser-tier check-now")
        source = InfoSource(url="https://check-tier.example.test/page", source_specs=_SPECS)
        s.add_all([item, source])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        await s.flush()
        await s.execute(
            text(
                "INSERT INTO information.watch_status (info_item_id, applied_generation,"
                " applied_active, health, last_attempt_at, last_observed_at, occurred_at)"
                " VALUES (:id, :gen, true, 'ok', now() - interval '2 hours',"
                " now() - interval '2 hours', now() - interval '2 hours')"
            ),
            {"id": str(item.info_item_id), "gen": item.announcement_generation},
        )
        await s.commit()
        iid, sid = item.info_item_id, source.info_source_id
    try:
        yield str(iid)
    finally:
        async with factory() as s:
            await s.execute(
                delete(ChangesOutboxRow).where(
                    ChangesOutboxRow.topic == "info.watch-check",
                    ChangesOutboxRow.payload["info_item_id"].astext == str(iid),
                )
            )
            await s.execute(delete(WatchCheckCommand).where(WatchCheckCommand.info_item_id == iid))
            await s.execute(delete(WatchStatus).where(WatchStatus.info_item_id == iid))
            await s.execute(delete(InfoItemSource).where(InfoItemSource.info_item_id == iid))
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id == sid))
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == iid))
            await s.commit()


async def _record_flashes(page: Page) -> None:
    """Every showFlash body, kept: a success toast auto-dismisses after 6 s."""
    await page.evaluate(
        """() => {
            window.__flashes = [];
            document.addEventListener("showFlash", (e) => window.__flashes.push(e.detail.body));
        }"""
    )


async def _flashes(page: Page, needle: str) -> int:
    return await page.evaluate(f"window.__flashes.filter((b) => b.includes({needle!r})).length")


async def _bound(page: Page) -> None:
    """Wait until htmx has processed the header's forms.

    htmx binds swapped-in content in a settle task, ~20 ms *after* the swap that
    makes the buttons visible. An Enter inside that window submits the form
    natively, reloading the page; CI's runner hit it (PR #570's first run). The
    marker is htmx 2.0.8's own per-element init flag.
    """
    await page.wait_for_function(
        f"""() => [...document.querySelectorAll('{HEADER} form')].every(
            (f) => f['htmx-internal-data'] && f['htmx-internal-data'].firstInitCompleted)"""
    )


async def _focused_on(page: Page, element_id: str) -> None:
    await page.wait_for_function(
        f"document.activeElement && document.activeElement.id === {element_id!r}"
    )


async def test_check_now_by_keyboard_unwinds_through_health_and_one_toast(
    open_page: OpenPage, test_engine, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(f"{HEADER} button", has_text="Pause").wait_for()
    await _bound(page)
    await _record_flashes(page)
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)
    check = page.locator(f"{HEADER} #watch-check button")
    assert "2 hr ago" in await page.locator("#watcher-section").inner_text()

    # Beside Pause, a Tab apart; Enter requests, and focus lands on the heading.
    await page.locator(f"{HEADER} button", has_text="Pause").focus()
    await page.keyboard.press("Tab")
    assert await check.evaluate("(b) => b === document.activeElement")
    await page.keyboard.press("Enter")
    await _focused_on(page, "watcher-heading")
    await page.wait_for_function("window.__flashes.some((b) => b.includes('Check requested'))")
    await page.locator("#watcher-section .badge--info", has_text="Check pending").wait_for()
    assert await check.is_disabled()

    # Watcher's answer, seeded: a full fetch after the request, as its status frame lands it.
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE information.watch_status SET last_full_fetch_at = clock_timestamp(),"
                " last_attempt_at = clock_timestamp(), last_observed_at = clock_timestamp()"
                " WHERE info_item_id = :id"
            ),
            {"id": item_id},
        )

    await page.wait_for_function(
        "window.__flashes.some((b) => b.includes('Check done'))", timeout=OUTCOME_MS
    )
    # The section refreshed: no reload, yet the provenance row moved.
    await page.wait_for_function(
        "!document.querySelector('#watcher-section').innerText.includes('2 hr ago')"
    )
    assert await page.locator("#watcher-section .badge--info").count() == 0
    assert await check.is_enabled()
    # One toast per command: the refresh's own render must not toast again.
    await page.wait_for_timeout(SETTLE_MS)
    assert await _flashes(page, "Check done") == 1
    assert await _flashes(page, "Check requested") == 1
    assert navigations == [], "a native submit reloaded the page"


async def test_the_header_wraps_inside_the_panel_at_phone_width(
    open_page: OpenPage, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}", width=PHONE)
    await page.locator(f"{HEADER} #watch-check button").wait_for()

    panel = await page.locator("#watcher-section").bounding_box()
    for name in ("Pause", "Check now"):
        box = await page.locator(f"{HEADER} button", has_text=name).bounding_box()
        assert box is not None and panel is not None
        assert panel["x"] <= box["x"] and box["x"] + box["width"] <= panel["x"] + panel["width"]
    overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow == 0
