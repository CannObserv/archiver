"""The Domains list's live filters and sortable column in real Chromium (archiver#645).

What the HTML tests can't see:

- **The filters apply themselves** (#632's pattern). Typing in Domain, or
  changing Status, swaps ``#domain-results`` in place: no page load
  (``window.__beforeNavigation`` survives), the input keeps focus and value,
  and the URL carries only the filters that are set. A pasted URL filters on
  its host.
- **The Domain header sorts.** Its link is a boosted link: the order and
  ``aria-sort`` flip, the filters stay, and the next live filter keeps the
  sort through the form's hidden inputs.
- **Back restores** the earlier filter, its table *and* its form values:
  ``historyCacheSize`` is 0, so htmx re-requests the page (``main.js``).
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from playwright.async_api import Page
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models.domain import Domain
from tests.browser.conftest import OpenPage, htmx_bound

LIST = "/dashboard/domains/"
RESULTS = "#domain-results"
#: Seeded names share a tag, so a ``q`` on it isolates them from other tests' rows.
TAG = "bt-dom"
ALPHA, BETA, GAMMA = (f"{p}.{TAG}.example" for p in ("alpha", "beta", "gamma"))


@pytest.fixture
async def seeded(test_engine) -> AsyncIterator[None]:
    """Three domains: alpha and gamma active, beta archived."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        s.add_all(
            [
                Domain(name=ALPHA),
                Domain(name=BETA, archived_at=datetime.now(UTC)),
                Domain(name=GAMMA),
            ]
        )
        await s.commit()
    try:
        yield
    finally:
        async with factory() as s:
            await s.execute(delete(Domain).where(Domain.name.in_([ALPHA, BETA, GAMMA])))
            await s.commit()


async def _open(open_page: OpenPage, path: str) -> Page:
    page = await open_page(path)
    await htmx_bound(page, "#main-content")
    await page.evaluate("window.__beforeNavigation = true")
    return page


async def _wait_rows(page: Page, expected: list[str]) -> None:
    """Wait until ``#domain-results`` lists exactly the seeded ``expected``, in order."""
    await page.wait_for_function(
        """([expected, tag]) => {
            const got = [...document.querySelectorAll('#domain-results tbody a')]
                .map((e) => e.innerText.trim()).filter((t) => t.includes(tag));
            return JSON.stringify(got) === JSON.stringify(expected);
        }""",
        arg=[expected, TAG],
    )


async def test_typing_filters_in_place_and_a_pasted_url_finds_its_host(
    open_page: OpenPage, seeded
) -> None:
    page = await _open(open_page, LIST)
    await page.evaluate("document.getElementById('domain-announce').__kept = true")
    box = page.get_by_label("Domain", exact=True)
    await box.click()
    await box.press_sequentially(TAG.upper(), delay=40)
    await page.wait_for_url(f"**{LIST}?q=BT-DOM")
    await _wait_rows(page, [ALPHA, BETA, GAMMA])

    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"
    assert await box.evaluate("(e) => e === document.activeElement"), "the input lost focus"
    assert await box.input_value() == "BT-DOM"
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 1
    assert await page.evaluate("document.getElementById('domain-announce').__kept === true")
    await page.wait_for_function(
        "document.getElementById('domain-announce').textContent.trim() === '3 domains'"
    )

    await box.fill(f"https://{BETA}/laws?x=1")
    await _wait_rows(page, [BETA])
    assert await page.evaluate("window.__beforeNavigation === true")

    await box.fill("")
    await page.wait_for_url(f"**{LIST}")
    assert await page.locator(f"{RESULTS} a", has_text="Clear filters").count() == 0


async def test_the_header_sorts_and_a_live_filter_keeps_the_sort(
    open_page: OpenPage, seeded
) -> None:
    page = await _open(open_page, f"{LIST}?q={TAG}")
    header = page.locator(f"{RESULTS} th[aria-sort]")
    assert await header.get_attribute("aria-sort") == "ascending"
    await _wait_rows(page, [ALPHA, BETA, GAMMA])

    await header.get_by_role("link").click()
    await page.wait_for_url(f"**{LIST}?q={TAG}&sort=name&dir=desc")
    await _wait_rows(page, [GAMMA, BETA, ALPHA])
    assert await header.get_attribute("aria-sort") == "descending"
    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"

    await htmx_bound(page, "#main-content")
    await page.locator("select[name='status']").select_option("active")
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=active&sort=name&dir=desc")
    await _wait_rows(page, [GAMMA, ALPHA])

    await header.get_by_role("link").click()
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=active")
    await _wait_rows(page, [ALPHA, GAMMA])
    assert await header.get_attribute("aria-sort") == "ascending"


async def test_a_select_filters_and_back_restores_the_previous_filter(
    open_page: OpenPage, seeded
) -> None:
    page = await _open(open_page, f"{LIST}?q={TAG}")
    status = page.locator("select[name='status']")

    await status.select_option("archived")
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=archived")
    await _wait_rows(page, [BETA])
    assert await page.evaluate("window.__beforeNavigation === true"), "the page reloaded"

    await status.select_option("active")
    await page.wait_for_url(f"**{LIST}?q={TAG}&status=active")
    await _wait_rows(page, [ALPHA, GAMMA])

    await page.go_back()
    await page.wait_for_url("**status=archived**")
    await _wait_rows(page, [BETA])
    await page.wait_for_function(
        "document.querySelector(\"select[name='status']\").value === 'archived'"
    )
