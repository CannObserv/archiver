"""The Replication section's Destinations block on InfoItem detail (archiver#654).

``#ii-rep-spec-assignments`` (id and routes kept from #171/#212): the lead
sentence, one row per active assignment - Spec, Destination, Last run, Public
URL, Actions - and each row's history behind a disclosure.

1. The lead sentence, by state: no assignment, one, several
2. The Destination cell: provider, alias, the path for the latest revision
3. Last run: the latest occasion, the revision it sent, when, what started it
4. History: earlier occasions newest first, capped, Show more
5. The row warning: what Replicate now would read (the Persistence block is gone)
6. The poll keeps its contract with history inside it
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.dashboard.routes.info_items import HISTORY_CAP, HISTORY_PAGE
from tests.dashboard.conftest import poll_sync_violations

_HEADERS = {"X-ExeDev-UserID": "ext-destinations", "X-ExeDev-Email": "dest@example.com"}
T0 = datetime(2026, 5, 2, tzinfo=UTC)


def _rep_spec(name: str, template: str = "items/{source_revision.id}.json") -> RepSpec:
    return RepSpec(
        provider="gcs",
        name=name,
        schema_version=1,
        document={
            "provider": "gcs",
            "credentials_alias": "gcs-publication",
            "path_template": template,
            "required_fields": [],
        },
    )


async def _item(session, name: str, *, specs: int = 1, revision: bool = True, **rev):
    """An item bound to a source, with ``specs`` active assignments and maybe a revision."""
    item = InfoItem(name=name, rep_fields={})
    source = InfoSource(url=f"https://example.com/{ULID()}", source_specs=[])
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    assignments = []
    for i in range(specs):
        spec = _rep_spec(f"{name} Spec {i}")
        session.add(spec)
        await session.flush()
        assignment = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=T0 + timedelta(minutes=i),
        )
        session.add(assignment)
        assignments.append(assignment)
    latest = None
    if revision:
        values = dict(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "a" * 64,
            captured_at=T0,
            content_cache_uri="file:///blobs/a.bin",
            content_cache_expires_at=datetime.now(UTC) + timedelta(days=6),
            source_media_type="text/html",
        )
        values.update(rev)
        latest = SourceRevision(**values)
        session.add(latest)
    await session.flush()
    return item, assignments, latest


def _command(assignment, revision, cid: str, minutes: int = 0, **kw) -> ReplicationCommand:
    values = dict(
        command_id=cid,
        info_item_rep_spec_id=assignment.id,
        source_revision_id=revision.source_revision_id,
        info_source_id=revision.info_source_id,
        provider="gcs",
        credentials_alias="gcs-publication",
        destination=f"items/{cid}.json",
        media_type="text/html",
        state="complete",
        trigger="revision",
        issued_at=T0 + timedelta(minutes=minutes),
    )
    values.update(kw)
    return ReplicationCommand(**values)


async def _detail(client, item) -> str:
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert r.status_code == 200
    return r.text


async def _section(client, item) -> str:
    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-assignments", headers=_HEADERS
    )
    assert r.status_code == 200
    return r.text


def _row(html: str, assignment) -> str:
    start = html.index(f'id="rs-row-{assignment.id}"')
    return html[start : html.index("</tr>", start)]


def _history(html: str, assignment) -> str:
    start = html.index(f'id="rs-history-{assignment.id}"')
    return html[start : html.index("<!-- /rs-history -->", start)]


def _history_ids(html: str, assignment) -> list[str]:
    return re.findall(r'data-command-id="([^"]+)"', _history(html, assignment))


# ---------------------------------------------------------------------------
# 1. The lead sentence
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_unassigned_item_says_it_is_not_replicated(client, session):
    item, _, _ = await _item(session, "Lead none", specs=0)

    html = await _section(client, item)

    assert "Not replicated. Add a destination to publish this item's revisions." in html
    assert "<table" not in html


@pytest.mark.asyncio
async def test_an_assigned_item_says_replication_is_automatic(client, session):
    item, _, _ = await _item(session, "Lead one")

    html = await _section(client, item)

    assert "Each new revision is copied to the destinations below." in html
    assert "<strong>Replicate now</strong> sends the latest revision." in html
    assert "Not replicated." not in html


@pytest.mark.asyncio
async def test_each_active_assignment_is_a_destination_row_oldest_first(client, session):
    item, (first, second), _ = await _item(session, "Lead many", specs=2)

    html = await _section(client, item)

    assert html.index(f'id="rs-row-{first.id}"') < html.index(f'id="rs-row-{second.id}"')
    head = html.split("<thead>")[1].split("</thead>")[0]
    assert re.findall(r'data-table__th">([^<]+)<', head) == [
        "Spec",
        "Destination",
        "Last run",
        "Public URL",
        "Actions",
    ]


# ---------------------------------------------------------------------------
# 2. Destination
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_destination_names_the_store_and_the_latest_revisions_path(client, session):
    item, (assignment,), revision = await _item(session, "Dest path")

    row = _row(await _section(client, item), assignment)

    assert "gcs" in row and "gcs-publication" in row
    assert f"<code>items/{revision.source_revision_id}.json</code>" in row
    assert 'data-output="raw"' in row


@pytest.mark.asyncio
async def test_with_no_revision_the_destination_shows_the_template(client, session):
    item, (assignment,), _ = await _item(session, "Dest template", revision=False)

    row = _row(await _section(client, item), assignment)

    assert "items/{source_revision.id}.json" in row
    assert "No revision yet" in row


# ---------------------------------------------------------------------------
# 3. Last run
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_last_run_is_the_newest_occasion_with_its_revision_and_trigger(client, session):
    item, (assignment,), revision = await _item(session, "Last run")
    session.add_all(
        [
            _command(assignment, revision, "cmd-old", 0, trigger="manual"),
            _command(assignment, revision, "cmd-new", 5, state="failed", reason="denied"),
        ]
    )
    await session.flush()

    row = _row(await _section(client, item), assignment)
    last_run = row.split('class="data-table__cell destination__last-run"')[1]

    assert ">failed<" in last_run and "denied" in last_run
    assert f'href="/dashboard/source-revisions/{revision.source_revision_id}"' in last_run
    assert 'data-replication-trigger="revision"' in last_run
    assert "2026-05-02 00:05 UTC" in last_run


@pytest.mark.asyncio
async def test_a_row_with_no_occasion_says_never_replicated(client, session):
    item, (assignment,), _ = await _item(session, "Never run")

    assert "Never replicated" in _row(await _section(client, item), assignment)


# ---------------------------------------------------------------------------
# 4. History
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_history_lists_the_earlier_occasions_newest_first(client, session):
    item, (assignment,), revision = await _item(session, "History order")
    session.add_all(
        [
            _command(assignment, revision, "cmd-1", 1, public_url="https://cdn.example/1"),
            _command(assignment, revision, "cmd-3", 3),
            _command(assignment, revision, "cmd-2", 2, state="skipped", reason="blob_absent"),
        ]
    )
    await session.flush()

    html = await _section(client, item)
    history = _history(html, assignment)

    assert _history_ids(html, assignment) == ["cmd-2", "cmd-1"]
    assert "blob_absent" in history
    assert "https://cdn.example/1" in history
    assert f"/dashboard/source-revisions/{revision.source_revision_id}" in history


@pytest.mark.asyncio
async def test_the_history_disclosure_is_a_button_that_names_its_rows(client, session):
    item, (assignment,), revision = await _item(session, "History toggle")
    session.add_all([_command(assignment, revision, f"cmd-{i}", i) for i in range(3)])
    await session.flush()

    row = _row(await _section(client, item), assignment)
    toggle = re.search(r"<button[^>]*aria-controls=\"rs-history-[^\"]+\"[^>]*>", row)

    assert toggle is not None
    tag = toggle.group(0)
    assert f'id="rs-history-toggle-{assignment.id}"' in tag
    assert 'aria-expanded="false"' in tag
    assert 'type="button"' in tag
    assert "hx-" not in tag  # the disclosure is local: it issues no request


@pytest.mark.asyncio
async def test_a_row_with_no_earlier_occasion_has_no_disclosure(client, session):
    item, (assignment,), revision = await _item(session, "History none")
    session.add(_command(assignment, revision, "cmd-only"))
    await session.flush()

    html = await _section(client, item)

    assert f'id="rs-history-{assignment.id}"' not in html


@pytest.mark.asyncio
async def test_history_is_capped_and_offers_show_more_from_the_last_shown(client, session):
    item, (assignment,), revision = await _item(session, "History cap")
    session.add_all(
        [_command(assignment, revision, f"cmd-{i:02d}", i) for i in range(HISTORY_CAP + 3)]
    )
    await session.flush()

    html = await _section(client, item)
    ids = _history_ids(html, assignment)

    assert len(ids) == HISTORY_CAP
    assert ids[0] == f"cmd-{HISTORY_CAP + 1:02d}"
    more = re.search(r"<button[^>]*>\s*Show more", _history(html, assignment))
    assert more is not None
    assert f"/rep-spec-assignments/{assignment.id}/history?before={ids[-1]}" in more.group(0)


@pytest.mark.asyncio
async def test_show_more_returns_the_next_page_after_the_command(client, session):
    item, (assignment,), revision = await _item(session, "History more")
    session.add_all(
        [_command(assignment, revision, f"cmd-{i:02d}", i) for i in range(HISTORY_PAGE + 4)]
    )
    await session.flush()

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-assignments/{assignment.id}"
        f"/history?before=cmd-{HISTORY_PAGE + 2:02d}",
        headers=_HEADERS,
    )

    assert r.status_code == 200
    ids = re.findall(r'data-command-id="([^"]+)"', r.text)
    assert ids == [f"cmd-{i:02d}" for i in range(HISTORY_PAGE + 1, 1, -1)]
    assert "?before=cmd-02" in r.text  # cmd-01 and cmd-00 are still behind it
    assert r.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_show_more_on_the_last_page_offers_no_more(client, session):
    item, (assignment,), revision = await _item(session, "History end")
    session.add_all([_command(assignment, revision, f"cmd-{i}", i) for i in range(3)])
    await session.flush()

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-assignments/{assignment.id}"
        "/history?before=cmd-2",
        headers=_HEADERS,
    )

    assert re.findall(r'data-command-id="([^"]+)"', r.text) == ["cmd-1", "cmd-0"]
    assert "Show more" not in r.text


@pytest.mark.asyncio
async def test_show_more_for_another_items_assignment_is_404(client, session):
    item, _, _ = await _item(session, "History owner")
    other, (foreign,), _ = await _item(session, "History foreign")

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-assignments/{foreign.id}"
        "/history?before=x",
        headers=_HEADERS,
    )

    assert r.status_code == 404


# ---------------------------------------------------------------------------
# 5. The row warning
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_temp_copy_near_expiry_warns_on_the_row(client, session):
    soon = datetime.now(UTC) + timedelta(hours=3)
    item, (assignment,), _ = await _item(session, "Warn temp", content_cache_expires_at=soon)

    row = _row(await _section(client, item), assignment)

    assert "data-replicate-warning" in row
    assert "temp copy" in row and soon.strftime("%Y-%m-%d %H:%M UTC") in row


@pytest.mark.asyncio
async def test_a_skip_warns_on_the_row_with_its_reason(client, session):
    item, (assignment,), _ = await _item(session, "Warn skip", content_cache_uri=None)

    row = _row(await _section(client, item), assignment)

    assert "data-replicate-warning" in row
    assert "would skip" in row and "blob_absent" in row


@pytest.mark.asyncio
async def test_after_a_change_back_the_path_and_warning_are_the_current_revisions(client, session):
    """The version in between was captured last but fetched earlier (archiver#725)."""
    now = datetime.now(UTC)
    item, (assignment,), current = await _item(
        session,
        "Changed back",
        captured_at=now - timedelta(days=9),
        content_cache_expires_at=now + timedelta(hours=3),
    )
    between = SourceRevision(
        info_source_id=current.info_source_id,
        content_fingerprint="sha256:" + "e" * 64,
        captured_at=now - timedelta(days=5),
        content_cache_expires_at=now - timedelta(days=1),
        content_cache_uri="gs://co-gcs-blobs/blobs/" + "e" * 64 + ".bin",
        source_media_type="text/html",
    )
    session.add(between)
    await session.flush()

    row = _row(await _section(client, item), assignment)

    assert f"items/{current.source_revision_id}.json" in row
    assert str(between.source_revision_id) not in row
    assert "temp copy" in row and "blob_expired" not in row


@pytest.mark.asyncio
async def test_a_persisted_revision_puts_no_warning_on_the_row(client, session):
    item, (assignment,), _ = await _item(session, "Warn none", persisted_at=T0)

    assert "data-replicate-warning" not in _row(await _section(client, item), assignment)


@pytest.mark.asyncio
async def test_the_persistence_block_is_gone_from_the_section(client, session):
    item, _, _ = await _item(session, "No persist block", content_cache_uri=None)

    html = await _detail(client, item)

    assert 'id="ii-persist"' not in html
    assert ">Persistence<" not in html


# ---------------------------------------------------------------------------
# 6. The poll
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_polling_section_with_history_still_yields_to_every_action(client, session):
    item, (assignment,), revision = await _item(session, "Poll history")
    session.add_all(
        [_command(assignment, revision, f"cmd-{i:02d}", i) for i in range(HISTORY_CAP + 2)]
    )
    session.add(
        _command(
            assignment,
            revision,
            "cmd-open",
            HISTORY_CAP + 5,
            state="requested",
            issued_at=datetime.now(UTC),
        )
    )
    await session.flush()

    html = await _section(client, item)

    assert 'hx-trigger="every ' in html
    assert poll_sync_violations(html, "ii-rep-spec-assignments") == []
    assert "Show more" in html


# ---------------------------------------------------------------------------
# 7. A media assignment (archiver#687)
# ---------------------------------------------------------------------------

_MEDIA_TEMPLATE = "media/{event.date_slug}/{media.kind}-tvw/{event.date_slug}-{media.label}-tvw"


async def _with_media(session, item) -> InfoItemRepSpec:
    """A media assignment on ``item``, its ``event.date_slug`` set."""
    item.rep_fields = {"event": {"date_slug": "2026_12_01"}}
    spec = RepSpec(
        provider="gcs",
        name=f"{item.name} Media",
        schema_version=1,
        document={
            "provider": "gcs",
            "credentials_alias": "gcs-publication",
            "purpose": "media",
            "path_template": _MEDIA_TEMPLATE,
            "required_fields": ["event.date_slug"],
        },
    )
    session.add(spec)
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id, rep_spec_id=spec.rep_spec_id, activated_at=T0
    )
    session.add(assignment)
    await session.flush()
    return assignment


