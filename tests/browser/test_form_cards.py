"""#636: what sits in a ``.filter-card`` fits the card at every width.

``.filter-card`` is a wrapping flex *row*, built for filter bars. A whole
multi-field form inside one is a single flex item, and a flex item will not
shrink below its min-content width - here the nowrap "Create Replication
Specification" row. At 320 px the rep-spec form ran 92 px past its card (22 px
at 390), the source form 53 px and the notification form 41 px: every input,
textarea and button was clipped at the card's right edge. The page itself never
scrolled sideways, so #629's page-overflow check could not see it.
"""

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Page
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem, InfoItemSource, InfoSource
from tests.browser.conftest import DESKTOP, NARROW, PHONE, OpenPage

#: Every form in a ``.filter-card`` a GET reaches. ``info_items/new.html`` uses
#: the same classes but renders only as the legacy POST's 422 (GET redirects to
#: the register wizard), so the legacy-wizard test below reaches it by POST.
PAGES = [
    "/dashboard/rep-specs/new",
    "/dashboard/info-sources/new",
    "/dashboard/notifications/new",
]

#: Every ``.filter-card`` page, filter bars included: the notification log's
#: fixed-width Item title field ran 34 px past its card at 320 px.
CARD_PAGES = [
    *PAGES,
    "/dashboard/notifications/log",
    "/dashboard/info-items/",
    "/dashboard/info-sources/",
    "/dashboard/rep-specs/",
    "/dashboard/source-revisions/",
]

#: Sub-pixel layout: a box can end a fraction past an edge it visually meets.
EPSILON = 0.5

_PAST_THE_CARD = """() => {
    const out = [];
    for (const card of document.querySelectorAll('main .filter-card')) {
        const cs = getComputedStyle(card), r = card.getBoundingClientRect();
        if (!r.width) continue;
        const edge = r.right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth);
        // Content a box inside the card clips or scrolls (a .code-block) is not past it.
        const clipped = el => {
            for (let a = el.parentElement; a && a !== card; a = a.parentElement) {
                if (getComputedStyle(a).overflowX !== 'visible') return true;
            }
            return false;
        };
        for (const el of card.querySelectorAll('*')) {
            const b = el.getBoundingClientRect();
            if (b.width && el.checkVisibility() && b.right > edge + EPSILON && !clipped(el)) {
                out.push(`${el.tagName.toLowerCase()}#${el.id}.${[...el.classList].join('.')}`
                    + ` +${Math.round(b.right - edge)}px`);
            }
        }
    }
    return out;
}""".replace("EPSILON", str(EPSILON))


async def _past_the_card(page: Page) -> list[str]:
    assert await page.locator("main .filter-card").count(), f"{page.url}: no .filter-card"
    return await page.evaluate(_PAST_THE_CARD)


@pytest.mark.parametrize("width", [NARROW, PHONE, DESKTOP])
@pytest.mark.parametrize("path", CARD_PAGES)
async def test_nothing_runs_past_its_card(open_page: OpenPage, path: str, width: int) -> None:
    page = await open_page(path, width=width)
    assert await _past_the_card(page) == [], f"{path} at {width}"
    overflow = await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )
    assert overflow == 0, f"{path} at {width}"


@pytest.mark.parametrize("path", PAGES)
async def test_desktop_keeps_cancel_and_submit_on_one_row_flush_right(
    open_page: OpenPage, path: str
) -> None:
    """The wrap is a narrow-width fallback, not a new desktop layout."""
    page = await open_page(path, width=DESKTOP)
    row = page.locator("main .form-actions").first
    boxes = [await b.bounding_box() for b in await row.locator(".btn").all()]
    assert len(boxes) == 2, path
    assert abs(boxes[0]["y"] - boxes[1]["y"]) < EPSILON, path
    row_box = await row.bounding_box()
    last = boxes[-1]
    assert abs((last["x"] + last["width"]) - (row_box["x"] + row_box["width"])) < 1, path


