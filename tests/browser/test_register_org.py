"""#471's Organization field, by keyboard in real Chromium.

What the HTML and vitest tiers can't see together:

- **The url-check's out-of-band list and default.** Leaving the URL field
  fetches the card; its island pre-fills the domain's one org into step 3, and
  the same response swaps the domain's suggestions into the type-ahead.
- **Enter inside the whole registration form.** The combobox sits in the
  wizard's one ``<form>``: Enter on a chosen, closed list must not submit it.
- **The write.** Register lands on the item detail, linked: the server asked
  Power Map for the org and wrote create + bind + link in one go.

Power Map is a loopback stand-in answering ``GET /api/v1/orgs/{id}``; this test
starts its own app server pointed at it, so the shared one stays dormant.
"""

import json
import threading
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from playwright.async_api import Browser, Page
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from ulid import ULID

from src.core.models import (
    AppUser,
    ChangesOutboxRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PmOrganization,
)
from src.core.power_map.client import API_KEY_ENV, BASE_URL_ENV
from tests.browser.conftest import AUTH_HEADERS, DESKTOP, TIMEOUT_MS, USER_ID
from tests.browser.server import LiveServer, free_port, start_server

HOST = "browser-org.example.test"
ORG_ID = "01JPM0000000000000000000BT"
ORG_NAME = "Browser Tier Board"
LABEL = f"{ORG_NAME} (BTB)"
SPEC = '[{"schema_version":1,"extraction":{"algorithm":"full_page"},"fingerprint":{}}]'


class _PowerMap(BaseHTTPRequestHandler):
    """``GET /api/v1/orgs/{ORG_ID}`` is the org; anything else is a 404."""

    def do_GET(self) -> None:  # noqa: N802 - the stdlib's name
        if self.path != f"/api/v1/orgs/{ORG_ID}":
            self._answer(404, {"detail": "not found"})
            return
        self._answer(
            200,
            {
                "id": ORG_ID,
                "lifespan": {"start": None, "end": None},
                "active": True,
                "created_at": "2026-01-01T00:00:00Z",
                "updated_at": "2026-11-30T12:00:00Z",
                "name": ORG_NAME,
                "acronym": "BTB",
                "slug": "btb",
                "archived_at": None,
                "succeeded_by": None,
                "org_kind_slug": None,
                "org_kind_source": None,
                "parent_ownership": "none",
            },
            etag='"bt1"',
        )

    def _answer(self, status: int, body: dict, etag: str | None = None) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if etag:
            self.send_header("ETag", etag)
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args) -> None:  # keep the run's output clean
        pass


@pytest.fixture
def power_map_url() -> Iterator[str]:
    server = ThreadingHTTPServer(("127.0.0.1", free_port()), _PowerMap)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_address[1]}"
    finally:
        server.shutdown()
        server.server_close()


@pytest.fixture
async def org_server(test_engine, power_map_url: str) -> AsyncIterator[LiveServer]:
    server = start_server({API_KEY_ENV: "browser-tier", BASE_URL_ENV: power_map_url})
    try:
        yield server
    finally:
        server.stop()


