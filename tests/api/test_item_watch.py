"""Each item's watch status in the API, and the filters over it (archiver#745).

The dashboard list's cases (``tests/dashboard/_item_states.py``) are seeded here too, so
the API's ``watch.status`` is held to the same word the dashboard shows for each one.
"""

from datetime import UTC, date, datetime, timedelta

import pytest
from sqlalchemy import event, select

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    SourceRevision,
    TemporalProfile,
    WatchStatus,
)
from src.core.services.item_status import STATUS_KEYS
from src.dashboard.item_list import list_select
from tests.dashboard._item_states import CASES, STAMP, Case, seed

HEADERS = {"X-API-Key": "test-secret-key"}
LIST = "/api/v1/info-items"
TAG = "api745"
SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}


async def _get(client, path: str, **params) -> dict:
    r = await client.get(path, headers=HEADERS, params=params)
    assert r.status_code == 200, r.text
    return r.json()


async def _names(client, **params) -> set[str]:
    """The seeded items' slugs a filtered list returns."""
    items = (await _get(client, LIST, limit=500, **params))["items"]
    return {i["name"].removeprefix(f"{TAG} ") for i in items if i["name"].startswith(TAG)}


async def _one(session, **case) -> InfoItem:
    """One seeded item on ``one.api745.example``."""
    return (await seed(session, TAG, [Case("one", "", **case)]))["one"]


# --- status -----------------------------------------------------------------


async def test_the_api_and_the_dashboard_agree_for_every_case(client, session):
    items = await seed(session, TAG)
    dashboard = {r.info_item_id: r.status for r in (await session.execute(list_select())).all()}
    listed = {
        i["info_item_id"]: i["watch"]["status"]
        for i in (await _get(client, LIST, limit=500))["items"]
    }

    seen = {}
    for case in CASES:
        item_id = items[case.slug].info_item_id
        one = await _get(client, f"{LIST}/{item_id}")
        seen[case.slug] = (dashboard[item_id], listed[str(item_id)], one["watch"]["status"])
    assert seen == {case.slug: (case.expect,) * 3 for case in CASES}
    assert {case.expect for case in CASES} == set(STATUS_KEYS)


async def test_watch_carries_what_watcher_reported(client, session):
    item = await _one(
        session,
        status={
            "health": "error",
            "health_reason": "http_status",
            "health_status_code": 503,
            "applied_interval": "6h",
            "last_attempt_at": STAMP + timedelta(hours=2),
            "last_full_fetch_at": STAMP - timedelta(days=1),
            "occurred_at": STAMP + timedelta(hours=3),
        },
        item={"watch_spec": {"schema_version": 1, "interval": "1d"}},
    )

    watch = (await _get(client, f"{LIST}/{item.info_item_id}"))["watch"]

    assert watch == {
        "status": "unhealthy",
        "applied_active": True,
        "interval": "1d",
        "interval_source": "item",
        "applied_interval": "6h",
        "last_attempt_at": "2026-06-11T13:00:00Z",
        "last_observed_at": "2026-06-11T11:00:00Z",
        "last_full_fetch_at": "2026-06-10T11:00:00Z",
        "last_changed_at": None,
        "health": "error",
        "health_reason": "http_status",
        "health_status_code": 503,
        "reported_at": "2026-06-11T14:00:00Z",
    }


async def test_an_unreported_item_is_no_status_with_nothing_reported(client, session):
    item = await _one(session, status=None)

    watch = (await _get(client, f"{LIST}/{item.info_item_id}"))["watch"]

    assert watch.pop("status") == "no_status"
    assert set(watch.values()) == {None}


@pytest.mark.parametrize(
    ("own", "host", "profile", "expect"),
    [
        (None, None, None, (None, None)),
        (None, "3d", None, ("3d", "domain")),
        ("1d", "3d", None, ("1d", "item")),
        ("1d", "3d", "2h", ("2h", "profile")),
        ("1d", "3d", "", ("1d", "item")),  # a profile contributing nothing today
    ],
)
async def test_interval_is_the_resolved_one(client, session, own, host, profile, expect):
    spec = {"schema_version": 1, **({"interval": own} if own else {})}
    default = {"schema_version": 1, "interval": host} if host else None
    item = await _one(
        session, item={"watch_spec": spec}, host={"default_watch_spec": default}, status=None
    )
    if profile is not None:
        session.add(
            TemporalProfile(
                info_item_id=item.info_item_id,
                profile_type="event",
                reference_date=date(2026, 7, 1),
                post_action="archive",
                resolved_interval=profile or None,
                evaluated_on=date(2026, 6, 11),
            )
        )
        await session.flush()

    for watch in (
        (await _get(client, f"{LIST}/{item.info_item_id}"))["watch"],
        (await _get(client, LIST, domain_name=f"one.{TAG}.example"))["items"][0]["watch"],
    ):
        assert (watch["interval"], watch["interval_source"]) == expect


