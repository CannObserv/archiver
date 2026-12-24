"""Tests for /dashboard/domains/ routes (#49)."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from urllib.parse import parse_qsl

import pytest
from sqlalchemy import select
from ulid import ULID

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    NotificationSubscription,
)
from src.core.models.domain import Domain
from src.core.services import fetch_policy
from src.core.services.registry_announcement import INFO_REGISTRY_TOPIC

_HEADERS = {"X-ExeDev-UserID": "ext-dom", "X-ExeDev-Email": "dom@example.com"}


def _make_domain(name: str, **kwargs) -> Domain:
    return Domain(name=name, **kwargs)


def _make_source(url: str, domain_name: str) -> InfoSource:
    return InfoSource(
        url=url,
        source_specs=[
            {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
        ],
        domain_name=domain_name,
    )


# ---------------------------------------------------------------------------
# List
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_domain_list_200(client):
    r = await client.get("/dashboard/domains/", headers=_HEADERS)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


@pytest.mark.asyncio
async def test_domain_list_unauthenticated_redirects(client):
    r = await client.get("/dashboard/domains/", follow_redirects=False)
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_domain_list_shows_domains(client, session):
    domain = _make_domain("list-check.example.com")
    session.add(domain)
    await session.flush()

    r = await client.get("/dashboard/domains/", headers=_HEADERS)
    assert r.status_code == 200
    assert "list-check.example.com" in r.text


@pytest.mark.asyncio
async def test_domain_list_shows_source_count(client, session):
    domain = _make_domain("src-count.example.com")
    session.add(domain)
    await session.flush()
    src = _make_source("https://src-count.example.com/a", "src-count.example.com")
    session.add(src)
    await session.flush()

    r = await client.get("/dashboard/domains/", headers=_HEADERS)
    assert r.status_code == 200
    assert "src-count.example.com" in r.text


# ---------------------------------------------------------------------------
# List: live filters, Items column, sort, status (#645)
# ---------------------------------------------------------------------------

LIST = "/dashboard/domains/"


def _results(text: str) -> str:
    """``#domain-results``: the part the live filter swaps."""
    start = text.index('<div id="domain-results"')
    return text[start : text.index("<!-- /#domain-results -->", start)]


def _form(text: str) -> str:
    return re.search(r'<form class="filter-card".*?</form>', text, re.S).group(0)


def _listed(text: str) -> list[str]:
    """Domain names in table order."""
    tbody = re.search(r"<tbody>.*?</tbody>", _results(text), re.S)
    return re.findall(r'<a href="/dashboard/domains/([^"?]+)">', tbody.group(0) if tbody else "")


def _headers(text: str) -> list[str]:
    cells = re.findall(r"<th\b[^>]*>(.*?)</th>", _results(text), re.S)
    return [re.sub(r"<[^>]+>|[▲▼]", "", c).strip() for c in cells]


def _row_cells(text: str, name: str) -> list[str]:
    row = re.search(
        rf'<tr>\s*<td[^>]*>\s*<a href="/dashboard/domains/{re.escape(name)}">.*?</tr>',
        _results(text),
        re.S,
    ).group(0)
    return [
        re.sub(r"<[^>]+>", "", c).strip() for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
    ]


def _sort_link(text: str) -> str:
    th = re.search(r"<th\b[^>]*aria-sort[^>]*>.*?</th>", _results(text), re.S).group(0)
    href = re.search(r'<a href="([^"]+)"', th).group(1).replace("&amp;", "&")
    assert href.startswith(LIST), href
    return href.removeprefix(LIST)


async def _domains(session, *names: str, **kwargs) -> None:
    session.add_all([_make_domain(n, **kwargs) for n in names])
    await session.flush()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("q", "expected"),
    [
        ("q-chk", ["alpha.q-chk.example", "beta.q-chk.example"]),
        ("ALPHA.Q-CHK", ["alpha.q-chk.example"]),
        ("  beta  ", ["beta.q-chk.example"]),
        ("https://Alpha.Q-chk.example/laws?x=1", ["alpha.q-chk.example"]),
        ("http://beta.q-chk.example:8080", ["beta.q-chk.example"]),
        ("%", []),
        ("_", []),
        # A NUL is dropped, not bound: Postgres text refuses it (#649 CR 1).
        ("alpha\x00.q-chk", ["alpha.q-chk.example"]),
        ("https://beta.q-chk\x00.example/", ["beta.q-chk.example"]),
    ],
)
async def test_q_is_a_case_insensitive_substring_and_a_url_reduces_to_its_host(
    client, session, q, expected
):
    await _domains(session, "alpha.q-chk.example", "beta.q-chk.example", "gamma.other.example")
    r = await client.get(LIST, params={"q": q}, headers=_HEADERS)
    assert r.status_code == 200
    assert _listed(r.text) == expected


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["https://[q-chk/", "https://:80/"])
async def test_a_url_with_no_host_falls_back_to_the_raw_text(client, session, q):
    """``source_hostname`` raises on one and returns None on the other (pre-flight)."""
    await _domains(session, "alpha.q-chk.example")
    r = await client.get(LIST, params={"q": q}, headers=_HEADERS)
    assert r.status_code == 200
    assert _listed(r.text) == []
    assert "No domains match." in _results(r.text)
    assert "No domains registered yet" not in r.text


@pytest.mark.asyncio
async def test_no_match_says_so_with_clear_and_an_empty_registry_keeps_its_copy(client, session):
    r = await client.get(LIST, headers=_HEADERS)
    assert "No domains registered yet" in r.text
    assert "Clear filters" not in r.text

    await _domains(session, "alpha.q-chk.example")
    r = await client.get(f"{LIST}?q=nobody", headers=_HEADERS)
    results = _results(r.text)
    assert "No domains match." in results
    assert "No domains registered yet" not in r.text
    assert re.search(r'<a href="[^"]*" class="btn btn--secondary">Clear filters</a>', results)
    assert "Clear filters" not in _results((await client.get(LIST, headers=_HEADERS)).text)


@pytest.mark.asyncio
async def test_the_columns_are_domain_sources_items_status(client, session):
    """Created is gone (#645); the detail page still shows it."""
    await _domains(session, "cols.example.com")
    r = await client.get(LIST, headers=_HEADERS)
    assert _headers(r.text) == ["Domain", "Sources", "Items", "Status"]
    assert "Created" not in _results(r.text)


async def _items_fixture(session, host: str) -> None:
    """Two sources on ``host``: one item bound through both, active on one
    (counts once), one archived item (counts), one item whose only binding is
    deactivated (doesn't), one item on another host (doesn't).

    ``uq_info_item_sources_active`` allows one active binding per item, so two
    active bindings can't be built; the route's DISTINCT keeps the count right
    if that is ever relaxed, as the detail page's semi-join does.
    """
    await _domains(session, host, "elsewhere.example.com")
    s1, s2 = _make_source(f"https://{host}/1", host), _make_source(f"https://{host}/2", host)
    away = _make_source("https://elsewhere.example.com/x", "elsewhere.example.com")
    twice, archived = _make_item("bound twice"), _make_item("archived one")
    archived.archived_at = datetime.now(UTC)
    retired, other = _make_item("retired binding"), _make_item("on another host")
    session.add_all([s1, s2, away, twice, archived, retired, other])
    await session.flush()
    session.add_all(
        [
            _bind(twice, s1),
            InfoItemSource(
                info_item_id=twice.info_item_id,
                info_source_id=s2.info_source_id,
                deactivated_at=datetime.now(UTC),
            ),
            _bind(archived, s2),
            _bind(other, away),
            InfoItemSource(
                info_item_id=retired.info_item_id,
                info_source_id=s1.info_source_id,
                deactivated_at=datetime.now(UTC),
            ),
        ]
    )
    await session.flush()


