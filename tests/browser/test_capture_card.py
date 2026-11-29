"""#491's Viewport Capture card: the poll that sees a capture close speaks once.

What the HTML tests can't see:

- **The announcer.** The outcome reaches a screen reader through flash.js's
  ``#flash-announcer-polite``; here each message written into it is counted,
  so a re-render that toasted again, or a second tick, would show as a second
  write. What a reader then *says* is the operator's run (#491).
- **Focus.** The click's swap moves focus to ``#capture-heading``; the polls
  that follow re-render the card around it and must not drop it to ``<body>``.
- **The unwinding.** "Capture requested" on the click, the card pending and
  polling; then, once a reply is seeded (8001 has no Replicator, so the stored
  row is written here), one "Capture stored" toast and a card that stops.

The server runs with capture on (``tests/browser/server.py``).
"""

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Page
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import CaptureCommand, ChangesOutboxRow, InfoSource
from src.dashboard.capture_view import POLL_SECONDS
from tests.browser.conftest import OpenPage

CARD = "#capture-card"
#: Long enough for one poll tick to land, and for a second to show a duplicate.
OUTCOME_MS = (POLL_SECONDS * 3) * 1000
#: After the closing swap: time for a toast its render fired to arrive. A
#: second tick is ruled out directly: the closed card carries no hx-trigger.
SETTLE_MS = 1_500


@pytest.fixture
async def source_id(test_engine) -> AsyncIterator[str]:
    """One committed source, never captured; deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        source = InfoSource(url="https://capture-tier.example.test/page", source_specs=[])
        s.add(source)
        await s.commit()
        sid = source.info_source_id
    try:
        yield str(sid)
    finally:
        async with factory() as s:
            await s.execute(
                delete(ChangesOutboxRow).where(
                    ChangesOutboxRow.topic == "content.capture",
                    ChangesOutboxRow.payload["info_source_id"].astext == str(sid),
                )
            )
            await s.execute(delete(CaptureCommand).where(CaptureCommand.info_source_id == sid))
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id == sid))
            await s.commit()


async def _record(page: Page) -> None:
    """Every toast body, and every message written into the polite announcer."""
    await page.evaluate(
        """() => {
            window.__flashes = [];
            window.__announced = [];
            document.addEventListener("showFlash", (e) => window.__flashes.push(e.detail.body));
            new MutationObserver((records) => records.forEach((r) => r.addedNodes.forEach(
                (n) => window.__announced.push(n.textContent)
            ))).observe(document.getElementById("flash-announcer-polite"), {childList: true});
        }"""
    )


async def _count(page: Page, log: str, needle: str) -> int:
    return await page.evaluate(f"window.{log}.filter((b) => b.includes({needle!r})).length")


async def _bound(page: Page) -> None:
    """Wait until htmx has processed the card's form (see test_watch_check_header)."""
    await page.wait_for_function(
        f"""() => {{
            const f = document.querySelector('{CARD} form');
            return f && f['htmx-internal-data'] && f['htmx-internal-data'].firstInitCompleted;
        }}"""
    )


async def test_a_capture_that_closes_is_announced_once(
    open_page: OpenPage, test_engine, source_id: str
) -> None:
    page = await open_page(f"/dashboard/info-sources/{source_id}")
    button = page.locator(f"{CARD} button", has_text="Capture now")
    await button.wait_for()
    await _bound(page)
    await _record(page)
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)

    await button.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_function("document.activeElement?.id === 'capture-heading'")
    await page.locator(CARD, has_text="Capture pending").wait_for()
    assert await button.is_disabled()
    assert await _count(page, "__announced", "Capture requested") == 1

    # A same-state tick re-renders the card around the focused heading.
    await page.wait_for_timeout((POLL_SECONDS + 1) * 1000)
    assert await page.evaluate("document.activeElement?.id") == "capture-heading"
    assert await _count(page, "__flashes", "Capture") == 1, "a pending tick toasted"

    # Replicator's answer, seeded as its capture_stored fact lands it.
    async with test_engine.begin() as conn:
        await conn.execute(
            text(
                "UPDATE information.capture_commands SET state = 'stored',"
                " closed_at = clock_timestamp(), captured_at = clock_timestamp(),"
                " image_width = 1280, image_height = 4210, size_bytes = 1000,"
                " final_url = url, media_type = 'image/png',"
                " content_fingerprint = repeat('d', 64), blob_uri = 'gs://tier/x.png'"
                " WHERE info_source_id = :id"
            ),
            {"id": source_id},
        )

    await page.wait_for_function(
        "window.__flashes.some((b) => b.includes('Capture stored'))", timeout=OUTCOME_MS
    )
    await page.locator(CARD, has_text="Stored").wait_for()
    assert await button.is_enabled()
    await page.wait_for_timeout(SETTLE_MS)
    assert await _count(page, "__flashes", "Capture stored: 1280×4210 px.") == 1
    assert await _count(page, "__announced", "Capture stored: 1280×4210 px.") == 1
    assert await _count(page, "__announced", "Capture requested") == 1
    assert await page.locator(f"{CARD}[hx-trigger]").count() == 0, "the card still polls"
    assert navigations == [], "a native submit reloaded the page"
