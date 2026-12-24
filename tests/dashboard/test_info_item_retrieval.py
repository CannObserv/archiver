"""The active source's latest retrieval on InfoItem detail (archiver#714 slice D).

Covers the read-only ``#ii-retrieval`` block on GET /dashboard/info-items/{id}:
which source and which row, what each reading says, and that it is static.
"""

from __future__ import annotations

import html
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from ulid import ULID

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PersistCommand,
    Retrieval,
    SourceRevision,
)
from src.core.replication.permanent_store import permanent_blob_uri
from src.core.services.retrievals import ISSUANCE_ENV

_HEADERS = {"X-ExeDev-UserID": "ext-retrieval", "X-ExeDev-Email": "retrieval@example.com"}
SPECS = [{"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}]
HOST = "retr.example.com"
DIGEST = "ab" * 32


@pytest.fixture
def sending_on(monkeypatch):
    monkeypatch.setenv(ISSUANCE_ENV, "1")


@pytest.fixture(autouse=True)
def _sending_off(monkeypatch):
    monkeypatch.delenv(ISSUANCE_ENV, raising=False)


async def _item(session, *, url="https://retr.example.com/agenda.pdf", specs=SPECS, **values):
    item = InfoItem(name="Retrieval item", **values)
    session.add(item)
    await session.flush()
    return item, await _bind(session, item, url=url, specs=specs)


async def _bind(session, item, *, url, specs=SPECS, active=True) -> InfoSource:
    if await session.scalar(select(Domain).where(Domain.name == HOST)) is None:
        session.add(Domain(name=HOST))
        await session.flush()
    source = InfoSource(url=url, source_specs=specs, domain_name=HOST)
    session.add(source)
    await session.flush()
    session.add(
        InfoItemSource(
            info_item_id=item.info_item_id,
            info_source_id=source.info_source_id,
            deactivated_at=None if active else datetime.now(UTC),
        )
    )
    await session.flush()
    return source


async def _retrieval(session, item, source, state, *, ago=timedelta(hours=1), **values):
    now = datetime.now(UTC)
    row = Retrieval(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        state=state,
        created_at=now - ago,
        **values,
    )
    session.add(row)
    await session.flush()
    return row


async def _kept_revision(session, source, *, media_type="application/pdf") -> SourceRevision:
    now = datetime.now(UTC)
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        captured_at=now,
        content_fingerprint="cd" * 32,
        blob_fingerprint=DIGEST,
        persisted_at=now,
        source_media_type=media_type,
    )
    session.add(revision)
    await session.flush()
    session.add(
        PersistCommand(
            source_revision_id=revision.source_revision_id,
            command_id=str(ULID()),
            content_fingerprint=DIGEST,
            blob_uri=f"gs://temp/{DIGEST}.bin",
            media_type=media_type,
            state="persisted",
            issued_at=now,
            size_bytes=123456,
        )
    )
    await session.flush()
    return revision


async def _text(client, item) -> str:
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert r.status_code == 200
    return html.unescape(r.text)


async def _block(client, item) -> str:
    """The ``#ii-retrieval`` block alone, whitespace collapsed."""
    text = await _text(client, item)
    start = text.rindex("<div", 0, text.index('id="ii-retrieval"'))
    return " ".join(text[start:].split("<!-- /ii-retrieval -->")[0].split())


# --- which source, which row ---


@pytest.mark.asyncio
async def test_no_active_source_shows_no_block(client, session):
    item = InfoItem(name="Unbound")
    session.add(item)
    await session.flush()
    assert 'id="ii-retrieval"' not in await _text(client, item)


@pytest.mark.asyncio
async def test_none_recorded_points_at_revision_history(client, session):
    """An item from before retrievals existed has files and no row: say neither is missing."""
    item, _ = await _item(session)
    block = await _block(client, item)
    assert "No retrieval recorded" in block
    assert "Any files kept" in block
    assert "Revision History" in block


@pytest.mark.asyncio
async def test_a_source_that_is_not_extracted_is_never_fetched_as_a_page(client, session):
    item, _ = await _item(session, specs=[])
    block = await _block(client, item)
    assert "Not extracted" in block
    assert 'href="#media"' in block


@pytest.mark.asyncio
async def test_shows_the_active_sources_newest_and_counts_them(client, session):
    item, source = await _item(session)
    old = await _bind(session, item, url="https://retr.example.com/old.pdf", active=False)
    gone = await _retrieval(session, item, old, "superseded", ago=timedelta(minutes=1))
    first = await _retrieval(session, item, source, "failed", ago=timedelta(hours=3), reason="x1")
    newest = await _retrieval(session, item, source, "abandoned", ago=timedelta(hours=2))

    block = await _block(client, item)
    assert str(newest.retrieval_id) in block
    assert str(first.retrieval_id) not in block
    assert str(gone.retrieval_id) not in block
    assert "Newest of 2" in block
    assert "Watcher never answered" in block


# --- the readings ---


@pytest.mark.asyncio
async def test_queued_with_sending_off_says_so(client, session):
    item, source = await _item(session)
    await _retrieval(session, item, source, "queued")
    block = await _block(client, item)
    assert 'data-reading="issuance_off"' in block
    assert "Sending is off on this server" in block
    # Off or not, any fetch of the source answers it: Check now, or a schedule.
    assert "Any check of this source still answers it." in block


@pytest.mark.asyncio
async def test_queued_with_sending_on_waits_its_turn(client, session, sending_on):
    item, source = await _item(session)
    await _retrieval(session, item, source, "queued")
    block = await _block(client, item)
    assert 'data-reading="waiting"' in block
    # One refusal of a host holds every queued row on it, this one included.
    assert "Watcher to lift a hold on the host" in block


@pytest.mark.asyncio
async def test_queued_on_a_suspended_host_links_the_host(client, session, sending_on):
    item, source = await _item(session)
    host = await session.scalar(select(Domain).where(Domain.name == HOST))
    host.is_active = False
    await _retrieval(session, item, source, "queued")
    block = await _block(client, item)
    assert 'data-reading="held_host"' in block
    assert f'href="/dashboard/domains/{source.domain_name}"' in block


@pytest.mark.asyncio
async def test_queued_on_an_archived_item_waits_for_restore(client, session, sending_on):
    item, source = await _item(session, archived_at=datetime.now(UTC))
    await _retrieval(session, item, source, "queued")
    block = await _block(client, item)
    assert 'data-reading="held_archived"' in block
    assert "restore" in block


@pytest.mark.asyncio
async def test_queued_with_specs_since_emptied_says_so(client, session, sending_on):
    item, source = await _item(session, specs=[])
    await _retrieval(session, item, source, "queued")
    assert 'data-reading="held_specs"' in await _block(client, item)


@pytest.mark.asyncio
async def test_a_refusal_shows_its_reason_and_next_attempt(client, session, sending_on):
    item, source = await _item(session)
    until = datetime.now(UTC) + timedelta(minutes=9)
    await _retrieval(session, item, source, "queued", reason="fetch_open", next_attempt_at=until)
    block = await _block(client, item)
    assert "<code>fetch_open</code>" in block
    assert until.strftime("%Y-%m-%d %H:%M UTC") in block


@pytest.mark.asyncio
async def test_sent_and_silent_past_the_horizon_reads_stalled(client, session):
    item, source = await _item(session)
    issued = datetime.now(UTC) - timedelta(hours=4)
    await _retrieval(session, item, source, "requested", ago=timedelta(hours=5), issued_at=issued)
    block = await _block(client, item)
    assert 'data-reading="stalled"' in block
    assert "3 h" in block


@pytest.mark.asyncio
async def test_retrieved_links_its_revision_and_claims_no_file(client, session):
    item, source = await _item(session)
    revision = await _kept_revision(session, source)
    revision.persisted_at = None
    await _retrieval(
        session, item, source, "retrieved", source_revision_id=revision.source_revision_id
    )
    block = await _block(client, item)
    assert "on its way to the permanent store" in block
    assert f'href="/dashboard/source-revisions/{revision.source_revision_id}"' in block
    assert permanent_blob_uri(DIGEST) not in block


@pytest.mark.asyncio
async def test_kept_shows_the_file(client, session):
    item, source = await _item(session)
    revision = await _kept_revision(session, source)
    await _retrieval(
        session,
        item,
        source,
        "kept",
        source_revision_id=revision.source_revision_id,
        closed_at=datetime.now(UTC),
    )
    block = await _block(client, item)
    assert f'href="/dashboard/source-revisions/{revision.source_revision_id}"' in block
    assert "application/pdf" in block
    assert "123,456 bytes" in block
    assert permanent_blob_uri(DIGEST) in block
    assert "data-type-mismatch" not in block


@pytest.mark.asyncio
async def test_kept_warns_of_the_wrong_kind_of_file(client, session):
    """A ``.pdf`` that answered with an HTML page is kept, and flagged."""
    item, source = await _item(session)
    revision = await _kept_revision(session, source, media_type="text/html")
    await _retrieval(session, item, source, "kept", source_revision_id=revision.source_revision_id)
    block = await _block(client, item)
    assert "data-type-mismatch" in block
    assert "implies application/pdf, but the origin served text/html" in block


@pytest.mark.asyncio
async def test_failed_says_why(client, session):
    item, source = await _item(session)
    await _retrieval(
        session, item, source, "failed", reason="http_error", detail="Not <b>Found", http_status=404
    )
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert "Not &lt;b&gt;Found" in r.text
    block = await _block(client, item)
    assert "<code>http_error</code>" in block
    assert "HTTP 404" in block


# --- static ---


@pytest.mark.asyncio
async def test_the_block_offers_no_action_and_never_polls(client, session, sending_on):
    item, source = await _item(session)
    await _retrieval(session, item, source, "requested", issued_at=datetime.now(UTC))
    block = await _block(client, item)
    for token in ("<form", "<button", "hx-"):
        assert token not in block
