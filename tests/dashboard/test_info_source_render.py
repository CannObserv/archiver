"""The Fetch Mode card on InfoSource detail (archiver#379).

Covers:
  GET  /dashboard/info-sources/{id}/render   (the card, for Cancel)
  POST /dashboard/info-sources/{id}/render
  the #render-card on GET /dashboard/info-sources/{id}

1. The card states the mode, and under browser that previews fetch over HTTP
2. Saving the current mode stores and announces nothing
3. A change comes back as a warning with a Confirm that pins the payload;
   nothing is stored, focus moves to Confirm
4. The warning names the items, a non-HTML latest revision, and the throughput
5. Confirm stores, re-announces, flashes, and moves focus to the heading
6. Cancel re-reads the card
7. No-JS fallback: 303 on success, full-page 409 for the warning
8. An unknown mode is refused, nothing stored
9. The browser wait (archiver#615): stated, prefilled, warned with a Confirm
   that pins it, stored and listed; a refused wait stores nothing; http ignores
   the fields and clears it; a form without them keeps it
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy import select

from src.core.models import (
    AppUser,
    ChangesOutboxRow,
    FetchDiscontinuityRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    SourceRevision,
)
from tests.dashboard.conftest import read_flash

_HEADERS = {"X-ExeDev-UserID": "ext-render", "X-ExeDev-Email": "render@example.com"}
_HTMX = {**_HEADERS, "HX-Request": "true"}

_FOCUS_HEADING = 'getElementById("render-heading")'
_FOCUS_CONFIRM = 'getElementById("render-confirm")'
_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]


async def _source(session, *, render: str = "http", items: int = 0) -> InfoSource:
    source = InfoSource(url="https://example.com/spa", source_specs=_SPECS, render=render)
    session.add(source)
    await session.flush()
    for i in range(items):
        item = InfoItem(name=f"Render {i}")
        session.add(item)
        await session.flush()
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
    await session.flush()
    return source


async def _post(client, source, form, headers=_HTMX):
    return await client.post(
        f"/dashboard/info-sources/{source.info_source_id}/render",
        data=form,
        headers=headers,
        follow_redirects=False,
    )


async def _stored(session, source) -> str:
    await session.refresh(source)
    return source.render


async def _registry_count(session) -> int:
    rows = await session.execute(
        select(ChangesOutboxRow).where(ChangesOutboxRow.topic == "info.registry")
    )
    return len(rows.scalars().all())


def _card(text: str) -> str:
    return text[text.index('id="render-card"') :]


# --- 1. the card ---


@pytest.mark.asyncio
async def test_the_card_states_http_and_offers_both_modes(client, session):
    source = await _source(session)

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    card = _card(r.text)
    assert "Fetch Mode" in card
    assert "over HTTP" in card
    assert f'hx-post="/dashboard/info-sources/{source.info_source_id}/render"' in card
    assert 'hx-target="#render-card"' in card
    assert '<option value="http" selected>' in card
    assert '<option value="browser">' in card
    assert "previews fetch over HTTP only" not in card


@pytest.mark.asyncio
async def test_under_browser_the_card_says_previews_fetch_over_http_only(client, session):
    source = await _source(session, render="browser")

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    card = _card(r.text)
    assert "Rendered in a browser" in card
    assert "previews fetch over HTTP only" in card
    assert '<option value="browser" selected>' in card


# --- 2. no change ---


@pytest.mark.asyncio
async def test_saving_the_current_mode_changes_and_announces_nothing(client, session):
    source = await _source(session, items=1)

    r = await _post(client, source, {"render": "http"})

    assert r.status_code == 200
    assert await _stored(session, source) == "http"
    assert await _registry_count(session) == 0
    assert "Fetch mode unchanged" in read_flash(r)["showFlash"]["body"]


# --- 3. a change warns first ---


@pytest.mark.asyncio
async def test_a_change_comes_back_as_a_warning_with_a_pinned_confirm(client, session):
    source = await _source(session, items=2)

    r = await _post(client, source, {"render": "browser"})

    assert r.status_code == 200  # htmx swaps 2xx only
    assert await _stored(session, source) == "http"
    assert await _registry_count(session) == 0
    card = _card(r.text)
    assert 'role="alert"' in card
    assert "fingerprint discontinuity" in card
    assert "2 items" in card
    # The confirm re-sends exactly what was warned about, plus the acknowledgement.
    assert 'id="render-confirm"' in card
    assert 'name="render" value="browser"' in card
    assert 'name="acknowledge" value="1"' in card
    assert _FOCUS_CONFIRM in card
    # Only once htmx has bound the swapped form: an Enter before then submits
    # it natively (tests/browser/test_render_confirm.py).
    assert '"htmx:afterSettle"' in card
    assert "HX-Trigger" not in r.headers


# --- 4. what the warning names ---


@pytest.mark.asyncio
async def test_the_warning_names_a_non_html_latest_revision_and_the_throughput(client, session):
    source = await _source(session)
    session.add(
        SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "d" * 64,
            captured_at=datetime.now(UTC),
            source_media_type="text/xml",
        )
    )
    await session.flush()

    card = _card((await _post(client, source, {"render": "browser"})).text)

    assert "text/xml" in card
    assert "not_fetchable" in card
    assert "one page at a time" in card


@pytest.mark.asyncio
async def test_a_change_back_to_http_names_neither(client, session):
    source = await _source(session, render="browser")

    card = _card((await _post(client, source, {"render": "http"})).text)

    assert "fingerprint discontinuity" in card
    assert "not_fetchable" not in card
    assert "one page at a time" not in card


# --- 5. confirm ---


@pytest.mark.asyncio
async def test_confirm_stores_reannounces_and_flashes(client, session):
    source = await _source(session, items=1)

    r = await _post(client, source, {"render": "browser", "acknowledge": "1"})

    assert r.status_code == 200
    assert await _stored(session, source) == "browser"
    assert await _registry_count(session) == 1
    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "success"
    assert "browser" in flash["body"]
    card = _card(r.text)
    assert "Rendered in a browser" in card
    assert _FOCUS_HEADING in card
    assert 'role="alert"' not in card


@pytest.mark.asyncio
async def test_confirm_records_the_change_against_the_signed_in_operator(client, session):
    """archiver#567 D5: a dashboard save records ``dashboard`` and the operator."""
    source = await _source(session)

    r = await _post(client, source, {"render": "browser", "acknowledge": "1"})

    assert r.status_code == 200
    user = (
        await session.execute(select(AppUser).where(AppUser.external_id == "ext-render"))
    ).scalar_one()
    (row,) = (
        await session.execute(
            select(FetchDiscontinuityRow).where(
                FetchDiscontinuityRow.info_source_id == source.info_source_id
            )
        )
    ).scalars()
    assert (row.surface, row.changed_by, row.changed_by_key) == ("dashboard", user.id, None)


