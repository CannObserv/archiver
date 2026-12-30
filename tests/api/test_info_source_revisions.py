"""``GET /info-sources/{id}/revisions``: a source's saved versions (archiver#745)."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoSource,
    PersistCommand,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.replication.permanent_store import permanent_blob_uri

HEADERS = {"X-API-Key": "test-secret-key"}
T0 = datetime(2026, 6, 1, tzinfo=UTC)


@pytest.fixture
async def source(session) -> InfoSource:
    row = InfoSource(url="https://agency.example/roster.pdf", source_specs=[])
    session.add(row)
    await session.flush()
    return row


async def _revision(session, source, day: int, *, expires: int | None = None, **values):
    """A version first captured on ``day``, whose blob was last fetched to expire on ``expires``."""
    row = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint=f"sha256:{day:064x}",
        captured_at=T0 + timedelta(days=day),
        content_cache_expires_at=None if expires is None else T0 + timedelta(days=expires),
        **values,
    )
    session.add(row)
    await session.flush()
    return row


async def _assignment(session, *, deactivated: bool = False) -> InfoItemRepSpec:
    item = InfoItem(name="copied")
    spec = RepSpec(provider="gcs", name=f"spec-{ULID()}", schema_version=1, document={})
    session.add_all([item, spec])
    await session.flush()
    row = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=T0,
        deactivated_at=T0 if deactivated else None,
    )
    session.add(row)
    await session.flush()
    return row


async def _copy(session, assignment, revision, url: str | None, *, state="complete", hour=0):
    session.add(
        ReplicationCommand(
            command_id=str(ULID()),
            info_item_rep_spec_id=assignment.id,
            source_revision_id=revision.source_revision_id,
            info_source_id=revision.info_source_id,
            provider="gcs",
            credentials_alias="alias",
            media_type="application/pdf",
            state=state,
            public_url=url,
            issued_at=T0 + timedelta(hours=hour),
        )
    )
    await session.flush()


async def _page(client, source, **params) -> dict:
    r = await client.get(
        f"/api/v1/info-sources/{source.info_source_id}/revisions", headers=HEADERS, params=params
    )
    assert r.status_code == 200, r.text
    return r.json()


async def test_lists_versions_newest_first(client, session, source):
    rows = [await _revision(session, source, day, expires=day + 1) for day in (2, 1, 3)]
    other = InfoSource(url="https://agency.example/other", source_specs=[])
    session.add(other)
    await session.flush()
    await _revision(session, other, 9)

    page = await _page(client, source)

    assert [i["source_revision_id"] for i in page["items"]] == [
        str(rows[n].source_revision_id) for n in (2, 0, 1)
    ]
    assert (page["has_more"], page["limit"], page["offset"]) == (False, 100, 0)


async def test_a_version_carries_its_kept_file_and_no_cache_address(client, session, source):
    digest = "ab" * 32
    row = await _revision(
        session,
        source,
        1,
        content_size_bytes=120,
        content_media_type="text/plain",
        source_media_type="application/pdf",
        content_cache_uri="file:///scratch/x",
        blob_fingerprint=digest,
        persisted_at=T0,
    )
    session.add(
        PersistCommand(
            command_id=str(ULID()),
            source_revision_id=row.source_revision_id,
            content_fingerprint=digest,
            blob_uri="gs://x/y",
            media_type="application/pdf",
            state="persisted",
            size_bytes=2048,
        )
    )
    await session.flush()

    (item,) = (await _page(client, source))["items"]

    assert item == {
        "source_revision_id": str(row.source_revision_id),
        "info_source_id": str(source.info_source_id),
        "captured_at": "2026-06-02T00:00:00Z",
        "current": True,
        "content_fingerprint": row.content_fingerprint,
        "content_size_bytes": 120,
        "content_media_type": "text/plain",
        "source_media_type": "application/pdf",
        "file": {
            "content_fingerprint": digest,
            "uri": permanent_blob_uri(digest),
            "size_bytes": 2048,
            "media_type": "application/pdf",
            "media_type_mismatch": None,
        },
        "public_urls": [],
    }


async def test_a_version_the_page_changed_back_to_is_the_current_one(client, session, source):
    """Captured first, fetched last: what the page serves now (archiver#725)."""
    first = await _revision(session, source, 1, expires=30)
    await _revision(session, source, 2, expires=5)

    items = (await _page(client, source))["items"]

    assert [i["current"] for i in items] == [False, True]
    assert items[1]["source_revision_id"] == str(first.source_revision_id)


async def test_current_is_judged_over_the_whole_source_not_the_page(client, session, source):
    """The page holds the newest capture only; a flag judged on it would be wrong."""
    await _revision(session, source, 1, expires=30)
    await _revision(session, source, 2, expires=5)

    newest = await _page(client, source, limit=1)
    older = await _page(client, source, limit=1, offset=1)

    assert (newest["items"][0]["current"], newest["has_more"]) == (False, True)
    assert (older["items"][0]["current"], older["has_more"]) == (True, False)


async def test_public_urls_are_each_versions_own_copies(client, session, source):
    old, new, bare = [await _revision(session, source, day) for day in (1, 2, 3)]
    live, retired = await _assignment(session), await _assignment(session, deactivated=True)
    await _copy(session, live, old, "https://pub.example/a/1", hour=1)
    await _copy(session, live, old, "https://pub.example/a/1", hour=5)  # a refresh
    await _copy(session, retired, old, "https://pub.example/b/1", hour=2)
    await _copy(session, live, new, "https://pub.example/a/2")
    await _copy(session, live, bare, None, state="failed")
    await _copy(session, live, bare, None, state="requested")
    # The assignment's own column names its newest command's copy, not this version's.
    live.public_url = "https://pub.example/a/2"
    await session.flush()

    items = (await _page(client, source))["items"]

    assert [i["public_urls"] for i in items] == [
        [],
        ["https://pub.example/a/2"],
        ["https://pub.example/a/1", "https://pub.example/b/1"],
    ]


async def test_a_source_never_captured_is_an_empty_page(client, source):
    page = await _page(client, source)
    assert (page["items"], page["has_more"]) == ([], False)


async def test_an_unknown_source_is_404(client):
    r = await client.get(f"/api/v1/info-sources/{ULID()}/revisions", headers=HEADERS)
    assert r.status_code == 404
    assert r.json()["detail"]["kind"] == "lookup"


@pytest.mark.parametrize("params", [{"limit": 501}, {"limit": 0}, {"offset": 2**63}])
async def test_an_out_of_range_page_is_refused(client, source, params):
    r = await client.get(
        f"/api/v1/info-sources/{source.info_source_id}/revisions", headers=HEADERS, params=params
    )
    assert r.status_code == 422


async def test_the_query_count_does_not_grow_with_the_page(client, session, source, test_engine):
    assignment = await _assignment(session)
    for day in range(6):
        row = await _revision(session, source, day, blob_fingerprint=f"{day:064x}", persisted_at=T0)
        await _copy(session, assignment, row, f"https://pub.example/{day}")
    statements: list[str] = []

    def _record(conn, cursor, statement, *_):
        statements.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", _record)
    try:
        counts = []
        for limit in (1, 6):
            statements.clear()
            assert len((await _page(client, source, limit=limit))["items"]) == limit
            counts.append(len(statements))
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", _record)
    assert counts[0] == counts[1] > 1
