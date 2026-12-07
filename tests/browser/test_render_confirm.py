"""#379's Fetch Mode card by keyboard in real Chromium: warn, Cancel, warn again, Confirm.

What only a browser shows (found on 8001): the warning's focus script ran during
the swap, before htmx bound the swapped Confirm form in settle. An Enter on
Confirm in that window submitted the form natively - a second, plain POST, then
a 303 that reloaded the page and dropped focus to ``<body>``. The fix moves focus
to Confirm at ``htmx:afterSettle``. This drives the keys with no pause at all,
the case that showed it, and requires every POST to be htmx's and no reload.

Save is the exception (#606): Cancel's swap focuses the heading at once, before
htmx binds the Save form it brings, and a test that keys Save in that window
submits it natively. No operator types that fast, so the test waits for the
binding there; Confirm, the case under test, gets no such wait.
"""

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Page, Request
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoSource
from tests.browser.conftest import OpenPage, htmx_bound

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]


async def _flip_and_save_by_keyboard(page) -> None:
    """Pick the other mode, then Tab past the three wait fields (archiver#615) to Save."""
    await page.locator("#render-mode").focus()
    await page.keyboard.press("ArrowDown")
    for _ in range(4):  # wait kind, selector, seconds, Save
        await page.keyboard.press("Tab")
    await _focused_on(page, "render-save")
    await page.keyboard.press("Enter")


@pytest.fixture
async def source_id(test_engine) -> AsyncIterator[str]:
    """One committed http source, deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        source = InfoSource(url="https://render-tier.example.test/spa", source_specs=_SPECS)
        s.add(source)
        await s.commit()
        sid = source.info_source_id
    try:
        yield str(sid)
    finally:
        async with factory() as s:
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id == sid))
            await s.commit()


async def _focused_on(page: Page, element_id: str) -> None:
    await page.wait_for_function(
        f"document.activeElement && document.activeElement.id === {element_id!r}"
    )


async def test_the_flip_works_by_keyboard_with_htmx_handling_every_post(
    open_page: OpenPage, test_engine, source_id: str
) -> None:
    page = await open_page(f"/dashboard/info-sources/{source_id}")
    posts: list[Request] = []
    page.on("request", lambda r: posts.append(r) if r.method == "POST" else None)
    navigations: list[str] = []
    page.on("framenavigated", lambda f: navigations.append(f.url) if f == page.main_frame else None)

    # Save a change: the warning comes back, focus on Confirm.
    await htmx_bound(page, "#render-card")
    await _flip_and_save_by_keyboard(page)
    await _focused_on(page, "render-confirm")

    # Cancel by keyboard: the card re-reads, focus on the heading, nothing stored.
    await page.keyboard.press("Tab")
    await page.keyboard.press("Enter")
    await _focused_on(page, "render-heading")
    assert await page.locator("#render-card [role=alert]").count() == 0

    # Warn again, then Confirm the instant it has focus.
    await htmx_bound(page, "#render-card")
    await _flip_and_save_by_keyboard(page)
    await _focused_on(page, "render-confirm")
    await page.keyboard.press("Enter")
    await _focused_on(page, "render-heading")
    await page.wait_for_load_state("networkidle")

    assert "Rendered in a browser" in await page.locator("#render-card").inner_text()
    assert navigations == [], "a native submit reloaded the page"
    assert len(posts) == 3
    for request in posts:
        assert (await request.all_headers()).get("hx-request") == "true"
    factory = async_sessionmaker(test_engine)
    async with factory() as s:
        stored = await s.scalar(
            select(InfoSource.render).where(InfoSource.info_source_id == source_id)
        )
    assert stored == "browser"