async def test_a_long_submit_label_wraps_inside_its_button_at_narrow(
    open_page: OpenPage,
) -> None:
    """ "Create Replication Specification" is wider than a 320 px card on one line."""
    page = await open_page("/dashboard/rep-specs/new", width=NARROW)
    submit = page.locator("main .form-actions .btn--primary")
    # Lines rendered, not the style: a later rule (a min-width, a nowrap) can undo
    # it. The label's line boxes, since .btn's min-height hides one line from two.
    lines = await submit.evaluate(
        """b => {
            const r = document.createRange();
            r.selectNodeContents(b);
            return new Set([...r.getClientRects()].map(x => Math.round(x.top))).size;
        }"""
    )
    assert lines >= 2, lines


_ROW_CHILDREN = """() => {
    const out = [];
    for (const card of document.querySelectorAll('main .filter-card')) {
        const cs = getComputedStyle(card), r = card.getBoundingClientRect();
        if (!r.width) continue;
        const left = r.left + parseFloat(cs.paddingLeft) + parseFloat(cs.borderLeftWidth);
        const right = r.right - parseFloat(cs.paddingRight) - parseFloat(cs.borderRightWidth);
        for (const el of card.children) {
            const b = el.getBoundingClientRect();
            if (!b.width || !el.checkVisibility()) continue;
            if (Math.abs(b.left - left) > EPSILON || Math.abs(b.right - right) > EPSILON) {
                const off = `${Math.round(b.left - left)}..${Math.round(b.right - right)}px`;
                out.push(`${el.tagName.toLowerCase()} ${off}`);
            }
        }
    }
    return out;
}""".replace("EPSILON", str(EPSILON))


@pytest.mark.parametrize("width", [NARROW, DESKTOP])
async def test_every_step_of_the_legacy_item_wizard_stacks_its_fields(
    open_page: OpenPage, width: int
) -> None:
    """Each step card's heading and fields are full-width rows, not a wrapping flex row.

    ``info_items/new.html`` renders only as the legacy POST's 422: a blank name gets
    it (a space: an empty field is FastAPI's own 422, not the wizard). Without
    ``--stacked`` the step-1 heading sat beside Name, Description and Owner.
    """
    page = await open_page("/dashboard/info-items/", width=width)
    async with page.expect_navigation():
        await page.evaluate(
            """() => {
                const f = Object.assign(document.createElement('form'),
                    {method: 'POST', action: '/dashboard/info-items/new'});
                for (const [name, value] of [['name', ' '], ['rep_fields', '{}']]) {
                    f.append(Object.assign(document.createElement('input'),
                        {type: 'hidden', name, value}));
                }
                document.body.append(f);
                f.submit();
            }"""
        )
    await page.locator("#item-name").fill("Item")
    for step in (1, 2, 3):
        await page.get_by_role("heading", name=f"{step}. ").wait_for()
        assert await page.evaluate(_ROW_CHILDREN) == [], f"step {step} at {width}"
        assert await _past_the_card(page) == [], f"step {step} at {width}"
        assert await page.evaluate(_STRANDED_ASTERISKS) == [], f"step {step} at {width}"
        if step < 3:
            await page.get_by_role("button", name="Next →").filter(visible=True).click()


async def test_the_api_key_label_field_stays_usable_at_narrow(open_page: OpenPage) -> None:
    """The label, scope and button shared one nowrap row: the label input got 26 px."""
    page = await open_page("/dashboard/settings/api-keys", width=NARROW)
    await page.get_by_role("button", name="Add key").first.click()
    label = page.locator("#key-label")
    await label.wait_for()
    box = await label.bounding_box()
    assert box is not None and box["width"] >= 160, box
    assert await _past_the_card(page) == []


async def test_the_api_key_row_stays_one_row_at_desktop(open_page: OpenPage) -> None:
    """The wrap is a narrow-width fallback: desktop keeps label, scope and button in line."""
    page = await open_page("/dashboard/settings/api-keys", width=DESKTOP)
    await page.get_by_role("button", name="Add key").first.click()
    await page.locator("#key-label").wait_for()
    tops = [
        (await page.locator(sel).bounding_box())["y"]
        for sel in ("#key-label", "#key-scope", "main form .btn--primary")
    ]
    assert max(tops) - min(tops) < 8, tops


CASE_A_HOST = "case-a.example.test"
CASE_A_URL = f"https://{CASE_A_HOST}/page"