@pytest.mark.asyncio
async def test_a_media_row_shows_its_template_and_says_it_is_never_replicated(client, session):
    item, _, _ = await _item(session, "Media row", specs=0)
    media = await _with_media(session, item)

    row = _row(await _section(client, item), media)

    assert 'data-output="media"' in row
    assert f'<code class="text-muted">{_MEDIA_TEMPLATE}</code>' in row
    assert "video-tvw" not in row
    assert "Media preservation, never replicated" in row
    assert "raw bytes" not in row and "Never replicated" not in row


@pytest.mark.asyncio
async def test_a_media_row_offers_no_replicate_now_and_no_read_warning(client, session):
    """The route refuses it (``MediaAssignmentError``); the row must not offer
    a click that can only end in an error toast. The persist read warning is
    about a revision, which a media row never reads."""
    item, (revision,), _ = await _item(session, "Media actions", content_cache_uri=None)
    media = await _with_media(session, item)

    html = await _section(client, item)
    row = _row(html, media)

    assert "/replicate" not in row and "Replicate now" not in row
    assert "data-replicate-warning" not in row
    assert f"/rep-spec-assignments/{media.id}" in row  # Deactivate stays
    assert "/replicate" in _row(html, revision)


@pytest.mark.asyncio
async def test_the_lead_sentence_says_a_media_destination_is_never_replicated(client, session):
    item, _, _ = await _item(session, "Media lead", specs=1)
    await _with_media(session, item)
    alone, _, _ = await _item(session, "Media lead alone", specs=0)
    await _with_media(session, alone)

    beside = await _section(client, item)
    only = await _section(client, alone)

    assert "Each new revision is copied to the destinations below." in beside
    assert "A media destination files preserved media and is never replicated." in beside
    assert "Not replicated: a media destination files preserved media" in only
    assert "Each new revision is copied" not in only
