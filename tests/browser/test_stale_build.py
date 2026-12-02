"""#586 in real Chromium: a boosted click across a deploy loads the whole document.

The tier's server runs from a checkout, so ``build_id()`` is ``None`` and every
page says ``<meta name="archiver-build" content="">``, and that never acts. A deploy
is staged in flight instead: a Playwright route rewrites that ``<meta>`` on each
dashboard response, giving full loads one build and boosted responses another.
The listener, htmx, ``htmx-errors.js`` and the browser are all the real ones.

A marker set on ``window`` tells the outcomes apart: a boosted swap keeps it (the
same document), a full load drops it. With the ``stale-build.js`` tag out of
``base.html`` both mismatch tests are red (they swap); the same-build test is the
control, green either way.
"""

from playwright.async_api import Page, Request, Route

from tests.browser.conftest import OpenPage

OLD = "aaaaaaaaaaaa"
NEW = "bbbbbbbbbbbb"
EMPTY_META = '<meta name="archiver-build" content="">'


def _meta(build: str) -> str:
    return f'<meta name="archiver-build" content="{build}">'


async def _stage_deploy(page: Page, *, full: str, boosted: str) -> list[tuple[str, bool]]:
    """Rewrite the build ``<meta>``: ``full`` on full loads, ``boosted`` on boosted GETs.

    Returns the dashboard pages requested - boosted GETs and full loads, not the
    partials the home page polls - as ``(path, boosted)``, in order.
    """
    seen: list[tuple[str, bool]] = []

    async def rewrite(route: Route, request: Request) -> None:
        response = await route.fetch()
        if "text/html" not in response.headers.get("content-type", ""):
            await route.fulfill(response=response)
            return
        is_boosted = request.headers.get("hx-boosted") == "true"
        if is_boosted or "hx-request" not in request.headers:  # not the home's partials
            path = request.url.split("://", 1)[1].split("/", 1)[1]
            seen.append(("/" + path, is_boosted))
        body = (await response.text()).replace(EMPTY_META, _meta(boosted if is_boosted else full))
        await route.fulfill(response=response, body=body)

    await page.context.route("**/dashboard/**", rewrite)
    # The page open_page loaded predates the route: load it again under it.
    await page.reload()
    seen.clear()
    await page.evaluate("window.__sameDocument = true")
    return seen


async def _same_document(page: Page) -> bool:
    return await page.evaluate("window.__sameDocument === true")


async def _click_sidebar(page: Page, href: str) -> None:
    await page.locator(f'nav.sidebar a[href="{href}"]').click()


async def test_a_new_build_loads_the_page_whole(open_page: OpenPage) -> None:
    page = await open_page("/dashboard/")
    seen = await _stage_deploy(page, full=OLD, boosted=NEW)

    # A boosted swap never fires `load`; a full navigation always does.
    async with page.expect_event("load"):
        await _click_sidebar(page, "/dashboard/domains/")

    assert not await _same_document(page)

    assert page.url.endswith("/dashboard/domains/")
    # The boosted GET, cancelled; then the same URL as a document.
    assert seen == [("/dashboard/domains/", True), ("/dashboard/domains/", False)]
    head = await page.locator('meta[name="archiver-build"]').get_attribute("content")
    assert head == OLD  # what the staged full load said: the new <head> arrived


async def test_a_new_builds_error_page_loads_whole_too(open_page: OpenPage) -> None:
    """htmx-errors.js would swap a boosted 404 into the old ``<head>``."""
    page = await open_page("/dashboard/")
    seen = await _stage_deploy(page, full=OLD, boosted=NEW)
    await page.evaluate(
        """() => {
            const a = document.createElement('a');
            a.id = 'gone'; a.href = '/dashboard/no-such-page'; a.textContent = 'gone';
            document.querySelector('main').prepend(a);
            window.htmx.process(a);
        }"""
    )

    async with page.expect_event("load"):
        await page.locator("#gone").click()

    assert not await _same_document(page)

    assert page.url.endswith("/dashboard/no-such-page")
    assert seen == [("/dashboard/no-such-page", True), ("/dashboard/no-such-page", False)]
    assert await page.locator("h1.error-page__heading").inner_text() == "404 - Not Found"