@pytest.fixture
async def bound_url(test_engine) -> AsyncIterator[None]:
    """An item bound to a source at ``CASE_A_URL``: the register url-check's case A."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        source = InfoSource(url=CASE_A_URL, source_specs=[], domain_name=CASE_A_HOST)
        item = InfoItem(name="Bound item")
        s.add_all([source, item])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        await s.commit()
    try:
        yield
    finally:
        async with factory() as s:
            await s.execute(
                delete(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
            )
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == item.info_item_id))
            await s.execute(
                delete(InfoSource).where(InfoSource.info_source_id == source.info_source_id)
            )
            await s.commit()


@pytest.mark.parametrize("width", [NARROW, PHONE, DESKTOP])
async def test_the_registered_url_card_fits_at_every_width(
    open_page: OpenPage, bound_url: None, width: int
) -> None:
    """Case A's badge and buttons shared one nowrap row: the badge alone is wider than 320."""
    page = await open_page("/dashboard/register", width=width)
    await page.locator("#reg-url").fill(CASE_A_URL)
    await page.locator("#reg-url").press("Tab")  # change → the url-check card
    await page.get_by_text("URL already registered.").wait_for()
    assert await _past_the_card(page) == [], f"at {width}"
    assert await page.evaluate(_ROW_CHILDREN) == [], f"at {width}: the list sat beside its lead-in"


async def test_the_card_check_skips_what_scrolls_inside_the_card(open_page: OpenPage) -> None:
    """A ``.code-block`` scrolls sideways by design: its wide content is not past the card."""
    page = await open_page("/dashboard/rep-specs/new", width=NARROW)
    await page.evaluate(
        """() => {
            const card = document.querySelector('main .filter-card');
            card.insertAdjacentHTML('beforeend',
                '<pre class="code-block" style="overflow-x:auto"><span id="scrolled"'
                + ' style="display:inline-block;width:900px">wide</span></pre>'
                + '<div id="past" style="width:900px">wide</div>');
        }"""
    )
    past = await _past_the_card(page)
    assert not [p for p in past if "#scrolled" in p], past
    assert [p for p in past if p.startswith("div#past")], past


#: A required field's ``*`` that does not share a line with its label's text (#641).
#: ``.filter-card label`` was a flex column for filter bars, where the label wraps
#: its control; a label holding only its caption stacked the text and the ``*``.
_STRANDED_ASTERISKS = """() => {
    const out = [];
    for (const label of document.querySelectorAll('main .filter-card label')) {
        if (!label.checkVisibility()) continue;
        const star = [...label.querySelectorAll('span[aria-hidden="true"]')]
            .find(s => s.textContent.trim() === '*');
        const text = [...label.childNodes].find(n => n.nodeType === 3 && n.textContent.trim());
        if (!star || !text) continue;
        const r = document.createRange();
        r.selectNodeContents(text);
        const rects = [...r.getClientRects()];
        const s = star.getBoundingClientRect();
        if (!rects.some(t => Math.abs(t.top - s.top) < 2)) {
            out.push(`${label.htmlFor || label.textContent.trim()}`);
        }
    }
    return out;
}"""


@pytest.mark.parametrize("width", [NARROW, DESKTOP])
@pytest.mark.parametrize("path", PAGES)
async def test_a_required_asterisk_sits_on_its_label_line(
    open_page: OpenPage, path: str, width: int
) -> None:
    page = await open_page(path, width=width)
    assert await page.locator("main .filter-card label span[aria-hidden='true']").count(), path
    assert await page.evaluate(_STRANDED_ASTERISKS) == [], f"{path} at {width}"


@pytest.mark.parametrize("width", [NARROW, DESKTOP])
async def test_a_filter_bar_label_keeps_its_caption_above_its_control(
    open_page: OpenPage, width: int
) -> None:
    """#641 narrows the column to labels that wrap a control; those keep it.

    The Event ``<select>`` is ``width:auto``: without the column it sits beside its
    caption (a full-width input would drop below an inline caption either way).
    """
    page = await open_page("/dashboard/notifications/log", width=width)
    select = page.locator("main .filter-card select[name='event']")
    caption = await select.evaluate(
        """s => {
            const r = document.createRange();
            r.selectNodeContents(s.parentElement.firstChild);
            const b = r.getBoundingClientRect();
            return {bottom: b.bottom, left: b.left};
        }"""
    )
    control = await select.bounding_box()
    assert control is not None, width
    assert control["y"] >= caption["bottom"], (control, caption)
    assert abs(control["x"] - caption["left"]) < 1, (control, caption)