@pytest.fixture
async def linked_sibling(test_engine) -> AsyncIterator[None]:
    """The org, and one item on ``HOST`` linked to it; everything on ``HOST`` deleted after."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    now = datetime.now(UTC)
    async with factory() as s:
        s.add(
            PmOrganization(
                pm_org_id=ORG_ID,
                name=ORG_NAME,
                acronym="BTB",
                active=True,
                pm_updated_at=now,
                checked_at=now,
            )
        )
        await s.flush()
        item = InfoItem(name="Linked sibling", rep_fields={}, pm_org_id=ORG_ID)
        source = InfoSource(url=f"https://{HOST}/{ULID()}", source_specs=[], domain_name=HOST)
        s.add_all([item, source])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        await s.commit()
    try:
        yield
    finally:
        async with factory() as s:
            source_ids = select(InfoSource.info_source_id).where(InfoSource.domain_name == HOST)
            item_ids = list(
                (
                    await s.execute(
                        select(InfoItemSource.info_item_id).where(
                            InfoItemSource.info_source_id.in_(source_ids)
                        )
                    )
                ).scalars()
            )
            await s.execute(
                delete(InfoItemSource).where(InfoItemSource.info_source_id.in_(source_ids))
            )
            await s.execute(
                delete(ChangesOutboxRow).where(
                    ChangesOutboxRow.payload["info_item_id"].astext.in_([str(i) for i in item_ids])
                )
            )
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id.in_(item_ids)))
            await s.execute(delete(InfoSource).where(InfoSource.domain_name == HOST))
            await s.execute(delete(PmOrganization).where(PmOrganization.pm_org_id == ORG_ID))
            await s.commit()


@pytest.fixture
async def page(browser: Browser, org_server: LiveServer, test_engine) -> AsyncIterator[Page]:
    """A page on ``org_server``, with the dashboard identity; its ``AppUser`` deleted after."""
    context = await browser.new_context(
        base_url=org_server.base_url,
        viewport={"width": DESKTOP, "height": 900},
        extra_http_headers=AUTH_HEADERS,
    )
    context.set_default_timeout(TIMEOUT_MS)
    try:
        yield await context.new_page()
    finally:
        await context.close()
        async with test_engine.begin() as conn:
            await conn.execute(delete(AppUser).where(AppUser.external_id == USER_ID))


async def _registered(test_engine, name: str) -> InfoItem | None:
    factory = async_sessionmaker(test_engine)
    async with factory() as s:
        return await s.scalar(select(InfoItem).where(InfoItem.name == name))


async def test_the_domains_org_is_chosen_by_keyboard_and_the_item_lands_linked(
    page: Page, linked_sibling: None, test_engine
) -> None:
    await page.goto("/dashboard/register")
    await page.locator("#reg-url").fill(f"https://{HOST}/new-page")
    await page.locator("#reg-url").press("Tab")  # change → the url-check card

    org_input = page.locator("#reg-org-input")
    # The island pre-filled the one org on the domain.
    await page.wait_for_function(f"document.getElementById('reg-org-input').value === {LABEL!r}")

    await page.get_by_role("button", name="Next: Choose Selector →").click()
    await page.locator("#reg-source-specs").fill(SPEC)
    await page.get_by_role("button", name="Next: Metadata →").click()
    await page.locator("#reg-name").fill("Browser Org Item")

    # Clear the default, then choose the org again from the out-of-band list.
    await org_input.focus()  # opens the list on the domain's suggestions
    await page.keyboard.press("Escape")  # closes it
    await page.keyboard.press("Escape")  # clears the default
    assert await org_input.input_value() == ""
    await page.keyboard.press("ArrowDown")
    assert await org_input.get_attribute("aria-activedescendant") == "ii-org-option-0"
    await page.keyboard.press("Enter")
    assert await org_input.input_value() == LABEL

    # Enter again, on the chosen and closed list: not a registration. A submit
    # would start its POST on the keypress itself, before the network idles.
    posts: list[str] = []
    page.on("request", lambda r: posts.append(r.url) if r.method == "POST" else None)
    await page.keyboard.press("Enter")
    await page.wait_for_load_state("networkidle")
    assert posts == []
    assert await _registered(test_engine, "Browser Org Item") is None
    assert "/dashboard/register" in page.url

    await page.get_by_role("button", name="Review →").click()
    review = page.get_by_role("region", name="Registration summary")
    await review.get_by_text(LABEL).wait_for()

    await page.get_by_role("button", name="Register Information Item").click()
    await page.wait_for_url("**/dashboard/info-items/*")
    await page.locator("#ii-org").get_by_text(LABEL).wait_for()

    item = await _registered(test_engine, "Browser Org Item")
    assert item is not None and item.pm_org_id == ORG_ID