async def test_last_changed_is_the_active_sources_newest_capture(client, session):
    item = await _one(session)
    source_id = await session.scalar(
        select(InfoItemSource.info_source_id).where(
            InfoItemSource.info_item_id == item.info_item_id
        )
    )
    for n in range(2):
        session.add(
            SourceRevision(
                info_source_id=source_id,
                content_fingerprint=f"sha256:{n}",
                captured_at=STAMP + timedelta(days=n),
            )
        )
    await session.flush()

    watch = (await _get(client, f"{LIST}/{item.info_item_id}"))["watch"]

    assert watch["last_changed_at"] == "2026-06-12T11:00:00Z"


# --- every route that answers with an item ----------------------------------


@pytest.mark.parametrize(
    ("body", "expect"),
    [
        ({}, "not_watching"),
        ({"initial_url": "https://new.example/a", "initial_source_specs": [SPEC]}, "no_status"),
        (
            {
                "initial_url": "https://new.example/a",
                "initial_source_specs": [SPEC],
                "watch_active": False,
            },
            "not_watched",
        ),
        ({"initial_url": "https://new.example/a", "initial_source_specs": []}, "not_watching"),
    ],
)
async def test_create_answers_with_the_status(client, body, expect):
    r = await client.post(LIST, headers=HEADERS, json={"name": "new", **body})
    assert r.status_code == 201, r.text
    assert r.json()["watch"]["status"] == expect


async def test_a_write_answers_with_the_status_it_leaves(client, session):
    item = await _one(session)
    url = f"{LIST}/{item.info_item_id}"

    stopped = await client.put(f"{url}/watch-active", headers=HEADERS, json={"active": False})
    archived = await client.post(f"{url}/archive", headers=HEADERS)
    restored = await client.post(f"{url}/restore", headers=HEADERS)
    slowed = await client.put(
        f"{url}/watch-spec",
        headers=HEADERS,
        json={"document": {"schema_version": 1, "interval": "7d"}},
    )

    seen = [r.json()["watch"]["status"] for r in (stopped, archived, restored)]
    assert seen == ["not_watched", "archived", "not_watched"]
    assert slowed.json()["watch"]["interval"] == "7d"


async def test_find_info_items_carries_the_status(client, session):
    await _one(session)
    found = await _get(client, "/api/v1/tools/find-info-items", q=f"{TAG} one")
    assert [i["watch"]["status"] for i in found] == ["ok"]


# --- the page's address on a binding ----------------------------------------


async def test_a_binding_names_its_page(client, session):
    item = await _one(session)
    url = f"https://one.{TAG}.example/page"
    one = await _get(client, f"{LIST}/{item.info_item_id}")
    listed = (await _get(client, LIST, url=url))["items"]
    assert [b["url"] for b in one["info_item_sources"]] == [url]
    assert [b["url"] for i in listed for b in i["info_item_sources"]] == [url]


async def test_the_binding_routes_name_the_page(client, session):
    item = InfoItem(name="bind")
    a, b = (InfoSource(url=f"https://b.example/{n}", source_specs=[SPEC]) for n in "ab")
    session.add_all([item, a, b])
    await session.flush()
    base = f"{LIST}/{item.info_item_id}"

    added = await client.post(
        f"{base}/info-sources", headers=HEADERS, json={"info_source_id": str(a.info_source_id)}
    )
    swapped = await client.put(
        f"{base}/primary-source", headers=HEADERS, json={"info_source_id": str(b.info_source_id)}
    )
    removed = await client.delete(f"{base}/info-sources/{b.info_source_id}", headers=HEADERS)
    history = await _get(client, base, include_deactivated=True)

    assert [r.json()["url"] for r in (added, swapped, removed)] == [a.url, b.url, b.url]
    assert [s["url"] for s in history["info_item_sources"]] == [a.url, b.url]


# --- filters ----------------------------------------------------------------