# --- 6. cancel ---


@pytest.mark.asyncio
async def test_cancel_rereads_the_card(client, session):
    source = await _source(session)
    warned = _card((await _post(client, source, {"render": "browser"})).text)
    cancel = f'hx-get="/dashboard/info-sources/{source.info_source_id}/render"'
    assert cancel in warned

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}/render", headers=_HTMX)

    assert r.status_code == 200
    card = _card(r.text)
    assert 'role="alert"' not in card
    assert _FOCUS_HEADING in card


# --- 7. no JS ---


@pytest.mark.asyncio
async def test_without_js_a_confirmed_change_redirects(client, session):
    source = await _source(session)

    r = await _post(client, source, {"render": "browser", "acknowledge": "1"}, headers=_HEADERS)

    assert r.status_code == 303
    assert r.headers["location"] == f"/dashboard/info-sources/{source.info_source_id}"
    assert await _stored(session, source) == "browser"


@pytest.mark.asyncio
async def test_without_js_the_warning_is_a_full_page_409(client, session):
    source = await _source(session)

    r = await _post(client, source, {"render": "browser"}, headers=_HEADERS)

    assert r.status_code == 409
    assert "Source Specification" in r.text  # the whole page
    assert 'id="render-confirm"' in _card(r.text)
    assert await _stored(session, source) == "http"


# --- 8. refusal ---


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["", "HTTP", "chrome"])
async def test_an_unknown_mode_is_refused_and_stores_nothing(client, session, bad):
    source = await _source(session)

    r = await _post(client, source, {"render": bad, "acknowledge": "1"})

    assert r.status_code == 200
    card = _card(r.text)
    assert 'role="alert"' in card
    assert "http or browser" in card
    assert await _stored(session, source) == "http"


# --- 9. the browser wait (archiver#615) ---

_SELECTOR = "#prefiledBillsTable tbody tr, #prefiledBillsTable #no-data"
_WAIT_FORM = {"wait_kind": "selector", "wait_selector": _SELECTOR, "wait_seconds": ""}


async def _stored_wait(session, source) -> dict | None:
    await session.refresh(source)
    return source.wait


