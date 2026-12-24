"""#502's capture block on InfoItem detail: static, and reachable by keyboard.

What the HTML tests can't see:

- **No poll.** The block renders a pending capture with no ``hx-trigger``, but
  only a browser shows that nothing on the page asks the server for the
  capture again. The source card is the one that polls (HTMX.md § Blocks that
  share a section), so a tab with both pages open toasts once.
- **Keyboard.** Tab from section 2's last control lands on the block's link to
  the source, and Enter opens the source's Viewport Capture card.

Not here: the ``.capture-image`` region. This tier's server binds no capture
reader, so a stored capture shows the "No image" note on both pages; the
region's one tab stop is held by the HTML tests and the operator's production
check (#502).
"""

from collections.abc import AsyncIterator

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker
from ulid import ULID

from src.core.models import CaptureCommand, InfoItem, InfoItemSource, InfoSource
from src.dashboard.capture_view import POLL_SECONDS
from tests.browser.conftest import OpenPage

BLOCK = "#ii-capture"


@pytest.fixture
async def item_id(test_engine) -> AsyncIterator[str]:
    """One item bound to a source whose latest capture is pending; deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name="Capture block tier")
        source = InfoSource(url="https://item-capture-tier.example.test/page", source_specs=[])
        s.add_all([item, source])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        s.add(
            CaptureCommand(
                command_id=str(ULID()),
                info_source_id=source.info_source_id,
                url=source.url,
                viewport_width=1280,
                viewport_height=800,
                full_page=True,
                state="requested",
            )
        )
        await s.commit()
        iid, sid = item.info_item_id, source.info_source_id
    try:
        yield str(iid)
    finally:
        async with factory() as s:
            await s.execute(delete(CaptureCommand).where(CaptureCommand.info_source_id == sid))
            await s.execute(delete(InfoItemSource).where(InfoItemSource.info_item_id == iid))
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == iid))
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id == sid))
            await s.commit()


async def test_a_pending_capture_is_shown_without_polling(
    open_page: OpenPage, item_id: str
) -> None:
    capture_requests: list[str] = []
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(BLOCK, has_text="Capture pending").wait_for()
    page.on("request", lambda r: capture_requests.append(r.url) if "capture" in r.url else None)

    # Two of the source card's poll intervals, and a tick to spare.
    await page.wait_for_timeout((POLL_SECONDS * 2 + 1) * 1000)
    assert capture_requests == [], "the item page asked for the capture again"
    assert await page.locator(f"{BLOCK} [hx-trigger], {BLOCK}[hx-trigger]").count() == 0


async def test_tab_reaches_the_source_link_and_enter_opens_the_card(
    open_page: OpenPage, item_id: str
) -> None:
    page = await open_page(f"/dashboard/info-items/{item_id}")
    await page.locator(BLOCK).wait_for()
    # Section 2's last control; the swap panel after it is hidden, so out of the order.
    await page.get_by_role("button", name="Swap Primary").focus()
    # The Retrieval block comes first (archiver#714): its one link here is to Media,
    # for a source that is not extracted.
    await page.keyboard.press("Tab")
    href = await page.evaluate("document.activeElement.getAttribute('href')")
    assert href == "#media", "Tab from Swap Primary did not land in the retrieval block"
    await page.keyboard.press("Tab")
    focused = await page.evaluate("document.activeElement.closest('#ii-capture') !== null")
    assert focused, "Tab from the retrieval block did not land in the capture block"
    href = await page.evaluate("document.activeElement.getAttribute('href')")
    assert href.endswith("#capture-card")

    await page.keyboard.press("Enter")
    await page.wait_for_url("**/dashboard/info-sources/**")
    await page.locator("#capture-card", has_text="Capture pending").wait_for()
