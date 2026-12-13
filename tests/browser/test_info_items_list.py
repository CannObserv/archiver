"""The Information Items list's live filters and sortable columns in real Chromium (archiver#649).

What the HTML tests can't see:

- **The filters apply themselves** (#632's pattern, third user). Typing part of
  a title or a source URL, or changing Status, swaps ``#item-results`` in
  place: no page load (``window.__beforeNavigation`` survives), the input keeps
  focus and value, and the URL carries only the filters that are set.
- **Every header sorts.** Its link is a boosted link: the order and
  ``aria-sort`` move, the filters stay, and the next live filter keeps the sort
  through the form's hidden inputs.
- **Back restores** the earlier filter, its table *and* its form values:
  ``historyCacheSize`` is 0, so htmx re-requests the page (``main.js``).
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from playwright.async_api import Page
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem, InfoItemSource, InfoSource, WatchStatus
from tests.browser.conftest import OpenPage, htmx_bound

LIST = "/dashboard/info-items/"
RESULTS = "#item-results"
#: Seeded names share a tag, so a ``q`` on it isolates them from other tests' rows.
TAG = "bt-itm"
ALPHA, BETA, GAMMA = (f"{TAG} {n}" for n in ("alpha", "beta", "gamma"))
_SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}


@pytest.fixture
async def seeded(test_engine) -> AsyncIterator[None]:
    """Alpha watched ok (observed 01:00), beta archived (observed 03:00), gamma never reported.

    Default order (Last Observed, newest first): beta, alpha, gamma. Gamma's URL
    alone carries ``zeta``, and is one long unbroken token, as production's WSL one is.
    """
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    at = lambda h: datetime(2026, 12, 13, h, tzinfo=UTC)  # noqa: E731
    seeds = {
        ALPHA: ("https://alpha.bt-itm.example/a", {}, at(1)),
        BETA: ("https://beta.bt-itm.example/b", {"archived_at": at(0)}, at(3)),
        GAMMA: (
            "https://gamma.bt-itm.example/LegislationService.asmx/"
            "GetPrefiledLegislationZetaByBienniumAndRequestedAgencyAndCommitteeList",
            {},
            None,
        ),
    }
    item_ids, source_ids = [], []
    async with factory() as s:
        for name, (url, kw, observed) in seeds.items():
            item = InfoItem(name=name, **kw)
            source = InfoSource(url=url, source_specs=[_SPEC])
            s.add_all([item, source])
            await s.flush()
            s.add(
                InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
            )
            if observed is not None:
                s.add(
                    WatchStatus(
                        info_item_id=item.info_item_id,
                        applied_generation=0,
                        applied_active=True,
                        health="ok",
                        last_observed_at=observed,
                        occurred_at=observed,
                    )
                )
            item_ids.append(item.info_item_id)
            source_ids.append(source.info_source_id)
        await s.commit()
    try:
        yield
    finally:
        async with factory() as s:
            await s.execute(delete(WatchStatus).where(WatchStatus.info_item_id.in_(item_ids)))
            await s.execute(delete(InfoItemSource).where(InfoItemSource.info_item_id.in_(item_ids)))
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id.in_(item_ids)))
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id.in_(source_ids)))
            await s.commit()


async def _open(open_page: OpenPage, path: str) -> Page:
    page = await open_page(path)
    await htmx_bound(page, "#main-content")
    await page.evaluate("window.__beforeNavigation = true")
    return page


async def _wait_rows(page: Page, expected: list[str]) -> None:
    """Wait until ``#item-results`` lists exactly the seeded ``expected``, in order."""
    await page.wait_for_function(
        """([expected, tag]) => {
            const got = [...document.querySelectorAll('#item-results tbody tr td:first-child a')]
                .map((e) => e.innerText.trim()).filter((t) => t.startsWith(tag));
            return JSON.stringify(got) === JSON.stringify(expected);
        }""",
        arg=[expected, TAG],
    )