@pytest.mark.asyncio
async def test_the_items_count_equals_the_detail_heading(client, session):
    host = "items-col.example.com"
    await _items_fixture(session, host)

    r = await client.get(LIST, headers=_HEADERS)
    name, sources, items, _status = _row_cells(r.text, host)
    assert (name, sources, items) == (host, "2", "2")
    assert _row_cells(r.text, "elsewhere.example.com")[2] == "1"

    detail = await client.get(f"/dashboard/domains/{host}", headers=_HEADERS)
    assert f"Information Items ({items})" in detail.text


@pytest.mark.asyncio
async def test_a_domain_with_no_items_counts_zero(client, session):
    await _domains(session, "zero-items.example.com")
    r = await client.get(LIST, headers=_HEADERS)
    assert _row_cells(r.text, "zero-items.example.com")[1:3] == ["0", "0"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ("", ["a.sort-chk.example", "b.sort-chk.example", "c.sort-chk.example"]),
        ("&dir=asc", ["a.sort-chk.example", "b.sort-chk.example", "c.sort-chk.example"]),
        ("&dir=desc", ["c.sort-chk.example", "b.sort-chk.example", "a.sort-chk.example"]),
        ("&sort=name&dir=desc", ["c.sort-chk.example", "b.sort-chk.example", "a.sort-chk.example"]),
        ("&sort=created", ["a.sort-chk.example", "b.sort-chk.example", "c.sort-chk.example"]),
        ("&dir=sideways", ["a.sort-chk.example", "b.sort-chk.example", "c.sort-chk.example"]),
    ],
)
async def test_sort_defaults_ascending_and_ignores_unknown_values(client, session, query, expected):
    await _domains(session, "b.sort-chk.example", "c.sort-chk.example", "a.sort-chk.example")
    r = await client.get(f"{LIST}?q=sort-chk{query}", headers=_HEADERS)
    assert r.status_code == 200
    assert _listed(r.text) == expected
    descending = expected[0].startswith("c.")
    th = re.search(r"<th\b[^>]*aria-sort=\"(\w+)\"", r.text).group(1)
    assert th == ("descending" if descending else "ascending")


@pytest.mark.asyncio
async def test_the_header_link_flips_dir_and_keeps_the_filters(client, session):
    await _domains(session, "a.sort-chk.example")
    r = await client.get(f"{LIST}?q=sort-chk&status=active", headers=_HEADERS)
    href = _sort_link(r.text)
    assert dict(parse_qsl(href[1:])) == {
        "q": "sort-chk",
        "status": "active",
        "sort": "name",
        "dir": "desc",
    }
    r = await client.get(f"{LIST}{href}", headers=_HEADERS)
    # Back to the default order: the default sort leaves the URL.
    assert dict(parse_qsl(_sort_link(r.text)[1:])) == {"q": "sort-chk", "status": "active"}
    # The indicator is decoration; aria-sort is what assistive tech reads.
    th = re.search(r"<th\b[^>]*aria-sort[^>]*>.*?</th>", _results(r.text), re.S).group(0)
    assert re.search(r'<span aria-hidden="true">▼</span>', th)


@pytest.mark.asyncio
async def test_the_form_carries_a_non_default_sort_as_hidden_inputs(client, session):
    await _domains(session, "a.sort-chk.example")
    form = _form((await client.get(f"{LIST}?dir=desc", headers=_HEADERS)).text)
    assert '<input type="hidden" name="sort" value="name">' in form
    assert '<input type="hidden" name="dir" value="desc">' in form
    form = _form((await client.get(f"{LIST}?dir=asc", headers=_HEADERS)).text)
    assert 'type="hidden"' not in form


@pytest.mark.asyncio
async def test_clear_filters_keeps_the_sort(client, session):
    """Clear drops the filters, not the order (docs/DOMAIN_PAGES.md)."""
    await _domains(session, "a.clr-chk.example")
    clear = r'<a href="([^"]*)" class="btn btn--secondary">Clear filters</a>'
    r = await client.get(f"{LIST}?q=clr-chk&dir=desc", headers=_HEADERS)
    assert re.search(clear, _results(r.text)).group(1) == f"{LIST}?sort=name&amp;dir=desc"
    r = await client.get(f"{LIST}?q=clr-chk", headers=_HEADERS)
    assert re.search(clear, _results(r.text)).group(1) == LIST


@pytest.mark.asyncio
async def test_pagination_carries_q_status_sort_and_dir(client, session):
    await _domains(session, "a.pg-chk.example", "b.pg-chk.example", "c.pg-chk.example")
    r = await client.get(
        f"{LIST}?q=pg-chk&status=active&dir=desc&limit=1&offset=1", headers=_HEADERS
    )
    assert _listed(r.text) == ["b.pg-chk.example"]
    links = re.findall(r'<a href="\?([^"]+)" class="btn btn--secondary">', _results(r.text))
    pages = [dict(parse_qsl(h.replace("&amp;", "&"))) for h in links]
    filters = {"q": "pg-chk", "status": "active", "sort": "name", "dir": "desc"}
    assert {**filters, "limit": "1", "offset": "0"} in pages
    assert {**filters, "limit": "1", "offset": "2"} in pages


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("query", "expected"),
    [
        (
            "",
            [
                "arch.st-chk.example",
                "both.st-chk.example",
                "live.st-chk.example",
                "off.st-chk.example",
            ],
        ),
        ("status=active", ["live.st-chk.example"]),
        ("status=paused", ["off.st-chk.example"]),
        # archiver#647: the pre-"paused" value is still honoured.
        ("status=inactive", ["off.st-chk.example"]),
        ("status=archived", ["arch.st-chk.example", "both.st-chk.example"]),
        (
            "status=bogus",
            [
                "arch.st-chk.example",
                "both.st-chk.example",
                "live.st-chk.example",
                "off.st-chk.example",
            ],
        ),
        # The pre-#645 parameter is still honoured, on the badge's meaning.
        ("is_active=true", ["live.st-chk.example"]),
        ("is_active=false", ["off.st-chk.example"]),
        ("status=archived&is_active=true", ["arch.st-chk.example", "both.st-chk.example"]),
    ],
)
async def test_status_values_match_the_badges(client, session, query, expected):
    now = datetime.now(UTC)
    session.add_all(
        [
            _make_domain("live.st-chk.example"),
            _make_domain("off.st-chk.example", is_active=False),
            _make_domain("arch.st-chk.example", archived_at=now),
            _make_domain("both.st-chk.example", is_active=False, archived_at=now),
        ]
    )
    await session.flush()
    r = await client.get(f"{LIST}?q=st-chk&{query}", headers=_HEADERS)
    assert r.status_code == 200
    assert _listed(r.text) == expected


@pytest.mark.asyncio
async def test_the_status_select_offers_the_badge_values(client, session):
    form = _form((await client.get(f"{LIST}?is_active=false", headers=_HEADERS)).text)
    options = re.findall(r'<option value="(\w*)"( selected)?>(\w+)</option>', form)
    assert [(v, label) for v, _, label in options] == [
        ("", "All"),
        ("active", "Active"),
        ("paused", "Paused"),
        ("archived", "Archived"),
    ]
    assert [v for v, sel, _ in options if sel] == ["paused"]
    assert 'name="is_active"' not in form
    assert "onchange" not in form


