"""Fetch discontinuities on the dashboard (archiver#567 D7).

1. The Fetch Mode card lists the source's changes, newest first, with who saved
   each one; it says when there are none, and a confirmed save lists its own.
2. Revision History draws a divider below each change's next revision, so a
   fetch in flight across the change stays on the old side; a change no
   revision follows yet sits at the top.
3. Revision detail says when the revision is the first fetched after a change.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from src.core.models import ApiKey, AppUser, FetchDiscontinuityRow, InfoSource, SourceRevision

_HEADERS = {"X-ExeDev-UserID": "ext-fd", "X-ExeDev-Email": "fd@example.com"}
_HTMX = {**_HEADERS, "HX-Request": "true"}
_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]
T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


def _at(minutes: float) -> datetime:
    return T0 + timedelta(minutes=minutes)


async def _source(session, *, render: str = "http") -> InfoSource:
    source = InfoSource(url="https://example.com/fd", source_specs=_SPECS, render=render)
    session.add(source)
    await session.flush()
    return source


async def _change(session, source, at: datetime, **overrides) -> FetchDiscontinuityRow:
    values = {
        "info_source_id": source.info_source_id,
        "field": "render",
        "before_value": "http",
        "after_value": "browser",
        "surface": "backfill",
        "changed_at": at,
    }
    row = FetchDiscontinuityRow(**(values | overrides))
    session.add(row)
    await session.flush()
    return row


async def _revision(session, source, digit: str, *, issued: datetime, captured: datetime):
    row = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + digit * 64,
        captured_at=captured,
        command_id=str(ULID.from_datetime(issued)),
    )
    session.add(row)
    await session.flush()
    return row


def _card(text: str) -> str:
    return text[text.index('id="render-card"') : text.index("Bound Information Items")]


def _history(text: str) -> str:
    return text[text.index('aria-label="Revision history"') :]


# --- 1. The card's list ---


@pytest.mark.asyncio
async def test_the_card_says_when_the_fetch_was_never_changed(client, session):
    source = await _source(session)
    await session.commit()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    assert r.status_code == 200
    assert "fetch settings have never been changed" in _card(r.text)


@pytest.mark.asyncio
async def test_the_card_lists_changes_newest_first_with_who_saved_them(client, session):
    source = await _source(session)
    user = AppUser(external_id="ext-fd-op", email="op@example.com")
    session.add(user)
    await session.flush()
    key = ApiKey(user_id=user.id, label="Ops script", key_prefix="co_fd123", key_hash="h" * 64)
    session.add(key)
    await session.flush()
    await _change(session, source, _at(0), surface="dashboard", changed_by=user.id)
    await _change(
        session,
        source,
        _at(10),
        before_value="browser",
        after_value="http",
        surface="api",
        changed_by=user.id,
        changed_by_key=key.id,
    )
    await _change(session, source, _at(20), surface="dashboard", changed_by=None)
    await _change(
        session,
        source,
        _at(30),
        field="user_agent",
        before_value=None,
        after_value="Bot/1",
        domain_name="example.com",
        surface="backfill",
    )
    await session.commit()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    card = _card(r.text)
    ua, deleted, api, dash = (
        card.index("user agent Watcher&#39;s default → Bot/1"),
        card.index("2026-12-01 12:20 UTC"),
        card.index("render browser → http"),
        card.index("2026-12-01 12:00 UTC"),
    )
    assert ua < deleted < api < dash  # newest first
    assert "by op@example.com in the dashboard" in card
    assert "API key “Ops script” (co_fd123…)" in card
    assert "in the dashboard, by a user since deleted" in card
    assert "recorded by hand" in card
    assert "the example.com Domain" in card


@pytest.mark.asyncio
async def test_a_confirmed_change_lists_itself_in_the_swapped_card(client, session):
    source = await _source(session)
    await session.commit()

    r = await client.post(
        f"/dashboard/info-sources/{source.info_source_id}/render",
        data={"render": "browser", "acknowledge": "1"},
        headers=_HTMX,
    )

    assert r.status_code == 200
    assert "render http → browser" in r.text
    assert "by fd@example.com in the dashboard" in r.text


# --- 2. Revision History dividers ---


@pytest.mark.asyncio
async def test_the_divider_sits_below_the_first_revision_after_the_change(client, session):
    source = await _source(session)
    await _revision(session, source, "a", issued=_at(-60), captured=_at(-60))
    # Issued before the save, landed after it: the old side of the divider.
    await _revision(session, source, "b", issued=_at(-1 / 60), captured=_at(1))
    await _revision(session, source, "c", issued=_at(30), captured=_at(30))
    await _change(session, source, _at(0))
    await session.commit()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    history = _history(r.text)
    c, divider, b, a = (
        history.index("sha256:" + "c" * 17),
        history.index("Fetch changed:</strong> render http → browser"),
        history.index("sha256:" + "b" * 17),
        history.index("sha256:" + "a" * 17),
    )
    assert c < divider < b < a


@pytest.mark.asyncio
async def test_a_change_no_revision_follows_yet_sits_at_the_top(client, session):
    source = await _source(session)
    await _revision(session, source, "a", issued=_at(-60), captured=_at(-60))
    await _change(session, source, _at(0))
    await session.commit()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    history = _history(r.text)
    assert history.index("Fetch changed:</strong> render http → browser") < history.index(
        "sha256:" + "a" * 17
    )


@pytest.mark.asyncio
async def test_a_source_never_changed_draws_no_divider(client, session):
    source = await _source(session)
    await _revision(session, source, "a", issued=_at(-60), captured=_at(-60))
    await session.commit()

    r = await client.get(f"/dashboard/info-sources/{source.info_source_id}", headers=_HEADERS)

    assert "Fetch changed:" not in r.text


# --- 3. Revision detail ---


@pytest.mark.asyncio
async def test_the_first_revision_after_a_change_says_so(client, session):
    source = await _source(session)
    await _revision(session, source, "a", issued=_at(-60), captured=_at(-60))
    after = await _revision(session, source, "c", issued=_at(30), captured=_at(30))
    await _change(session, source, _at(0))
    await session.commit()

    r = await client.get(
        f"/dashboard/source-revisions/{after.source_revision_id}", headers=_HEADERS
    )

    assert r.status_code == 200
    assert "first revision fetched after this source's fetch settings changed" in r.text
    assert "render http → browser, 2026-12-01 12:00 UTC" in r.text
    assert "may come from that change, not the page" in r.text
    assert f'href="/dashboard/info-sources/{source.info_source_id}#render-card"' in r.text


@pytest.mark.asyncio
async def test_other_revisions_carry_no_notice(client, session):
    source = await _source(session)
    before = await _revision(session, source, "a", issued=_at(-60), captured=_at(-60))
    in_flight = await _revision(session, source, "b", issued=_at(-1 / 60), captured=_at(1))
    await _revision(session, source, "c", issued=_at(30), captured=_at(30))
    await _change(session, source, _at(0))
    await session.commit()

    for rev in (before, in_flight):
        r = await client.get(
            f"/dashboard/source-revisions/{rev.source_revision_id}", headers=_HEADERS
        )
        assert "fetch settings changed" not in r.text