async def test_typing_filters_in_place_by_title_or_url(open_page: OpenPage, seeded) -> None:
    page = await _open(open_page, LIST)
    await page.evaluate("document.getElementById('item-announce').__kept = true")
    box = page.get_by_label("Search", exact=True)
    await box.click()
    await box.press_sequentially(TAG.upper(), delay=40)
    await page.wait_for_url(f"**{LIST}?q=BT-ITM")
    await _wait_rows(page, [BETA, ALPHA, GAMMA])

    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"
    assert await box.evaluate("(e) => e === document.activeElement"), "the input lost focus"
    assert await box.input_value() == "BT-ITM"
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 1
    assert await page.evaluate("document.getElementById('item-announce').__kept === true")
    await page.wait_for_function(
        "document.getElementById('item-announce').textContent.trim() === '3 items'"
    )

    # Only gamma's URL says zeta; a pasted, non-canonical URL finds alpha.
    await box.fill("zeta")
    await _wait_rows(page, [GAMMA])
    await box.fill("HTTPS://Alpha.BT-ITM.example/a#top")
    await _wait_rows(page, [ALPHA])
    assert await page.evaluate("window.__beforeNavigation === true")

    await box.fill("")
    await page.wait_for_url(f"**{LIST}")
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 0


async def test_headers_sort_and_a_live_filter_keeps_the_sort(open_page: OpenPage, seeded) -> None:
    page = await _open(open_page, f"{LIST}?q={TAG}")
    sorted_th = page.locator(f"{RESULTS} th[aria-sort]")
    assert await sorted_th.inner_text() == "Last Observed ▼"
    assert await sorted_th.get_attribute("aria-sort") == "descending"
    await _wait_rows(page, [BETA, ALPHA, GAMMA])

    await page.locator(f"{RESULTS} th a", has_text="Name").click()
    await page.wait_for_url(f"**{LIST}?q={TAG}&sort=name&dir=asc")
    await _wait_rows(page, [ALPHA, BETA, GAMMA])
    assert await sorted_th.inner_text() == "Name ▲"
    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"

    await sorted_th.get_by_role("link").click()
    await page.wait_for_url(f"**{LIST}?q={TAG}&sort=name&dir=desc")
    await _wait_rows(page, [GAMMA, BETA, ALPHA])
    assert await sorted_th.get_attribute("aria-sort") == "descending"

    await htmx_bound(page, "#main-content")
    await page.locator("select[name='status']").select_option("ok")
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=ok&sort=name&dir=desc")
    await _wait_rows(page, [ALPHA])

    await page.locator(f"{RESULTS} th a", has_text="Status").click()
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=ok&sort=status&dir=asc")
    assert await sorted_th.inner_text() == "Status ▲"


async def test_a_select_filters_and_back_restores_the_previous_filter(
    open_page: OpenPage, seeded
) -> None:
    page = await _open(open_page, f"{LIST}?q={TAG}")
    status = page.locator("select[name='status']")

    await status.select_option("archived")
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=archived")
    await _wait_rows(page, [BETA])
    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"

    await status.select_option("no_status")
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=no_status")
    await _wait_rows(page, [GAMMA])

    await page.go_back()
    await page.wait_for_url("**status=archived**")
    await _wait_rows(page, [BETA])
    await page.wait_for_function(
        "document.querySelector(\"select[name='status']\").value === 'archived'"
    )


async def test_a_long_url_wraps_so_every_column_fits_a_desktop(open_page: OpenPage, seeded) -> None:
    """One unbroken URL set the Source column's minimum and pushed Last Changed off a
    1280-wide page (#649, seen on 8001): the link breaks anywhere instead."""
    page = await _open(open_page, f"{LIST}?q={TAG}")
    await _wait_rows(page, [BETA, ALPHA, GAMMA])
    widths = await page.evaluate(
        "(() => { const t = document.querySelector('#item-results .table-scroll');"
        " return [t.scrollWidth, t.clientWidth]; })()"
    )
    assert widths[0] <= widths[1], f"the table scrolls sideways at desktop width: {widths}"