@pytest.mark.asyncio
async def test_the_form_filters_live_and_still_submits_without_js(client, session):
    await _domains(session, "form.example.com")
    r = await client.get(f"{LIST}?q=form", headers=_HEADERS)
    form = _form(r.text)
    opening = form[: form.index(">") + 1]
    assert 'method="GET"' in opening and f'action="{LIST}"' in opening
    for attr in (
        f'hx-get="{LIST}"',
        'hx-target="#domain-results"',
        'hx-select="#domain-results"',
        'hx-swap="outerHTML"',
        'hx-push-url="true"',
        'hx-sync="this:replace"',
        'hx-select-oob="#domain-announce:innerHTML"',
    ):
        assert attr in opening, attr
    trigger = re.search(r'hx-trigger="([^"]+)"', opening).group(1)
    assert "submit" in trigger and "change[" in trigger
    assert "input changed delay:300ms from:#domain-q" in trigger
    assert re.search(r'hx-on::config-request="[^"]*formData[^"]*\.delete\(', opening)
    assert re.search(r'<noscript>\s*<button type="submit"[^>]*>Filter</button>\s*</noscript>', form)
    assert 'id="domain-q" type="search" name="q" value="form"' in form
    assert "<form" not in _results(r.text)


@pytest.mark.asyncio
async def test_the_count_is_announced_from_a_region_the_swap_keeps(client, session):
    await _domains(session, "a.ann-chk.example", "b.ann-chk.example", "x.other.example")
    r = await client.get(f"{LIST}?q=ann-chk", headers=_HEADERS)
    assert '<p id="domain-announce" class="sr-only" aria-live="polite">2 domains</p>' in r.text
    assert "domain-announce" not in _results(r.text)
    r = await client.get(f"{LIST}?q=a.ann-chk", headers=_HEADERS)
    assert ">1 domain</p>" in r.text


