"""The dispatch log, ``/dashboard/notifications/log`` (archiver#369, D6; #632).

F3's parity evidence: every composed row, newest first, filterable by mode,
status, event, item title and item. A filter the page doesn't know is ignored,
never a 422 (the dashboard clamps). It reads only: no Notifier call, no write.
Since #632 the filters apply themselves (htmx swaps ``#log-results``); the
browser tier pins the swap, these pin the markup it relies on.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from ulid import ULID

from src.api.deps import get_notifier
from src.api.main import app
from src.core.models import InfoItem, NotificationDispatch, NotificationSubscription
from tests.core.notifier.fake import FakeNotifier

_HEADERS = {"X-ExeDev-UserID": "ext-log", "X-ExeDev-Email": "log@example.com"}
CHANNEL = "01M5APS9R7A0QEDB9522MRA4CT"
AT = datetime(2026, 11, 1, 12, 0, tzinfo=UTC)
LOG = "/dashboard/notifications/log"


async def _seed(session):
    item = InfoItem(name="Logged item")
    other = InfoItem(name="Other item")
    sub = NotificationSubscription(
        title="Ops channel", scope="global", events=["watch_error"], remote_channel_id=CHANNEL
    )
    session.add_all([item, other, sub])
    await session.flush()
    rows = []
    for i, (event, mode, status, target, extra) in enumerate(
        [
            ("change_detected", "shadow", "shadow", item, {}),
            (
                "watch_error",
                "send",
                "sent",
                item,
                {"notifier_dispatch_id": "01M5DISPATCH0000000000000A"},
            ),
            ("watch_error", "send", "failed", other, {"reason": "slack: 404"}),
            ("watch_error", "shadow", "shadow", item, {"reminder": 1, "reminded_at": AT}),
        ]
    ):
        event_id = str(ULID())
        row = NotificationDispatch(
            event_id=event_id,
            event_type=event,
            subscription_id=sub.id,
            info_item_id=target.info_item_id,
            remote_channel_id=CHANNEL,
            occurred_at=AT,
            fact={"event_type": event},
            title=f"title {i} <b>",
            body=f"body {i}",
            mode=mode,
            status=status,
            idempotency_key=event_id,
            created_at=AT + timedelta(minutes=i),
            **extra,
        )
        session.add(row)
        rows.append(row)
    await session.flush()
    return item, other, sub, rows


def _titles(text: str) -> list[str]:
    return [t for t in (f"title {i} &lt;b&gt;" for i in range(4)) if t in text]


@pytest.mark.asyncio
async def test_every_row_newest_first(client, session):
    item, _, sub, rows = await _seed(session)

    r = await client.get(LOG, headers=_HEADERS)

    assert r.status_code == 200
    text = r.text
    order = [text.index(f"title {i} &lt;b&gt;") for i in (3, 2, 1, 0)]
    assert order == sorted(order)
    assert f'href="/dashboard/info-items/{item.info_item_id}"' in text
    assert f'href="/dashboard/notifications/{sub.id}/edit"' in text
    assert "01M5DISPATCH0000000000000A" in text
    assert "slack: 404" in text
    assert "reminder 1" in text
    assert "4 rows" in text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("mode=send", [1, 2]),
        ("mode=shadow", [0, 3]),
        ("status=failed", [2]),
        ("event=change_detected", [0]),
        ("event=watch_error&mode=shadow", [3]),
        ("item_name=other", [2]),
        ("item_name=LOGGED%20ITEM", [0, 1, 3]),
        ("item_name=nobody", []),
        ("item_name=", [0, 1, 2, 3]),
        ("item_name=%20%20", [0, 1, 2, 3]),
        # A NUL is dropped, not bound: Postgres text refuses it (#649 CR 1).
        ("item_name=oth%00er", [2]),
        ("item_name=%00", [0, 1, 2, 3]),
        ("item_name=item&status=failed", [2]),
    ],
)
async def test_filters(client, session, query, expected):
    await _seed(session)
    r = await client.get(f"{LOG}?{query}", headers=_HEADERS)
    assert r.status_code == 200
    assert _titles(r.text) == [f"title {i} &lt;b&gt;" for i in expected]


@pytest.mark.asyncio
async def test_the_item_filter(client, session):
    _, other, _, _ = await _seed(session)
    r = await client.get(f"{LOG}?item={other.info_item_id}", headers=_HEADERS)
    assert _titles(r.text) == ["title 2 &lt;b&gt;"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "query", ["mode=loud", "status=queued", "event=check_rejected", "item=x", "item_name="]
)
async def test_an_unknown_filter_is_ignored_not_refused(client, session, query):
    await _seed(session)
    r = await client.get(f"{LOG}?{query}", headers=_HEADERS)
    assert r.status_code == 200
    assert len(_titles(r.text)) == 4


@pytest.mark.asyncio
async def test_an_item_name_matching_two_items_keeps_both(client, session):
    """Both "Logged item" and "Other item" match; a third, unmatched item's row
    must go, or the filter could be ignored and this would still pass (CR 2)."""
    _, _, sub, rows = await _seed(session)
    stranger = InfoItem(name="Unmatched thing")
    session.add(stranger)
    await session.flush()
    event_id = str(ULID())
    session.add(
        NotificationDispatch(
            event_id=event_id,
            event_type="watch_error",
            subscription_id=sub.id,
            info_item_id=stranger.info_item_id,
            remote_channel_id=CHANNEL,
            occurred_at=AT,
            fact={"event_type": "watch_error"},
            title="the stranger's row",
            body="body",
            mode="send",
            status="sent",
            idempotency_key=event_id,
            created_at=AT,
        )
    )
    await session.flush()

    r = await client.get(f"{LOG}?item_name=ITEM", headers=_HEADERS)

    assert _titles(r.text) == [f"title {i} &lt;b&gt;" for i in (0, 1, 2, 3)]
    assert "the stranger" not in r.text
    assert "5 rows" in (await client.get(LOG, headers=_HEADERS)).text


@pytest.mark.asyncio
async def test_item_and_item_name_are_anded(client, session):
    item, other, _, _ = await _seed(session)
    r = await client.get(f"{LOG}?item={other.info_item_id}&item_name=logged", headers=_HEADERS)
    assert _titles(r.text) == []
    r = await client.get(f"{LOG}?item={item.info_item_id}&item_name=logged", headers=_HEADERS)
    assert _titles(r.text) == [f"title {i} &lt;b&gt;" for i in (0, 1, 3)]


@pytest.mark.asyncio
async def test_a_url_item_filter_survives_a_live_filter(client, session):
    """``item`` left the form (#632) but stays a URL parameter: a hidden input
    carries it, so changing a select keeps it."""
    _, other, _, _ = await _seed(session)
    r = await client.get(f"{LOG}?item={other.info_item_id}", headers=_HEADERS)
    form = _form(r.text)
    assert f'<input type="hidden" name="item" value="{other.info_item_id}">' in form
    assert "Item id" not in form
    assert 'name="item"' not in _form((await client.get(LOG, headers=_HEADERS)).text)


@pytest.mark.asyncio
async def test_the_pagination_links_carry_item_name_encoded(client, session):
    await _seed(session)
    r = await client.get(f"{LOG}?limit=1&item_name=logged%20item", headers=_HEADERS)
    assert "offset=1&amp;item_name=logged+item" in r.text
    assert 'value="logged item"' in _form(r.text)
    assert re.search(r'item_name=logged\+item" class="btn btn--secondary">Next', r.text)
    r = await client.get(f"{LOG}?limit=1&offset=1", headers=_HEADERS)
    assert re.search(r'offset=0" class="btn btn--secondary">← Previous', r.text)
    assert "btn--ghost" not in _main(r.text)


def _main(text: str) -> str:
    return text.split('id="main-content"', 1)[1]


def _form(text: str) -> str:
    return re.search(r'<form class="filter-card".*?</form>', text, re.S).group(0)


def _results(text: str) -> str:
    """``#log-results``: the part the live filter swaps."""
    start = text.index('<div id="log-results"')
    return text[start : text.index("<!-- /#log-results -->", start)]


def _log_headers(text: str) -> list[str]:
    return re.findall(r'<th class="data-table__th"[^>]*>([^<]+)</th>', text)


@pytest.mark.asyncio
async def test_the_columns_in_order(client, session):
    await _seed(session)
    r = await client.get(LOG, headers=_HEADERS)
    assert _log_headers(r.text) == [
        "Recorded (UTC)",
        "Occurred (UTC)",
        "Item",
        "Event",
        "Subscription",
        "Mode",
        "Status",
        "Notification",
    ]
    for label in ("Recorded (UTC)", "Occurred (UTC)"):
        assert re.search(rf'<th class="data-table__th" title="[^"]+">{re.escape(label)}<', r.text)


@pytest.mark.asyncio
async def test_occurred_is_its_own_cell(client, session):
    _, _, _, rows = await _seed(session)
    r = await client.get(f"{LOG}?status=failed", headers=_HEADERS)
    cells = re.findall(r"<td[^>]*>\s*(.*?)\s*</td>", _results(r.text), re.S)
    assert cells[0] == "2026-11-01 12:02:00"
    assert cells[1] == "2026-11-01 12:00:00"
    assert "<div>occurred" not in r.text


@pytest.mark.asyncio
async def test_no_shadow_guidance_and_a_secondary_header_button(client, session):
    await _seed(session)
    r = await client.get(LOG, headers=_HEADERS)
    h1 = r.text.index("<h1")
    intro = r.text[h1 : r.text.index('<form class="filter-card"', h1)]
    assert "One row per fact and subscription that hears it" in intro
    assert "Watcher" not in intro and "cutover" not in intro and "<strong>" not in intro
    assert '<a href="/dashboard/notifications/" class="btn btn--secondary">Subscriptions</a>' in (
        r.text
    )


@pytest.mark.asyncio
async def test_the_form_filters_live_and_still_submits_without_js(client, session):
    await _seed(session)
    r = await client.get(LOG, headers=_HEADERS)
    form = _form(r.text)
    opening = form[: form.index(">") + 1]
    assert 'method="GET"' in opening and f'action="{LOG}"' in opening
    for attr in (
        f'hx-get="{LOG}"',
        'hx-target="#log-results"',
        'hx-select="#log-results"',
        'hx-swap="outerHTML"',
        'hx-push-url="true"',
        'hx-sync="this:replace"',
    ):
        assert attr in opening, attr
    trigger = re.search(r'hx-trigger="([^"]+)"', opening).group(1)
    assert "submit" in trigger
    assert "change[" in trigger
    assert "input changed delay:300ms from:#log-item-name" in trigger
    # Blank fields leave the request, so the pushed URL names only the filters set.
    assert re.search(r'hx-on::config-request="[^"]*formData[^"]*\.delete\(', opening)
    noscript = r'<noscript>\s*<button type="submit"[^>]*>Filter</button>\s*</noscript>'
    assert re.search(noscript, form)
    assert 'id="log-item-name" type="search" name="item_name"' in form and "Item title" in form
    # The form sits outside what the swap replaces: focus and caret survive.
    assert "<form" not in _results(r.text)


@pytest.mark.asyncio
async def test_the_count_is_announced_from_a_region_the_swap_keeps(client, session):
    """CR 1: a region a swap inserts isn't reliably announced, so the count's
    live region sits outside ``#log-results`` and only its text is swapped."""
    await _seed(session)
    r = await client.get(f"{LOG}?status=failed", headers=_HEADERS)
    assert '<p id="log-announce" class="sr-only" aria-live="polite">1 row</p>' in r.text
    assert "log-announce" not in _results(r.text)
    opening = _form(r.text)[: _form(r.text).index(">") + 1]
    assert 'hx-select-oob="#log-announce:innerHTML"' in opening


@pytest.mark.asyncio
async def test_clear_rides_inside_the_results_so_a_swap_shows_or_hides_it(client, session):
    """The Clear link is in ``#log-results`` (#632): each swap brings it in step."""
    await _seed(session)
    clear = f'<a href="{LOG}" class="btn btn--secondary">Clear filters</a>'
    assert clear not in (await client.get(LOG, headers=_HEADERS)).text
    for query in ("mode=send", "item_name=x", "item_name=nobody"):
        r = await client.get(f"{LOG}?{query}", headers=_HEADERS)
        assert clear in _results(r.text), query
    assert clear not in (await client.get(f"{LOG}?item_name=%20", headers=_HEADERS)).text


@pytest.mark.asyncio
async def test_a_deleted_subscription_reads_as_deleted(client, session):
    _, _, sub, rows = await _seed(session)
    await session.delete(sub)
    await session.flush()
    for row in rows:
        await session.refresh(row)
    r = await client.get(LOG, headers=_HEADERS)
    assert "deleted" in r.text


@pytest.mark.asyncio
async def test_pagination_clamps(client, session):
    await _seed(session)
    r = await client.get(f"{LOG}?limit=2&offset=-5", headers=_HEADERS)
    assert r.status_code == 200
    assert _titles(r.text) == ["title 2 &lt;b&gt;", "title 3 &lt;b&gt;"]
    assert "offset=2" in r.text


@pytest.mark.asyncio
async def test_it_reads_only(client, session):
    await _seed(session)
    notifier = FakeNotifier()
    app.dependency_overrides[get_notifier] = lambda: notifier
    before = await session.scalar(select(func.count()).select_from(NotificationDispatch))
    r = await client.get(LOG, headers=_HEADERS)
    assert r.status_code == 200
    assert notifier.calls == []
    assert await session.scalar(select(func.count()).select_from(NotificationDispatch)) == before


@pytest.mark.asyncio
async def test_the_list_page_links_the_log(client):
    r = await client.get("/dashboard/notifications/", headers=_HEADERS)
    assert f'href="{LOG}"' in r.text