async def test_the_same_build_still_swaps(open_page: OpenPage) -> None:
    page = await open_page("/dashboard/")
    seen = await _stage_deploy(page, full=OLD, boosted=OLD)

    await _click_sidebar(page, "/dashboard/domains/")
    await page.wait_for_url("**/dashboard/domains/")
    await page.wait_for_function("document.title.startsWith('Domains')")

    assert await _same_document(page)
    assert seen == [("/dashboard/domains/", True)]


# --- #589: a partial from another build --------------------------------------
#
# The tier serves no build, so its responses carry no ``X-Archiver-Build``. The
# deploy is staged in flight again: full loads get one build in their ``<meta>``
# and header, the home page's five ``hx-trigger="load"`` health partials get
# another in their header. An init script counts ``htmx:afterRequest`` so a test
# can wait out all five before counting toasts. With the listener out of
# ``stale-build.js`` the mismatch test is red (no toast); the same-build test is
# the control.

HEALTH_PARTIALS = 5
COUNT_AFTER_REQUESTS = """
    window.__afterRequests = 0;
    document.addEventListener("htmx:afterRequest", () => { window.__afterRequests += 1; });
"""


async def _stage_partials(page: Page, *, full: str, partial: str) -> dict[str, str]:
    """Stamp ``full`` on full loads and ``partial`` on partials; returns the mutable builds."""
    builds = {"full": full, "partial": partial}

    async def rewrite(route: Route, request: Request) -> None:
        response = await route.fetch()
        headers = {k: v for k, v in response.headers.items() if k.lower() != "content-length"}
        if "hx-request" in request.headers and request.headers.get("hx-boosted") != "true":
            headers["x-archiver-build"] = builds["partial"]
            await route.fulfill(response=response, headers=headers)
            return
        if "text/html" not in response.headers.get("content-type", ""):
            await route.fulfill(response=response)
            return
        headers["x-archiver-build"] = builds["full"]
        body = (await response.text()).replace(EMPTY_META, _meta(builds["full"]))
        await route.fulfill(response=response, body=body, headers=headers)

    await page.context.add_init_script(COUNT_AFTER_REQUESTS)
    await page.context.route("**/dashboard/**", rewrite)
    await page.reload()
    await page.evaluate("window.__sameDocument = true")
    return builds


async def _health_partials_done(page: Page) -> None:
    await page.wait_for_function(f"window.__afterRequests >= {HEALTH_PARTIALS}")


def _reload_buttons(page: Page):
    return page.locator("#flash-region .flash__action")


async def test_a_partial_from_a_new_build_shows_one_reload_toast(open_page: OpenPage) -> None:
    page = await open_page("/dashboard/")
    await _stage_partials(page, full=OLD, partial=NEW)
    await _health_partials_done(page)

    assert await _same_document(page)  # swapped; nothing navigated
    assert await _reload_buttons(page).count() == 1  # five partials, one toast
    assert await _reload_buttons(page).inner_text() == "Reload"
    assert await page.locator("#flash-region .flash--warning").count() == 1
    assert NEW not in await page.locator("#flash-region").inner_text()
    # The health badges swapped in as before.
    assert await page.locator("#health-archiver .badge").inner_text() != "checking…"


async def test_reload_from_the_keyboard_loads_the_new_build_without_a_toast(
    open_page: OpenPage,
) -> None:
    page = await open_page("/dashboard/")
    builds = await _stage_partials(page, full=OLD, partial=NEW)
    await _health_partials_done(page)
    builds["full"] = NEW  # what a reload now gets: the new release's page

    await _reload_buttons(page).focus()
    async with page.expect_event("load"):
        await page.keyboard.press("Enter")
    await _health_partials_done(page)

    assert not await _same_document(page)
    head = await page.locator('meta[name="archiver-build"]').get_attribute("content")
    assert head == NEW
    assert await _reload_buttons(page).count() == 0


async def test_a_partial_from_the_same_build_shows_nothing(open_page: OpenPage) -> None:
    page = await open_page("/dashboard/")
    await _stage_partials(page, full=OLD, partial=OLD)
    await _health_partials_done(page)

    assert await page.locator("#flash-region .flash").count() == 0