@pytest.mark.asyncio
async def test_under_browser_the_card_states_and_prefills_the_wait(client, session):
    source = await _source(session, render="browser")
    source.wait = {"kind": "selector", "selector": _SELECTOR}
    await session.flush()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    card = _card(r.text)
    assert f"once {_SELECTOR} is visible" in card
    assert 'name="wait_kind"' in card
    assert '<option value="selector" selected>' in card
    assert f'value="{_SELECTOR}"' in card


@pytest.mark.asyncio
async def test_without_a_wait_the_browser_card_stores_at_load(client, session):
    source = await _source(session, render="browser")

    card = _card(
        (
            await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)
        ).text
    )

    assert "at the <code>load</code> event" in card
    assert '<option value="" selected>' in card


@pytest.mark.asyncio
async def test_a_wait_change_warns_and_confirm_pins_the_wait(client, session):
    source = await _source(session, render="browser", items=1)

    r = await _post(client, source, {"render": "browser", **_WAIT_FORM})

    assert r.status_code == 200
    assert await _stored_wait(session, source) is None
    assert await _registry_count(session) == 0
    card = _card(r.text)
    assert "fingerprint discontinuity" in card
    assert f"once {_SELECTOR} is visible" in card
    assert 'name="render" value="browser"' in card
    assert 'name="wait_kind" value="selector"' in card
    assert 'name="wait_selector" value="#prefiledBillsTable' in card
    assert 'name="acknowledge" value="1"' in card


@pytest.mark.asyncio
async def test_confirm_stores_the_wait_announces_and_lists_it(client, session):
    source = await _source(session, render="browser", items=1)

    r = await _post(client, source, {"render": "browser", **_WAIT_FORM, "acknowledge": "1"})

    assert r.status_code == 200
    assert await _stored_wait(session, source) == {"kind": "selector", "selector": _SELECTOR}
    assert await _registry_count(session) == 1
    assert "wait" in read_flash(r)["showFlash"]["body"]
    card = _card(r.text)
    assert f"wait none → selector {_SELECTOR}" in card


@pytest.mark.asyncio
async def test_a_wait_the_grammar_refuses_is_an_error_and_stores_nothing(client, session):
    source = await _source(session, render="browser")

    r = await _post(
        client,
        source,
        {"render": "browser", "wait_kind": "delay", "wait_seconds": "31", "acknowledge": "1"},
    )

    assert r.status_code == 200
    card = _card(r.text)
    assert 'role="alert"' in card
    assert "30" in card
    assert await _stored_wait(session, source) is None


@pytest.mark.asyncio
async def test_without_js_a_refused_wait_is_a_full_page_422(client, session):
    source = await _source(session, render="browser")

    r = await _post(
        client,
        source,
        {"render": "browser", "wait_kind": "delay", "wait_seconds": "soon", "acknowledge": "1"},
        headers=_HEADERS,
    )

    assert r.status_code == 422
    assert "must be a number" in _card(r.text)


@pytest.mark.asyncio
async def test_choosing_http_ignores_the_wait_fields_and_clears_the_wait(client, session):
    source = await _source(session, render="browser")
    source.wait = {"kind": "networkidle"}
    await session.flush()

    warned = _card((await _post(client, source, {"render": "http", **_WAIT_FORM})).text)
    assert "after load" in warned  # the wait it will be cleared to
    r = await _post(client, source, {"render": "http", **_WAIT_FORM, "acknowledge": "1"})

    assert r.status_code == 200
    assert await _stored(session, source) == "http"
    assert await _stored_wait(session, source) is None


@pytest.mark.asyncio
async def test_a_form_without_wait_fields_keeps_the_wait(client, session):
    """A tab opened before the wait existed posts only the mode: it keeps the wait."""
    source = await _source(session, render="browser")
    source.wait = {"kind": "networkidle"}
    await session.flush()

    r = await _post(client, source, {"render": "browser"})

    assert r.status_code == 200
    assert "Fetch mode unchanged" in read_flash(r)["showFlash"]["body"]
    assert await _stored_wait(session, source) == {"kind": "networkidle"}


@pytest.mark.asyncio
@pytest.mark.parametrize("seconds", [None, "5"])
async def test_a_stored_wait_the_grammar_refuses_still_renders_and_can_be_replaced(
    client, session, seconds
):
    """CR 2: the audit's remedy is this card, so a bad stored wait must not 500 it."""
    source = await _source(session, render="browser")
    source.wait = {"kind": "delay"} if seconds is None else {"kind": "delay", "seconds": seconds}
    await session.flush()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert "s after load" in _card(r.text)

    r = await _post(client, source, {"render": "browser", **_WAIT_FORM, "acknowledge": "1"})

    assert r.status_code == 200
    assert await _stored_wait(session, source) == {"kind": "selector", "selector": _SELECTOR}