# ---------------------------------------------------------------------------
# Detail
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_domain_detail_200(client, session):
    domain = _make_domain("detail.example.com")
    session.add(domain)
    await session.flush()

    r = await client.get("/dashboard/domains/detail.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "detail.example.com" in r.text


@pytest.mark.asyncio
async def test_domain_detail_404_when_absent(client):
    r = await client.get("/dashboard/domains/no-such.example.com", headers=_HEADERS)
    assert r.status_code == 404
    assert "text/html" in r.headers["content-type"]


@pytest.mark.asyncio
async def test_domain_detail_shows_linked_sources(client, session):
    domain = _make_domain("linked.example.com")
    session.add(domain)
    await session.flush()
    src = _make_source("https://linked.example.com/page", "linked.example.com")
    session.add(src)
    await session.flush()

    r = await client.get("/dashboard/domains/linked.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "https://linked.example.com/page" in r.text
    # External-open affordance is a shared "Open ↗" button (modeled on Copy).
    assert 'href="https://linked.example.com/page"' in r.text
    assert ">Open ↗</a>" in r.text


@pytest.mark.asyncio
async def test_domain_detail_shows_source_count_in_heading(client, session):
    """Related-collection tables carry the row count in the <h2> (#82, docs/SCREENS.md)."""
    session.add(_make_domain("count-head.example.com"))
    await session.flush()
    for i in range(3):
        session.add(_make_source(f"https://count-head.example.com/{i}", "count-head.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/count-head.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "Information Sources (3)" in r.text


@pytest.mark.asyncio
async def test_domain_detail_source_count_is_total_not_page(client, session):
    """Count is a route COUNT over all rows, not the current page's length (#82)."""
    session.add(_make_domain("count-page.example.com"))
    await session.flush()
    for i in range(3):
        session.add(_make_source(f"https://count-page.example.com/{i}", "count-page.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/count-page.example.com?limit=2", headers=_HEADERS)
    assert r.status_code == 200
    # Page shows 2 rows but the heading must report the full total.
    assert "Information Sources (3)" in r.text


@pytest.mark.asyncio
async def test_domain_detail_source_pages_partition_tied_rows(client, session):
    """Tied ``created_at`` breaks by ``info_source_id DESC``, so two pages neither
    skip nor repeat a row (archiver#149). Rows go in ascending-id order, so heap
    order - what an untiebroken sort returns - is the reverse of the rule."""
    host = "tie-page.example.com"
    session.add(_make_domain(host))
    await session.flush()
    stamp = datetime(2026, 1, 1, tzinfo=UTC)
    ids = sorted(ULID() for _ in range(4))
    for i in ids:
        src = _make_source(f"https://{host}/s-{i}", host)
        src.info_source_id, src.created_at = i, stamp
        session.add(src)
        await session.flush()

    def urls(html: str) -> list[str]:
        return list(dict.fromkeys(re.findall(rf"https://{re.escape(host)}/s-\w+", html)))

    pages = []
    for offset in (0, 2):
        r = await client.get(f"/dashboard/domains/{host}?limit=2&offset={offset}", headers=_HEADERS)
        assert r.status_code == 200
        pages.append(urls(r.text))
    assert pages == [
        [f"https://{host}/s-{i}" for i in sorted(ids, reverse=True)[:2]],
        [f"https://{host}/s-{i}" for i in sorted(ids, reverse=True)[2:]],
    ]


@pytest.mark.asyncio
async def test_domain_detail_source_count_zero(client, session):
    """Empty state still reports a count (#82)."""
    session.add(_make_domain("count-zero.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/count-zero.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "Information Sources (0)" in r.text


@pytest.mark.asyncio
async def test_domain_detail_offset_past_end_no_contradiction(client, session):
    """Overshot offset: the empty state must not claim the domain has no sources
    while the heading reports a nonzero count (CR round 7, finding 1)."""
    session.add(_make_domain("count-over.example.com"))
    await session.flush()
    for i in range(3):
        session.add(_make_source(f"https://count-over.example.com/{i}", "count-over.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/count-over.example.com?offset=999", headers=_HEADERS)
    assert r.status_code == 200
    assert "Information Sources (3)" in r.text
    # The "none registered" copy is reserved for a genuinely empty collection.
    assert "No Information Sources registered for this domain yet" not in r.text
    assert "No sources on this page" in r.text
    # Offers a way back to a populated page. Since #176 the link carries both
    # tables' windows and resets only the source offset; `&` autoescapes.
    assert "item_offset=0&amp;offset=0" in r.text


@pytest.mark.asyncio
async def test_domain_detail_empty_collection_keeps_registered_copy(client, session):
    """A genuinely empty collection keeps the original empty-state wording."""
    session.add(_make_domain("count-none.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/count-none.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "No Information Sources registered for this domain yet" in r.text
    assert "No sources on this page" not in r.text


@pytest.mark.asyncio
async def test_domain_detail_pagination_next_prev(client, session):
    """Pagination nav reflects position: page 1 of 3 offers Next, the last page
    offers only Previous. `has_more` comes from the limit+1 probe, kept separate
    from the heading COUNT so it stays snapshot-consistent (CR round 8)."""
    session.add(_make_domain("pager.example.com"))
    await session.flush()
    for i in range(3):
        session.add(_make_source(f"https://pager.example.com/{i}", "pager.example.com"))
    await session.flush()

    first = await client.get("/dashboard/domains/pager.example.com?limit=2", headers=_HEADERS)
    assert first.status_code == 200
    assert "Next →" in first.text
    assert "← Previous" not in first.text

    last = await client.get(
        "/dashboard/domains/pager.example.com?limit=2&offset=2", headers=_HEADERS
    )
    assert last.status_code == 200
    assert "Next →" not in last.text
    assert "← Previous" in last.text


@pytest.mark.asyncio
async def test_domain_detail_uses_entity_card_eyebrow(client, session):
    """Domain detail converges on the entity-card + eyebrow header (#82)."""
    session.add(_make_domain("card.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/card.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert 'class="eyebrow">Domain<' in r.text
    assert "entity-card__header" in r.text
    # Header action slot is gone — Archive/Restore moved to the danger zone.
    assert "entity-section__header" not in r.text


@pytest.mark.asyncio
async def test_domain_detail_archive_in_danger_zone(client, session):
    """Active domain: Archive action lives in a danger-zone block (#82)."""
    session.add(_make_domain("dz-active.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/dz-active.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "danger-zone" in r.text
    assert "/dashboard/domains/dz-active.example.com/archive" in r.text
    # Archiving suspends the host as Pause does, so it says so too (#714).
    assert "nothing on it is checked or retrieved until you restore it" in " ".join(r.text.split())


@pytest.mark.asyncio
async def test_domain_archive_confirm_is_static(client, session):
    """The Archive confirm message is static — the domain name is not spliced
    into the onclick JS (names are unvalidated; avoid injection) (#78 CR8)."""
    # A crafted name with a quote would break an interpolated confirm() string.
    session.add(_make_domain("ev'il.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/ev'il.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "confirm('Archive this domain?')" in r.text
    assert "Archive ev'il.example.com?" not in r.text


@pytest.mark.asyncio
async def test_domain_detail_archived_hoists_restore_out_of_danger_zone(client, session):
    """Archived domain: Restore is hoisted next to the Status badge in the header,
    and the danger zone (Archive-only) is hidden — nothing destructive remains (#82)."""
    session.add(
        _make_domain(
            "dz-archived.example.com",
            is_active=False,
            archived_at=datetime(2026, 5, 1, tzinfo=UTC),
        )
    )
    await session.flush()

    r = await client.get("/dashboard/domains/dz-archived.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "/dashboard/domains/dz-archived.example.com/restore" in r.text
    # Restore lives up top now, not in a danger zone; the zone is archive-only.
    assert "danger-zone" not in r.text
    assert "/dashboard/domains/dz-archived.example.com/archive" not in r.text


# ---------------------------------------------------------------------------
# Archive / restore
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_archive_domain_via_dashboard(client, session):
    domain = _make_domain("arch-dash.example.com")
    session.add(domain)
    await session.flush()

    r = await client.post("/dashboard/domains/arch-dash.example.com/archive", headers=_HEADERS)
    # Expect redirect to detail or 200 partial
    assert r.status_code in (200, 303)


@pytest.mark.asyncio
async def test_restore_domain_via_dashboard(client, session):
    domain = _make_domain("restore-dash.example.com", archived_at=datetime.now(UTC))
    session.add(domain)
    await session.flush()

    r = await client.post("/dashboard/domains/restore-dash.example.com/restore", headers=_HEADERS)
    assert r.status_code in (200, 303)


# ---------------------------------------------------------------------------
# Inline notes edit
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_update_notes_returns_200_or_redirect(client, session):
    domain = _make_domain("notes-dash.example.com")
    session.add(domain)
    await session.flush()

    r = await client.post(
        "/dashboard/domains/notes-dash.example.com/notes",
        headers=_HEADERS,
        data={"notes": "my notes"},
    )
    assert r.status_code in (200, 303)


@pytest.mark.asyncio
async def test_a_nul_in_notes_is_refused_not_a_500(client, session):
    """Postgres text refuses a NUL; the error layer answers it once (#650)."""
    session.add(_make_domain("notes-nul.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/notes-nul.example.com/notes",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"notes": "before\x00after"},
    )

    assert r.status_code == 400
    assert "cannot be stored" in r.headers["HX-Trigger"]


# ---------------------------------------------------------------------------
# Header panel — Open button + notes (#176)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_domain_detail_header_has_open_button(client, session):
    """Domain has no URL column — the affordance targets https://{name} (#176)."""
    session.add(_make_domain("open-btn.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/open-btn.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert 'href="https://open-btn.example.com"' in r.text
    assert ">Open ↗</a>" in r.text


@pytest.mark.asyncio
async def test_domain_detail_notes_live_inside_header_card(client, session):
    """Notes is a row of the header .entity-card, not a sibling block below it (#176)."""
    session.add(_make_domain("notes-in-panel.example.com", notes="operator note"))
    await session.flush()

    r = await client.get("/dashboard/domains/notes-in-panel.example.com", headers=_HEADERS)
    assert r.status_code == 200
    head = r.text.index('class="entity-card"')
    notes = r.text.index('id="notes-section"')
    sources = r.text.index("Information Sources (")
    assert head < notes < sources


@pytest.mark.asyncio
async def test_domain_detail_notes_render_read_only_with_edit_button(client, session):
    """View mode: bordered read-only content + an Edit button; no bare textarea (#176)."""
    session.add(_make_domain("notes-ro.example.com", notes="read me"))
    await session.flush()

    r = await client.get("/dashboard/domains/notes-ro.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert 'x-data="domainNotes"' in r.text
    assert 'class="notes-readout"' in r.text
    # Heading carries its own class, not a borrowed .detail-grid__label.
    assert 'class="notes-heading"' in r.text
    assert "read me" in r.text
    # View mode hides on edit; edit mode hides on view — both are x-show driven.
    assert 'x-show="!editing"' in r.text
    assert 'x-show="editing"' in r.text
    assert '@click="editing = true"' in r.text


@pytest.mark.asyncio
async def test_domain_detail_notes_edit_mode_has_cancel_and_save(client, session):
    session.add(_make_domain("notes-actions.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/notes-actions.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert 'x-ref="notesBox"' in r.text
    assert ">Cancel</button>" in r.text
    assert ">Save</button>" in r.text


@pytest.mark.asyncio
async def test_domain_detail_notes_empty_state(client, session):
    """A domain with no notes still shows the read-only region, with placeholder copy."""
    session.add(_make_domain("notes-empty.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/notes-empty.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "No notes yet." in r.text


@pytest.mark.asyncio
async def test_update_notes_partial_returns_view_mode(client, session):
    """The HTMX swap returns the same read-only-first partial, not a bare form (#176)."""
    session.add(_make_domain("notes-swap.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/notes-swap.example.com/notes",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"notes": "swapped in"},
    )
    assert r.status_code == 200
    assert 'x-data="domainNotes"' in r.text
    assert "swapped in" in r.text
    # Focus-move script is emitted on the swap only (docs/SCREENS.md).
    assert 'getElementById("domain-notes-heading")' in r.text


@pytest.mark.asyncio
async def test_update_notes_htmx_carries_success_toast(client, session):
    """SCREENS.md HTMX mutations: the swap also fires a showFlash toast."""
    session.add(_make_domain("notes-toast.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/notes-toast.example.com/notes",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"notes": "toasted"},
    )
    assert r.status_code == 200
    assert "showFlash" in r.headers["HX-Trigger"]


@pytest.mark.asyncio
async def test_update_notes_without_htmx_redirects(client, session):
    """No-JS submit must land on the detail page, not on a bare fragment."""
    session.add(_make_domain("notes-nojs.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/notes-nojs.example.com/notes",
        headers=_HEADERS,
        data={"notes": "saved without js"},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard/domains/notes-nojs.example.com"

    detail = await client.get("/dashboard/domains/notes-nojs.example.com", headers=_HEADERS)
    assert "saved without js" in detail.text


@pytest.mark.asyncio
async def test_domain_detail_notes_edit_form_is_reachable_without_alpine(client, session):
    """The edit form must not be hidden by inline CSS.

    `x-show` alone leaves it visible when Alpine never runs, which is what makes
    the method/action POST fallback reachable (docs/SCREENS.md). An
    inline `display:none` would strand it — the fallback would be present in the
    markup and unusable, which is worse than not claiming one.
    """
    session.add(_make_domain("notes-nojs-form.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/notes-nojs-form.example.com", headers=_HEADERS)
    assert r.status_code == 200
    form_start = r.text.index('x-show="editing"')
    form_tag = r.text[form_start : r.text.index(">", form_start)]
    assert "display:none" not in form_tag.replace(" ", "")
    # And the fallback it protects is actually declared.
    assert 'action="/dashboard/domains/notes-nojs-form.example.com/notes"' in r.text


@pytest.mark.asyncio
async def test_domain_detail_notes_omits_focus_script_on_full_page(client, session):
    """The focus move belongs to the swap response, not the initial render."""
    session.add(_make_domain("notes-nofocus.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/notes-nofocus.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert 'getElementById("domain-notes-heading")' not in r.text


# ---------------------------------------------------------------------------
# Information Items section (#176)
# ---------------------------------------------------------------------------


def _make_item(name: str) -> InfoItem:
    return InfoItem(name=name)


def _bind(item: InfoItem, src: InfoSource) -> InfoItemSource:
    return InfoItemSource(info_item_id=item.info_item_id, info_source_id=src.info_source_id)


async def _domain_with_items(session, host: str, count: int) -> None:
    session.add(_make_domain(host))
    await session.flush()
    for i in range(count):
        src = _make_source(f"https://{host}/{i}", host)
        item = _make_item(f"{host} item {i}")
        session.add_all([src, item])
        await session.flush()
        session.add(_bind(item, src))
    await session.flush()


@pytest.mark.asyncio
async def test_domain_detail_lists_information_items(client, session):
    await _domain_with_items(session, "items-list.example.com", 2)

    r = await client.get("/dashboard/domains/items-list.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "items-list.example.com item 0" in r.text
    assert "items-list.example.com item 1" in r.text


@pytest.mark.asyncio
async def test_domain_detail_badges_an_archived_item(client, session):
    """archiver#361 CR 2: the host's item table marks an archived item, as the
    item list and the item page do."""
    host = "items-archived.example.com"
    await _domain_with_items(session, host, 2)
    item = (
        await session.execute(select(InfoItem).where(InfoItem.name == f"{host} item 1"))
    ).scalar_one()
    item.archived_at = datetime.now(UTC)
    await session.flush()

    r = await client.get(f"/dashboard/domains/{host}", headers=_HEADERS)

    assert r.text.count('<span class="badge badge--warning">archived</span>') == 1


@pytest.mark.asyncio
async def test_domain_detail_sections_run_header_subscriptions_items_sources(client, session):
    """archiver#647: subscriptions sit between the header card and the items."""
    await _domain_with_items(session, "items-order.example.com", 1)

    r = await client.get("/dashboard/domains/items-order.example.com", headers=_HEADERS)
    assert r.status_code == 200
    marks = [
        'id="policy-section"',
        "Notification subscriptions (",
        "Information Items (",
        "Information Sources (",
        "danger-zone",
    ]
    assert [r.text.index(m) for m in marks] == sorted(r.text.index(m) for m in marks)


@pytest.mark.asyncio
async def test_domain_detail_item_count_is_total_not_page(client, session):
    """Heading count is a route COUNT over all rows, not the page's length.

    docs/SCREENS.md § Related-collection tables.
    """
    await _domain_with_items(session, "items-count.example.com", 3)

    r = await client.get(
        "/dashboard/domains/items-count.example.com?item_limit=2", headers=_HEADERS
    )
    assert r.status_code == 200
    assert "Information Items (3)" in r.text


@pytest.mark.asyncio
async def test_domain_detail_items_exclude_deactivated_bindings(client, session):
    """Only the active binding counts — a superseded primary is succession history."""
    session.add(_make_domain("items-deact.example.com"))
    await session.flush()
    src = _make_source("https://items-deact.example.com/a", "items-deact.example.com")
    item = _make_item("retired binding item")
    session.add_all([src, item])
    await session.flush()
    session.add(
        InfoItemSource(
            info_item_id=item.info_item_id,
            info_source_id=src.info_source_id,
            deactivated_at=datetime.now(UTC),
        )
    )
    await session.flush()

    r = await client.get("/dashboard/domains/items-deact.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "Information Items (0)" in r.text
    assert "retired binding item" not in r.text


@pytest.mark.asyncio
async def test_domain_detail_items_empty_state(client, session):
    session.add(_make_domain("items-none.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/items-none.example.com", headers=_HEADERS)
    assert r.status_code == 200
    assert "No Information Items bound to this domain yet." in r.text


@pytest.mark.asyncio
async def test_domain_detail_items_overshot_offset_no_contradiction(client, session):
    """Overshot item_offset gets its own empty state, not the "none bound" copy."""
    await _domain_with_items(session, "items-overshoot.example.com", 2)

    r = await client.get(
        "/dashboard/domains/items-overshoot.example.com?item_offset=50", headers=_HEADERS
    )
    assert r.status_code == 200
    # The heading still reports the full total — that is what keeps the
    # "no items on this page" copy from contradicting it.
    assert "Information Items (2)" in r.text
    assert "No items on this page" in r.text
    assert "No Information Items bound to this domain yet." not in r.text


@pytest.mark.asyncio
async def test_domain_detail_items_pagination_is_independent_of_sources(client, session):
    """Two paginated tables on one page must not fight over limit/offset (#176)."""
    await _domain_with_items(session, "items-indep.example.com", 3)

    r = await client.get(
        "/dashboard/domains/items-indep.example.com?item_limit=1&limit=1", headers=_HEADERS
    )
    assert r.status_code == 200
    # Each Next link carries both windows so following one preserves the other:
    # the Items link pins the source offset, the Sources link pins the item one.
    assert "offset=0&amp;item_limit=1&amp;item_offset=1" in r.text
    assert "item_offset=0&amp;offset=1" in r.text


@pytest.mark.asyncio
async def test_domain_detail_item_pagination_params_clamp(client, session):
    """item_limit/item_offset clamp like limit/offset — no 422 on a hand-edited URL."""
    await _domain_with_items(session, "items-clamp.example.com", 1)

    r = await client.get(
        "/dashboard/domains/items-clamp.example.com?item_limit=abc&item_offset=-9",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert "items-clamp.example.com item 0" in r.text


# ---------------------------------------------------------------------------
# Fetch policy (archiver#360): stored, editable; the interval live since F1 (#438)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_domain_detail_shows_fetch_policy_and_where_each_takes_effect(client, session):
    session.add(
        _make_domain(
            "policy-view.example.com",
            min_interval_seconds=2.5,
            default_watch_spec={"schema_version": 1, "interval": "6h"},
        )
    )
    await session.flush()

    r = await client.get("/dashboard/domains/policy-view.example.com", headers=_HEADERS)

    assert r.status_code == 200
    assert 'id="policy-section"' in r.text
    assert 'value="2.5"' in r.text
    assert re.search(r'<option value="6h"\s+selected', r.text)
    # archiver#647: read-only first, a readout per field.
    readouts = re.findall(r'<div class="field-row__readout">([^<]*)</div>', r.text)
    assert readouts == ["2.5 s", "Every 6 hours"]
    # A brief hint per field, not the paragraph.
    assert "Least time between requests to this host." in r.text
    assert "checked when they set no cadence of their own" in r.text
    assert "a save re-announces them" not in r.text


@pytest.mark.asyncio
@pytest.mark.parametrize("flag", [None, "1"])
async def test_fetch_policy_hint_follows_the_producer_flag(client, session, monkeypatch, flag):
    """archiver#366, #438, #647: the interval's hint follows this process's flag.

    Since F1 only ``archiver.service`` sets it, so the flag-off clause is a dev
    or test process's. The cadence's hint carries no flag clause: it rides
    info.registry, which has no producer flag (#364)."""
    if flag is None:
        monkeypatch.delenv(fetch_policy.PRODUCER_ENV, raising=False)
    else:
        monkeypatch.setenv(fetch_policy.PRODUCER_ENV, flag)
    session.add(_make_domain("policy-flag.example.com"))
    await session.flush()

    detail = await client.get("/dashboard/domains/policy-flag.example.com", headers=_HEADERS)
    saved = await client.post(
        "/dashboard/domains/policy-flag.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "2"},
    )

    for text in (detail.text, saved.text):
        if flag is None:
            assert "Stored only: this process doesn’t publish it (#366)." in text
            assert "Published on" not in text
        else:
            assert "Published on <code>content.fetch-policy</code>." in text
            assert "doesn’t publish" not in text
        assert "Watcher" not in text
        assert "checked when they set no cadence of their own" in text


@pytest.mark.asyncio
async def test_domain_detail_says_a_suspended_host_pauses_its_items(client, session):
    session.add(_make_domain("suspended-view.example.com", is_active=False))
    await session.flush()

    r = await client.get("/dashboard/domains/suspended-view.example.com", headers=_HEADERS)

    assert "no item on this host is checked or retrieved" in r.text


@pytest.mark.asyncio
async def test_fetch_policy_save_stores_both_fields_and_flashes(client, session):
    session.add(_make_domain("policy-save.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-save.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "3", "default_interval": "1d"},
    )

    assert r.status_code == 200
    assert 'id="policy-section"' in r.text
    assert '"level": "success"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("policy-save.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.min_interval_seconds == 3.0
    assert domain.default_watch_spec == {"schema_version": 1, "interval": "1d"}


@pytest.mark.asyncio
async def test_fetch_policy_empty_interval_clears_the_cadence(client, session):
    session.add(
        _make_domain(
            "policy-clear.example.com", default_watch_spec={"schema_version": 1, "interval": "6h"}
        )
    )
    await session.flush()

    await client.post(
        "/dashboard/domains/policy-clear.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "1", "default_interval": ""},
    )

    domain = (await session.execute(_domain_q("policy-clear.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.default_watch_spec is None


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "data",
    [
        {"min_interval_seconds": "-1", "default_interval": ""},
        {"min_interval_seconds": "inf", "default_interval": ""},
        {"min_interval_seconds": "nan", "default_interval": ""},
        {"min_interval_seconds": "fast", "default_interval": ""},
        {"min_interval_seconds": "", "default_interval": ""},
        {"min_interval_seconds": "1", "default_interval": "13h"},  # not offered
        # archiver#614: Other… is held to the grammar and a one-minute floor.
        {"min_interval_seconds": "1", "default_interval": "other", "default_interval_other": "30s"},
        {"min_interval_seconds": "1", "default_interval": "other", "default_interval_other": "x"},
        {"min_interval_seconds": "1", "default_interval": "other", "default_interval_other": ""},
    ],
)
async def test_fetch_policy_refuses_bad_input_and_writes_nothing(client, session, data):
    session.add(_make_domain("policy-bad.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-bad.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data=data,
    )

    assert r.status_code == 200
    assert '"level": "error"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("policy-bad.example.com"))).scalar_one()
    await session.refresh(domain)
    assert (domain.min_interval_seconds, domain.default_watch_spec) == (1.0, None)


@pytest.mark.asyncio
async def test_fetch_policy_keeps_a_stored_interval_the_dropdown_does_not_offer(client, session):
    """An imported or API-set interval re-saves; only a new unoffered one is refused."""
    session.add(
        _make_domain(
            "policy-odd.example.com", default_watch_spec={"schema_version": 1, "interval": "13h"}
        )
    )
    await session.flush()

    page = await client.get("/dashboard/domains/policy-odd.example.com", headers=_HEADERS)
    # archiver#614: shown as Other… with its field filled.
    assert '<option value="other" selected>Other…</option>' in page.text
    other = page.text.split('name="default_interval_other"')[1].split(">")[0]
    assert 'value="13h"' in other

    r = await client.post(
        "/dashboard/domains/policy-odd.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={
            "min_interval_seconds": "2",
            "default_interval": "other",
            "default_interval_other": "13h",
        },
    )
    assert '"level": "success"' in r.headers["HX-Trigger"]


@pytest.mark.asyncio
async def test_fetch_policy_keeps_a_stored_interval_under_the_floor(client, session):
    """An imported 30s default must not block saving the minimum interval beside it."""
    session.add(
        _make_domain(
            "policy-fast.example.com", default_watch_spec={"schema_version": 1, "interval": "30s"}
        )
    )
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-fast.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={
            "min_interval_seconds": "2",
            "default_interval": "other",
            "default_interval_other": "30s",
        },
    )

    assert '"level": "success"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("policy-fast.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.min_interval_seconds == 2.0


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("posted", "stored"),
    [
        ({"default_interval": "15m"}, "15m"),
        ({"default_interval": "other", "default_interval_other": "45m"}, "45m"),
    ],
)
async def test_fetch_policy_stores_a_sub_hourly_default(client, session, posted, stored):
    session.add(_make_domain("policy-subhourly.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-subhourly.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "1", **posted},
    )

    assert '"level": "success"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("policy-subhourly.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.default_watch_spec == {"schema_version": 1, "interval": stored}


@pytest.mark.asyncio
async def test_fetch_policy_without_htmx_redirects(client, session):
    session.add(_make_domain("policy-nojs.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-nojs.example.com/fetch-policy",
        headers=_HEADERS,
        data={"min_interval_seconds": "2", "default_interval": ""},
        follow_redirects=False,
    )
    assert r.status_code == 303
    assert r.headers["location"] == "/dashboard/domains/policy-nojs.example.com"


@pytest.mark.asyncio
async def test_fetch_policy_404_when_absent(client):
    r = await client.post(
        "/dashboard/domains/nope.example.com/fetch-policy",
        headers=_HEADERS,
        data={"min_interval_seconds": "2", "default_interval": ""},
    )
    assert r.status_code == 404


def _domain_q(name: str):
    return select(Domain).where(Domain.name == name)


@pytest.mark.asyncio
async def test_fetch_policy_404_when_the_domain_goes_between_read_and_write(
    client, session, monkeypatch
):
    """CR 4: a delete landing after the 404 check must not become a 500."""
    session.add(_make_domain("policy-gone.example.com"))
    await session.flush()

    async def _gone(*args, **kwargs):
        return None

    monkeypatch.setattr("src.dashboard.routes.domains.update_domain", _gone)
    r = await client.post(
        "/dashboard/domains/policy-gone.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "2", "default_interval": ""},
    )
    assert r.status_code == 404


@pytest.mark.asyncio
@pytest.mark.parametrize("stored", [["6h"], "6h", 6])
async def test_a_hand_edited_non_object_cadence_does_not_break_the_page(client, session, stored):
    """CR 18: the sweep flags such a row; the page is where the operator fixes it."""
    session.add(_make_domain("policy-odd-shape.example.com", default_watch_spec=stored))
    await session.flush()

    page = await client.get("/dashboard/domains/policy-odd-shape.example.com", headers=_HEADERS)
    assert page.status_code == 200
    assert re.search(r'<option value=""\s+selected', page.text)

    r = await client.post(
        "/dashboard/domains/policy-odd-shape.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "1", "default_interval": "1d"},
    )
    assert '"level": "success"' in r.headers["HX-Trigger"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("kwargs", "shown"),
    [
        ({"is_active": False}, True),
        ({"archived_at": datetime(2026, 10, 24, tzinfo=UTC)}, True),
        ({}, False),
    ],
)
async def test_the_suspension_line_follows_domain_suspended(client, session, kwargs, shown):
    """CR 20: the page asks the one predicate rather than re-spelling it."""
    name = f"susp-{len(kwargs)}-{shown}.example.com"
    session.add(_make_domain(name, **kwargs))
    await session.flush()

    r = await client.get(f"/dashboard/domains/{name}", headers=_HEADERS)

    assert ("Suspended: no item on this host is checked or retrieved." in r.text) is shown


# ---------------------------------------------------------------------------
# archiver#647: heading, status control, policy rows, subscriptions
# ---------------------------------------------------------------------------


def _status(text: str) -> str:
    """The ``#domain-status`` region: the detail grid and the suspended line."""
    start = text.index('id="domain-status"')
    return text[start : text.index("<!-- /domain-status -->", start)]


async def _host_with_mixed_items(session, host: str, **domain_kwargs) -> list[InfoItem]:
    """Three items on ``host``: one following it, one paused, one archived."""
    session.add(_make_domain(host, **domain_kwargs))
    await session.flush()
    items = [
        InfoItem(name=f"{host} follows"),
        InfoItem(name=f"{host} paused", watch_active=False),
        InfoItem(name=f"{host} archived", archived_at=datetime.now(UTC)),
    ]
    for i, item in enumerate(items):
        src = _make_source(f"https://{host}/{i}", host)
        session.add_all([src, item])
        await session.flush()
        session.add(_bind(item, src))
    await session.flush()
    return items


async def _registry_rows(session, items: list[InfoItem]) -> dict[str, bool | None]:
    """The latest ``info.registry`` ``active`` each of ``items`` was announced with."""
    ids = [str(i.info_item_id) for i in items]
    rows = (
        await session.execute(
            select(ChangesOutboxRow.payload)
            .where(ChangesOutboxRow.topic == INFO_REGISTRY_TOPIC)
            .where(ChangesOutboxRow.payload["info_item_id"].astext.in_(ids))
            .order_by(ChangesOutboxRow.id)
        )
    ).scalars()
    return {p["info_item_id"]: p["active"] for p in rows}


@pytest.mark.asyncio
async def test_the_heading_is_the_plain_name_without_copy(client, session):
    session.add(_make_domain("no-copy.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/no-copy.example.com", headers=_HEADERS)

    heading = r.text.split('id="domain-heading"')[1].split("</h1>")[0]
    assert heading.endswith(">no-copy.example.com")
    assert "Copy" not in heading and "clipboard" not in heading
    assert "Open ↗" in r.text


@pytest.mark.asyncio
async def test_an_active_host_offers_pause_with_a_confirm_naming_the_items_that_move(
    client, session
):
    """Only the item that follows its host moves: paused and archived ones announce
    false either way (``_active_follows_host``)."""
    await _host_with_mixed_items(session, "pause-offer.example.com")

    r = await client.get("/dashboard/domains/pause-offer.example.com", headers=_HEADERS)

    status = _status(r.text)
    assert '<span class="badge badge--success">active</span>' in status
    assert 'hx-post="/dashboard/domains/pause-offer.example.com/active"' in status
    assert 'name="active" value="false"' in status
    assert ">Pause</button>" in status
    assert (
        'hx-confirm="Pause pause-offer.example.com? Its 1 watched item stops being checked. '
        'Nothing on it is retrieved until it resumes."' in status
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("count", "sentence"),
    [
        (0, "It has no watched items. Nothing on it is retrieved until it resumes."),
        (2, "Its 2 watched items stop being checked. Nothing on it is retrieved until it resumes."),
    ],
)
async def test_the_pause_confirm_counts_in_words(client, session, count, sentence):
    host = f"pause-count-{count}.example.com"
    await _domain_with_items(session, host, count)

    r = await client.get(f"/dashboard/domains/{host}", headers=_HEADERS)

    assert f'hx-confirm="Pause {host}? {sentence}"' in _status(r.text)


@pytest.mark.asyncio
async def test_a_paused_host_offers_resume_without_a_confirm(client, session):
    session.add(_make_domain("resume-offer.example.com", is_active=False))
    await session.flush()

    r = await client.get("/dashboard/domains/resume-offer.example.com", headers=_HEADERS)

    status = _status(r.text)
    assert '<span class="badge badge--muted">paused</span>' in status
    assert "inactive" not in status
    assert 'name="active" value="true"' in status
    assert ">Resume</button>" in status
    assert "hx-confirm" not in status
    # The suspended line rides the same swapped region.
    assert "no item on this host is checked or retrieved" in status


@pytest.mark.asyncio
@pytest.mark.parametrize(("is_active", "paused_badge"), [(True, False), (False, True)])
async def test_an_archived_host_offers_restore_alone_and_badges_a_pause_under_it(
    client, session, is_active, paused_badge
):
    """Archived and paused is reachable now: Restore would bring it back paused."""
    host = f"arch-{is_active}.example.com"
    session.add(_make_domain(host, is_active=is_active, archived_at=datetime.now(UTC)))
    await session.flush()

    r = await client.get(f"/dashboard/domains/{host}", headers=_HEADERS)

    status = _status(r.text)
    assert '<span class="badge badge--warning">archived</span>' in status
    assert ('<span class="badge badge--muted">paused</span>' in status) is paused_badge
    assert f"/dashboard/domains/{host}/restore" in status
    assert "/active" not in status


@pytest.mark.asyncio
async def test_pause_suspends_the_host_and_announces_the_items_that_move(client, session):
    items = await _host_with_mixed_items(session, "pause-do.example.com")

    r = await client.post(
        "/dashboard/domains/pause-do.example.com/active",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"active": "false"},
    )

    assert r.status_code == 200
    assert 'id="domain-status"' in r.text
    assert ">Resume</button>" in r.text
    assert 'getElementById("domain-heading")' in r.text
    assert '"level": "success"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("pause-do.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.is_active is False
    # Only the item following its host moved; the other two announce false either way.
    assert await _registry_rows(session, items) == {str(items[0].info_item_id): False}


@pytest.mark.asyncio
async def test_resume_reactivates_the_host_and_reannounces_its_items(client, session):
    items = await _host_with_mixed_items(session, "resume-do.example.com", is_active=False)

    r = await client.post(
        "/dashboard/domains/resume-do.example.com/active",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"active": "true"},
    )

    assert '"level": "success"' in r.headers["HX-Trigger"]
    assert ">Pause</button>" in r.text
    domain = (await session.execute(_domain_q("resume-do.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.is_active is True
    assert await _registry_rows(session, items) == {str(items[0].info_item_id): None}


@pytest.mark.asyncio
async def test_pause_refuses_on_an_archived_host_and_writes_nothing(client, session):
    items = await _host_with_mixed_items(
        session, "pause-arch.example.com", archived_at=datetime.now(UTC)
    )

    r = await client.post(
        "/dashboard/domains/pause-arch.example.com/active",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"active": "false"},
    )

    assert r.status_code == 200
    trigger = r.headers["HX-Trigger"]
    assert '"level": "error"' in trigger and "restore it first" in trigger
    domain = (await session.execute(_domain_q("pause-arch.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.is_active is True
    assert await _registry_rows(session, items) == {}


@pytest.mark.asyncio
async def test_pause_refuses_an_unknown_direction(client, session):
    session.add(_make_domain("pause-bad.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/pause-bad.example.com/active",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"active": "maybe"},
    )

    assert '"level": "error"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("pause-bad.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.is_active is True


@pytest.mark.asyncio
@pytest.mark.parametrize("archived", [False, True])
async def test_pause_without_htmx_redirects(client, session, archived):
    kwargs = {"archived_at": datetime.now(UTC)} if archived else {}
    session.add(_make_domain(f"pause-nojs-{archived}.example.com", **kwargs))
    await session.flush()

    r = await client.post(
        f"/dashboard/domains/pause-nojs-{archived}.example.com/active",
        headers=_HEADERS,
        data={"active": "false"},
        follow_redirects=False,
    )

    assert r.status_code == 303
    assert r.headers["location"] == f"/dashboard/domains/pause-nojs-{archived}.example.com"
    domain = (await session.execute(_domain_q(f"pause-nojs-{archived}.example.com"))).scalar_one()
    await session.refresh(domain)
    assert domain.is_active is archived  # an archived host is refused, unchanged


@pytest.mark.asyncio
async def test_pause_404_when_absent(client):
    r = await client.post(
        "/dashboard/domains/nope.example.com/active", headers=_HEADERS, data={"active": "false"}
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_the_status_region_focus_script_is_swap_only(client, session):
    session.add(_make_domain("status-focus.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/status-focus.example.com", headers=_HEADERS)

    assert 'getElementById("domain-heading")' not in r.text


def _policy_forms(text: str) -> list[str]:
    return re.findall(r'<form class="field-row".*?</form>', text, flags=re.S)


@pytest.mark.asyncio
async def test_each_policy_field_is_its_own_view_edit_row(client, session):
    """No lone two-field Save: each row edits and posts its own field."""
    session.add(_make_domain("policy-rows.example.com"))
    await session.flush()

    r = await client.get("/dashboard/domains/policy-rows.example.com", headers=_HEADERS)

    section = r.text.split('id="policy-section"')[1]
    assert section.count('x-data="editableField"') == 2
    forms = _policy_forms(section)
    assert len(forms) == 2
    interval, cadence = forms
    assert 'name="min_interval_seconds"' in interval and "default_interval" not in interval
    assert 'name="default_interval"' in cadence and "min_interval_seconds" not in cadence
    for form in forms:
        # The no-JS fallback posts each form normally.
        assert (
            'method="POST" action="/dashboard/domains/policy-rows.example.com/fetch-policy"' in form
        )
        assert ">Cancel</button>" in form and ">Save</button>" in form


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("posted", "expected"),
    [
        ({"min_interval_seconds": "4"}, (4.0, {"schema_version": 1, "interval": "6h"})),
        ({"default_interval": "1d"}, (2.0, {"schema_version": 1, "interval": "1d"})),
        ({"default_interval": ""}, (2.0, None)),
    ],
)
async def test_a_policy_row_saves_only_its_own_field(client, session, posted, expected):
    session.add(
        _make_domain(
            "policy-one.example.com",
            min_interval_seconds=2.0,
            default_watch_spec={"schema_version": 1, "interval": "6h"},
        )
    )
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-one.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data=posted,
    )

    assert '"level": "success"' in r.headers["HX-Trigger"]
    domain = (await session.execute(_domain_q("policy-one.example.com"))).scalar_one()
    await session.refresh(domain)
    assert (domain.min_interval_seconds, domain.default_watch_spec) == expected


@pytest.mark.asyncio
async def test_a_policy_post_with_neither_field_is_refused(client, session):
    session.add(_make_domain("policy-none.example.com"))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-none.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={},
    )

    assert '"level": "error"' in r.headers["HX-Trigger"]


@pytest.mark.asyncio
async def test_a_refused_policy_row_comes_back_showing_the_stored_value(client, session):
    session.add(_make_domain("policy-back.example.com", min_interval_seconds=2.0))
    await session.flush()

    r = await client.post(
        "/dashboard/domains/policy-back.example.com/fetch-policy",
        headers={**_HEADERS, "HX-Request": "true"},
        data={"min_interval_seconds": "-3"},
    )

    assert '"level": "error"' in r.headers["HX-Trigger"]
    assert '<div class="field-row__readout">2 s</div>' in r.text
    assert 'value="2"' in r.text


@pytest.mark.asyncio
async def test_subscriptions_render_as_a_table(client, session):
    domain = _make_domain("subs-table.example.com")
    session.add(domain)
    await session.flush()
    session.add_all(
        [
            NotificationSubscription(
                title=title,
                scope="domain",
                domain_id=domain.id,
                events=["change_detected"],
                remote_channel_id="01M5APS9R7A0QEDB9522MRA4CT",
                is_active=active,
            )
            for title, active in (("On", True), ("Off", False))
        ]
    )
    await session.flush()

    r = await client.get("/dashboard/domains/subs-table.example.com", headers=_HEADERS)

    table = r.text.split('aria-label="Notification subscriptions on subs-table.example.com"')[2]
    table = table.split("</table>")[0]
    assert re.findall(r'<th class="data-table__th">(\w+)</th>', table) == ["Title", "Status"]
    assert '<span class="badge badge--success">active</span>' in table
    assert '<span class="badge badge--muted">inactive</span>' in table


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "shown"),
    [(2.0, "2"), (2.5, "2.5"), (0.1234567, "0.1234567"), (1234567.0, "1234567")],
)
async def test_the_interval_renders_exactly_so_a_resave_keeps_it(client, session, stored, shown):
    """CR 1: a 6-digit ``%g`` rounded the input's value, and Save wrote it back."""
    session.add(_make_domain("policy-exact.example.com", min_interval_seconds=stored))
    await session.flush()

    r = await client.get("/dashboard/domains/policy-exact.example.com", headers=_HEADERS)

    assert f'<div class="field-row__readout">{shown} s</div>' in r.text
    assert f'value="{shown}"' in r.text
    assert float(shown) == stored


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "shown"),
    [
        ({"schema_version": 1, "interval": "6h"}, "Every 6 hours"),
        ({"schema_version": 1, "interval": "13h"}, "~13 hr"),
        (None, "None (no domain default)"),
    ],
)
async def test_the_cadence_readout_reads_like_the_item_page(client, session, stored, shown):
    """CR 5: an off-list interval is labelled through format_interval, not shown raw."""
    session.add(_make_domain("policy-label.example.com", default_watch_spec=stored))
    await session.flush()

    r = await client.get("/dashboard/domains/policy-label.example.com", headers=_HEADERS)

    readouts = re.findall(r'<div class="field-row__readout">([^<]*)</div>', r.text)
    assert readouts[1] == shown