@pytest.mark.parametrize("key", STATUS_KEYS)
async def test_status_filters_to_that_status(client, session, key):
    await seed(session, TAG)
    assert await _names(client, status=key) == {c.slug for c in CASES if c.expect == key}


@pytest.mark.parametrize("value", ["paused", "", "OK"])
async def test_an_unknown_status_is_refused(client, value):
    r = await client.get(LIST, headers=HEADERS, params={"status": value})
    assert r.status_code == 422
    assert r.json()["detail"]["errors"][0]["path"].endswith("status")


async def test_watch_active_true_keeps_an_item_with_no_opinion(client, session):
    """POST /info-items stores null when it isn't told, and Watcher checks such an item."""
    await seed(
        session,
        TAG,
        [
            Case("on", "", item={"watch_active": True}),
            Case("unsaid", "", item={"watch_active": None}),
            Case("off", "", item={"watch_active": False}),
        ],
    )
    assert await _names(client, watch_active="true") == {"on", "unsaid"}
    assert await _names(client, watch_active="false") == {"off"}


async def test_url_and_domain_read_the_active_source_only(client, session):
    await seed(session, TAG, [Case("now", ""), Case("past", "", inactive_binding=True)])
    for slug, expect in (("now", {"now"}), ("past", set())):
        host = f"{slug}.{TAG}.example"
        assert await _names(client, domain_name=host) == expect
        assert await _names(client, url=f"https://{host}/page") == expect


@pytest.mark.parametrize(
    "url",
    [
        "https://one.api745.example/page",
        "HTTPS://One.API745.example/page",
        "https://one.api745.example//page#top",
    ],
)
async def test_url_matches_as_it_is_stored(client, session, url):
    await _one(session)
    assert await _names(client, url=url) == {"one"}


async def test_url_still_matches_a_stored_address_that_is_not_canonical(client, session):
    item, source = (
        InfoItem(name=f"{TAG} raw"),
        InfoSource(url="https://Raw.example//x", source_specs=[SPEC]),
    )
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    assert await _names(client, url="https://Raw.example//x") == {"raw"}


@pytest.mark.parametrize("url", ["one.api745.example/page", "/page", "https://"])
async def test_a_url_with_no_scheme_or_host_is_refused(client, url):
    r = await client.get(LIST, headers=HEADERS, params={"url": url})
    assert r.status_code == 422
    assert r.json()["detail"]["errors"][0] == {
        "path": "/url",
        "message": f"URL must have scheme and host: {url!r}",
        "code": "invalid_url",
    }


async def test_domain_name_ignores_case(client, session):
    await _one(session)
    assert await _names(client, domain_name="One.API745.Example") == {"one"}


async def test_one_request_answers_which_watched_pages_on_a_site_are_failing(client, session):
    host = "site.api745.example"
    session.add(Domain(name=host))
    for n, health in enumerate(("ok", "error", "error")):
        item = InfoItem(name=f"{TAG} p{n}", watch_active=n != 2)
        source = InfoSource(url=f"https://{host}/{n}", source_specs=[SPEC], domain_name=host)
        session.add_all([item, source])
        await session.flush()
        session.add_all(
            [
                InfoItemSource(
                    info_item_id=item.info_item_id, info_source_id=source.info_source_id
                ),
                WatchStatus(
                    info_item_id=item.info_item_id,
                    applied_generation=1,
                    health=health,
                    occurred_at=datetime.now(UTC),
                ),
            ]
        )
    await session.flush()

    assert await _names(client, domain_name=host, watch_active="true") == {"p0", "p1"}
    assert await _names(client, domain_name=host, status="unhealthy") == {"p1"}


async def test_filtered_pages_do_not_overlap(client, session):
    await seed(session, TAG)
    pages = [await _get(client, LIST, status="ok", limit=2, offset=offset) for offset in (0, 2, 4)]
    names = [i["name"] for p in pages for i in p["items"]]
    assert len(names) == len(set(names)) >= 4
    assert pages[0]["has_more"] is True


async def test_the_query_count_does_not_grow_with_the_page(client, session, test_engine):
    await seed(session, TAG)
    statements: list[str] = []

    def _record(conn, cursor, statement, *_):
        statements.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", _record)
    try:
        counts = []
        for limit in (1, 30):
            statements.clear()
            assert len((await _get(client, LIST, limit=limit))["items"]) == limit
            counts.append(len(statements))
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", _record)
    assert counts[0] == counts[1] > 1
