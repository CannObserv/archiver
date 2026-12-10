"""#629's header wrap in real Chromium: an ``.entity-section__header`` action never overflows.

The header is a ``space-between`` flex row and ``.btn`` is ``white-space: nowrap``.
Before #629 nothing wrapped, so at 320 px the home page's "Register Information
Item" ran 47 px past the header, was clipped by the viewport and overlapped the
``<h1>``. The fix wraps the action below the title; at ``DESKTOP`` every header
still holds its title and action on one row, the action flush right.

Every header that carries an action is covered, the two swapped bus-triage
partials after their own Re-list swap as well as on first load.
"""

import pytest
from playwright.async_api import Page

from tests.browser.conftest import DESKTOP, NARROW, PHONE, OpenPage

#: Between NARROW and PHONE: where the home action first ran past its header.
SMALL = 360

#: Every page whose ``.entity-section__header`` carries an action (#629's scope).
PAGES = [
    "/dashboard/",
    "/dashboard/info-items/",
    "/dashboard/info-sources/",
    "/dashboard/rep-specs/",
    "/dashboard/notifications/",
    "/dashboard/notifications/log",
    "/dashboard/settings/api-keys",
    "/dashboard/bus-triage",
]

#: Sub-pixel layout: a box can end a fraction past an edge it visually meets.
EPSILON = 0.5

_MEASURE = """() => [...document.querySelectorAll('.entity-section__header')]
    .filter((h) => h.querySelector('.btn'))
    .map((h) => {
        const box = (e) => { const r = e.getBoundingClientRect();
            return {left: r.left, right: r.right, top: r.top, bottom: r.bottom}; };
        return {
            title: h.querySelector('.entity-section__title').textContent.trim(),
            header: box(h),
            heading: box(h.querySelector('.entity-section__title')),
            actions: [...h.querySelectorAll('.btn')].map(box),
        };
    })"""


async def _headers(page: Page) -> list[dict]:
    headers = await page.evaluate(_MEASURE)
    assert headers, f"{page.url}: no header carries an action"
    return headers


async def _page_overflow(page: Page) -> int:
    return await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )


def _overlaps(a: dict, b: dict) -> bool:
    return (
        a["left"] < b["right"] - EPSILON
        and b["left"] < a["right"] - EPSILON
        and a["top"] < b["bottom"] - EPSILON
        and b["top"] < a["bottom"] - EPSILON
    )


async def _assert_actions_fit(page: Page) -> None:
    for h in await _headers(page):
        for action in h["actions"]:
            where = f"{page.url} {h['title']!r}: action {action} header {h['header']}"
            assert action["right"] <= h["header"]["right"] + EPSILON, where
            assert action["left"] >= h["header"]["left"] - EPSILON, where
            assert not _overlaps(action, h["heading"]), f"{where} heading {h['heading']}"
    assert await _page_overflow(page) == 0, page.url


async def _relist(page: Page, section_id: str) -> None:
    """Swap ``section_id`` with its own Re-list and wait until htmx has bound the new one."""
    await page.evaluate(f"document.getElementById('{section_id}').dataset.stale = '1'")
    await page.locator(f"#{section_id} .entity-section__header .btn").click()
    await page.wait_for_function(
        """(id) => {
            const s = document.getElementById(id);
            const b = s && !s.dataset.stale && s.querySelector('.entity-section__header .btn');
            return b && b['htmx-internal-data'] && b['htmx-internal-data'].firstInitCompleted;
        }""",
        arg=section_id,
    )


@pytest.mark.parametrize("width", [NARROW, SMALL, PHONE])
@pytest.mark.parametrize("path", PAGES)
async def test_a_header_action_stays_inside_its_header(
    open_page: OpenPage, path: str, width: int
) -> None:
    page = await open_page(path, width=width)
    await _assert_actions_fit(page)


@pytest.mark.parametrize("width", [NARROW, PHONE])
async def test_a_swapped_bus_triage_header_still_fits(open_page: OpenPage, width: int) -> None:
    page = await open_page("/dashboard/bus-triage", width=width)
    ids = await page.evaluate(
        "[...document.querySelectorAll('section.entity-section[id]')].map((s) => s.id)"
    )
    assert "triage-outbox" in ids and len(ids) > 1, ids
    for section_id in ids:
        await _relist(page, section_id)
    await _assert_actions_fit(page)


@pytest.mark.parametrize("path", PAGES)
async def test_desktop_keeps_title_and_action_on_one_row_flush_right(
    open_page: OpenPage, path: str
) -> None:
    page = await open_page(path, width=DESKTOP)
    for h in await _headers(page):
        last = max(h["actions"], key=lambda a: a["right"])
        where = f"{path} {h['title']!r}: {h}"
        assert abs(last["right"] - h["header"]["right"]) <= EPSILON, where
        for action in h["actions"]:
            assert action["top"] < h["heading"]["bottom"], where
            assert action["bottom"] > h["heading"]["top"], where
