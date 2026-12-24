"""The Domain detail page's Status control and Fetch policy rows in real Chromium (archiver#647).

What the HTML tests can't see:

- **Pause asks first, then swaps in place.** The static ``hx-confirm`` names
  the items that move; accepting it swaps ``#domain-status`` (badge, control,
  suspended line) with no page load, and focus lands on ``#domain-heading``
  because the clicked button is gone. Resume asks nothing.
- **A policy row flips, saves only itself, and cancels client-side.** Edit
  shows the control focused; Save swaps ``#policy-section`` with the new
  readout and focus on its heading; Cancel restores the stored value without
  a request.
"""

from collections.abc import AsyncIterator

import pytest
from playwright.async_api import Dialog, Page, expect
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models.domain import Domain
from tests.browser.conftest import OpenPage, htmx_bound

HOST = "bt-detail.example"
DETAIL = f"/dashboard/domains/{HOST}"


@pytest.fixture
async def factory(test_engine) -> AsyncIterator[async_sessionmaker]:
    """An active host with a 2 s minimum interval and no cadence, removed after."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        s.add(Domain(name=HOST, min_interval_seconds=2.0))
        await s.commit()
    try:
        yield factory
    finally:
        async with factory() as s:
            await s.execute(delete(Domain).where(Domain.name == HOST))
            await s.commit()


async def _stored(factory: async_sessionmaker) -> Domain:
    async with factory() as s:
        return (await s.execute(select(Domain).where(Domain.name == HOST))).scalar_one()


async def _open(open_page: OpenPage) -> Page:
    page = await open_page(DETAIL)
    await htmx_bound(page, "#domain-status")
    await page.evaluate("window.__beforeNavigation = true")
    return page


async def test_pause_confirms_then_swaps_the_status_in_place(open_page: OpenPage, factory) -> None:
    page = await _open(open_page)
    asked: list[str] = []

    async def _accept(dialog: Dialog) -> None:
        asked.append(dialog.message)
        await dialog.accept()

    page.on("dialog", _accept)
    status = page.locator("#domain-status")
    await status.get_by_role("button", name="Pause").click()

    await expect(status.locator(".badge", has_text="paused")).to_be_visible()
    await expect(status).to_contain_text("Suspended: no item on this host is checked or retrieved.")
    assert asked == [
        f"Pause {HOST}? It has no watched items. Nothing on it is retrieved until it resumes."
    ]
    await expect(page.locator("#domain-heading")).to_be_focused()
    await expect(page.locator("#flash-region")).to_contain_text(f"Paused {HOST}")
    assert await page.evaluate("window.__beforeNavigation") is True
    assert (await _stored(factory)).is_active is False

    # Resume asks nothing and puts the host back.
    await htmx_bound(page, "#domain-status")
    await status.get_by_role("button", name="Resume").click()
    await expect(status.locator(".badge", has_text="active")).to_be_visible()
    assert len(asked) == 1
    assert (await _stored(factory)).is_active is True


async def test_a_policy_row_edits_saves_and_cancels(open_page: OpenPage, factory) -> None:
    page = await _open(open_page)
    section = page.locator("#policy-section")
    readouts = section.locator(".field-row__readout")
    await expect(readouts).to_have_text(["2 s", "None (no domain default)"])

    await section.get_by_role("button", name="Edit minimum interval").click()
    box = section.locator("#policy-min-interval")
    await expect(box).to_be_focused()
    await box.fill("7")
    # Cancel discards client-side and hands focus back to Edit (CR 2).
    edit = section.get_by_role("button", name="Edit minimum interval")
    await section.get_by_role("button", name="Cancel").first.click()
    await expect(readouts.first).to_have_text("2 s")
    await expect(box).to_have_value("2")
    await expect(edit).to_be_focused()
    # Escape does the same.
    await edit.click()
    await box.fill("9")
    await box.press("Escape")
    await expect(box).to_have_value("2")
    await expect(edit).to_be_focused()

    cadence_edit = section.get_by_role("button", name="Edit default cadence")
    await cadence_edit.click()
    select = section.locator("#policy-cadence")
    # Edit focuses the control once Alpine shows it; an Escape before that lands
    # on the hidden Edit button, outside the form's handler.
    await expect(select).to_be_focused()
    await select.press("Escape")
    await expect(cadence_edit).to_be_focused()

    await section.get_by_role("button", name="Edit minimum interval").click()
    await box.fill("5")
    await section.get_by_role("button", name="Save").first.click()

    await expect(section.locator(".field-row__readout").first).to_have_text("5 s")
    await expect(page.locator("#domain-policy-heading")).to_be_focused()
    await expect(page.locator("#flash-region")).to_contain_text("Fetch policy saved.")
    stored = await _stored(factory)
    # Only the posted field moved.
    assert (stored.min_interval_seconds, stored.default_watch_spec) == (5.0, None)
    assert await page.evaluate("window.__beforeNavigation") is True
