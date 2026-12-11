"""The notification log's live filters and hovered chips in real Chromium (archiver#632).

What the HTML tests can't see:

- **The filters apply themselves.** Typing in Item title, or changing a select,
  swaps ``#log-results`` in place: no page load (``window.__beforeNavigation``
  survives), the focused input keeps focus and value, and the URL carries the
  filters that are set, no blank ones. Back restores the earlier filter, its
  table *and* its form values: ``historyCacheSize`` is 0, so htmx re-requests
  the page (``main.js``).
- **Clear follows the swaps**: it rides inside ``#log-results``.
- **A hovered row keeps its muted chips' edge.** ``tr:hover`` and
  ``.badge--neutral`` once shared ``--color-surface-alt``; only computed styles
  show it, in both themes (as #603's panel pills).
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta

import pytest
from playwright.async_api import Page
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker
from ulid import ULID

from src.core.models import InfoItem, NotificationDispatch, NotificationSubscription
from tests.browser.conftest import PHONE, OpenPage, htmx_bound

LOG = "/dashboard/notifications/log"
RESULTS = "#log-results"
CHANNEL = "01M5APS9R7A0QEDB9522MRA4CT"
ALPHA = "browser-tier log alpha"
BETA = "browser-tier log beta"


@pytest.fixture
async def seeded(test_engine) -> AsyncIterator[None]:
    """Three send rows: alpha sent + failed, beta sent; one subscription."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    at = datetime.now(UTC)
    async with factory() as s:
        alpha, beta = InfoItem(name=ALPHA), InfoItem(name=BETA)
        sub = NotificationSubscription(
            title="browser-tier log", scope="global", events=["watch_error"],
            remote_channel_id=CHANNEL,
        )  # fmt: skip
        s.add_all([alpha, beta, sub])
        await s.flush()
        for i, (item, status) in enumerate([(alpha, "sent"), (alpha, "failed"), (beta, "sent")]):
            event_id = str(ULID())
            s.add(
                NotificationDispatch(
                    event_id=event_id,
                    event_type="watch_error",
                    subscription_id=sub.id,
                    info_item_id=item.info_item_id,
                    remote_channel_id=CHANNEL,
                    occurred_at=at,
                    fact={"event_type": "watch_error"},
                    title=f"browser-tier row {i}",
                    body="body",
                    mode="send",
                    status=status,
                    idempotency_key=event_id,
                    created_at=at + timedelta(seconds=i),
                )
            )
        await s.commit()
        ids, sub_id = [alpha.info_item_id, beta.info_item_id], sub.id
    try:
        yield
    finally:
        async with factory() as s:
            await s.execute(
                delete(NotificationDispatch).where(NotificationDispatch.info_item_id.in_(ids))
            )
            await s.execute(
                delete(NotificationSubscription).where(NotificationSubscription.id == sub_id)
            )
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id.in_(ids)))
            await s.commit()


async def _rows(page: Page) -> list[str]:
    """The row titles in ``#log-results`` that this test seeded."""
    titles = await page.locator(f"{RESULTS} tbody summary").all_inner_texts()
    return sorted(t for t in titles if t.startswith("browser-tier row"))


async def _open_log(open_page: OpenPage, **kw) -> Page:
    page = await open_page(LOG, **kw)
    await htmx_bound(page, "#main-content")
    await page.evaluate("window.__beforeNavigation = true")
    return page


async def _wait_rows(page: Page, expected: list[str]) -> None:
    await page.wait_for_function(
        """(expected) => {
            const got = [...document.querySelectorAll('#log-results tbody summary')]
                .map((e) => e.innerText).filter((t) => t.startsWith('browser-tier row')).sort();
            return JSON.stringify(got) === JSON.stringify(expected);
        }""",
        arg=expected,
    )


async def test_typing_an_item_title_filters_in_place(open_page: OpenPage, seeded) -> None:
    page = await _open_log(open_page)
    assert await _rows(page) == ["browser-tier row 0", "browser-tier row 1", "browser-tier row 2"]
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 0

    await page.evaluate("document.getElementById('log-announce').__kept = true")
    box = page.get_by_label("Item title")
    await box.click()
    await box.press_sequentially("LOG ALPHA", delay=40)
    await page.wait_for_url(f"**{LOG}?item_name=LOG%20ALPHA")
    await _wait_rows(page, ["browser-tier row 0", "browser-tier row 1"])

    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"
    assert await box.evaluate("(e) => e === document.activeElement"), "the input lost focus"
    assert await box.input_value() == "LOG ALPHA"
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 1
    # The count is announced from the region that was there before the swap.
    assert await page.evaluate("document.getElementById('log-announce').__kept === true")
    await page.wait_for_function(
        "document.getElementById('log-announce').textContent.trim() === '2 rows'"
    )

    await box.fill("")
    await page.wait_for_url(f"**{LOG}")
    await _wait_rows(page, ["browser-tier row 0", "browser-tier row 1", "browser-tier row 2"])
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 0
    assert await page.evaluate("window.__beforeNavigation === true")


async def test_a_select_filters_and_back_restores_the_previous_filter(
    open_page: OpenPage, seeded
) -> None:
    page = await _open_log(open_page)
    status = page.locator("select[name='status']")

    await status.select_option("failed")
    await page.wait_for_url(f"**{LOG}?status=failed")
    await _wait_rows(page, ["browser-tier row 1"])
    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"

    await status.select_option("sent")
    await page.wait_for_url(f"**{LOG}?status=sent")
    await _wait_rows(page, ["browser-tier row 0", "browser-tier row 2"])

    await page.go_back()
    await page.wait_for_url("**status=failed**")
    await _wait_rows(page, ["browser-tier row 1"])
    await page.wait_for_function(
        "document.querySelector(\"select[name='status']\").value === 'failed'"
    )


@pytest.mark.parametrize("scheme", ["light", "dark"])
async def test_a_hovered_rows_muted_chip_keeps_its_edge(
    open_page: OpenPage, seeded, scheme: str
) -> None:
    page = await open_page(LOG, color_scheme=scheme)
    row = page.locator(f"{RESULTS} tbody tr", has_text="browser-tier row 0")
    await row.hover()
    chip = row.locator(".badge--neutral")
    style = await chip.evaluate(
        """(e) => {
            const probe = document.createElement('div');
            probe.style.background = 'var(--color-surface)';
            document.body.appendChild(probe);
            const surface = getComputedStyle(probe).backgroundColor;
            probe.remove();
            const s = getComputedStyle(e);
            return {bg: s.backgroundColor, ring: s.boxShadow, surface,
                    row: getComputedStyle(e.closest('tr')).backgroundColor};
        }"""
    )
    assert style["ring"] != "none", f"no ring on the hovered chip ({scheme})"
    assert style["bg"] == style["surface"], f"chip not lifted to the surface ({scheme})"
    assert style["bg"] != style["row"], f"the chip is the hovered row's colour ({scheme})"


async def test_eight_columns_scroll_inside_their_region_on_a_phone(
    open_page: OpenPage, seeded
) -> None:
    page = await open_page(LOG, width=PHONE)
    overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow <= 0, f"the page scrolls sideways by {overflow}px"
    region = page.locator(f"{RESULTS} .table-scroll")
    assert await region.evaluate("(e) => e.scrollWidth > e.clientWidth")
