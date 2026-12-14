"""The latest revision's persist state on InfoItem detail (archiver#299).

A read-only block in section 5, Replication: whether the bytes the next
*Replicate now* reads are kept permanently, and if not, what the ledger says.
No button, no form, no poll, no write path.

Production has only ever shown ``persisted``; every other state is seeded here.

Covers the ``#ii-persist`` block on GET /dashboard/info-items/{id}:

1. Which revision: the active binding's latest, the one *Replicate now* reads.
   No block with no active binding or no revision; a previous primary's never
2. Where: inside ``#replication``, after Replication Specs; static, no trigger
3. Each reading: persisted; no blob; no persist issued; requested; retrying;
   past the reaper's horizon; failed; abandoned; at the re-issue cap
4. Which ledger rows: the digest's, in the revisions' store; capture persists
   and other digests never count
5. What it costs: one read when persisted, two otherwise (plus the
   Revision History column's one, archiver#652)
"""

from __future__ import annotations

import secrets
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event
from ulid import ULID

from src.core.models import (
    CaptureCommand,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PersistCommand,
    SourceRevision,
)
from src.core.services.persist_issuance import MAX_REISSUES

_HEADERS = {"X-ExeDev-UserID": "ext-item-persist", "X-ExeDev-Email": "itempersist@example.com"}

DIGEST = "e" * 64
OTHER = "f" * 64
TEMP = f"gs://co-gcs-blobs/temp/{DIGEST}.bin"


async def _item_with_source(session, *, url="https://example.com/item-persist", active=True):
    item = InfoItem(name="Persist view item")
    source = InfoSource(url=url, source_specs=[])
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(
            info_item_id=item.info_item_id,
            info_source_id=source.info_source_id,
            deactivated_at=None if active else datetime.now(UTC) - timedelta(days=1),
        )
    )
    await session.flush()
    return item, source


async def _revision(session, source, *, ago=timedelta(hours=1), **fields) -> SourceRevision:
    values = dict(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + secrets.token_hex(32),
        captured_at=datetime.now(UTC) - ago,
        blob_fingerprint=DIGEST,
        content_cache_uri=TEMP,
        content_cache_expires_at=datetime.now(UTC) + timedelta(days=6),
    )
    values.update(fields)
    revision = SourceRevision(**values)
    session.add(revision)
    await session.flush()
    return revision


async def _persist(
    session, revision, *, state="requested", ago=timedelta(seconds=5), **fields
) -> PersistCommand:
    values = dict(
        command_id=str(ULID()),
        source_revision_id=revision.source_revision_id,
        content_fingerprint=revision.blob_fingerprint,
        blob_uri=revision.content_cache_uri,
        media_type="text/html",
        state=state,
        issued_at=datetime.now(UTC) - ago,
        closed_at=None if state == "requested" else datetime.now(UTC) - ago + timedelta(seconds=1),
    )
    values.update(fields)
    command = PersistCommand(**values)
    session.add(command)
    await session.flush()
    return command


async def _detail(client, item) -> str:
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert r.status_code == 200
    return r.text


def _block(text: str) -> str:
    """The ``#ii-persist`` block alone, up to its closing marker."""
    start = text.rindex("<div", 0, text.index('id="ii-persist"'))
    return text[start : text.index("<!-- /ii-persist -->", start)]


# ---------------------------------------------------------------------------
# 1. Which revision
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_active_binding_shows_no_block(client, session):
    item = InfoItem(name="Unbound")
    session.add(item)
    await session.flush()
    assert 'id="ii-persist"' not in await _detail(client, item)


@pytest.mark.asyncio
async def test_a_source_never_captured_shows_no_block(client, session):
    item, _ = await _item_with_source(session)
    assert 'id="ii-persist"' not in await _detail(client, item)


@pytest.mark.asyncio
async def test_a_previous_primarys_revision_never_shows(client, session):
    item, previous = await _item_with_source(session, active=False)
    await _revision(session, previous, persisted_at=datetime.now(UTC))
    assert 'id="ii-persist"' not in await _detail(client, item)


@pytest.mark.asyncio
async def test_the_block_names_the_latest_revision_replicate_now_reads(client, session):
    item, source = await _item_with_source(session)
    older = await _revision(session, source, ago=timedelta(days=2), persisted_at=datetime.now(UTC))
    latest = await _revision(session, source, ago=timedelta(minutes=5))

    block = _block(await _detail(client, item))
    assert f'href="/dashboard/source-revisions/{latest.source_revision_id}"' in block
    assert str(older.source_revision_id) not in block


# ---------------------------------------------------------------------------
# 2. Where, and static
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_block_sits_in_replication_after_the_specs(client, session):
    item, source = await _item_with_source(session)
    await _revision(session, source, persisted_at=datetime.now(UTC))

    text = await _detail(client, item)
    section = text.index('id="replication"')
    specs = text.index('id="ii-rep-spec-assignments"')
    block = text.index('id="ii-persist"')
    fields = text.index('id="ii-rep-fields"')
    assert section < specs < block < fields


@pytest.mark.asyncio
async def test_the_block_is_static_and_offers_no_action(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    await _persist(session, revision)  # open: still no poll

    block = _block(await _detail(client, item))
    for attribute in ("hx-get", "hx-post", "hx-trigger", "<form", "<button", "aria-live"):
        assert attribute not in block


@pytest.mark.asyncio
async def test_no_gs_path_is_shown(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source, persisted_at=datetime.now(UTC))
    await _persist(session, revision, state="persisted")

    assert "gs://" not in _block(await _detail(client, item))


# ---------------------------------------------------------------------------
# 3. Each reading
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_persisted_reads_since_when_and_the_permanent_copy(client, session):
    item, source = await _item_with_source(session)
    kept = datetime(2026, 11, 27, 19, 19, tzinfo=UTC)
    revision = await _revision(session, source, persisted_at=kept)
    await _persist(session, revision, state="persisted")

    block = _block(await _detail(client, item))
    assert "badge--success" in block
    assert "Persisted" in block
    assert "since 2026-11-27 19:19 UTC" in block
    assert "reads the permanent copy" in block


@pytest.mark.asyncio
async def test_no_digest_reads_nothing_to_persist_not_a_fault(client, session):
    item, source = await _item_with_source(session)
    await _revision(session, source, blob_fingerprint=None)

    block = _block(await _detail(client, item))
    assert "Nothing to persist" in block
    assert "badge--muted" in block
    for fault in ("badge--danger", "badge--warning"):
        assert fault not in block


@pytest.mark.asyncio
async def test_no_cache_uri_reads_nothing_to_persist_and_nothing_to_read(client, session):
    item, source = await _item_with_source(session)
    await _revision(session, source, content_cache_uri=None)

    block = _block(await _detail(client, item))
    assert "Nothing to persist" in block
    assert "<code>blob_absent</code>" in block


@pytest.mark.asyncio
async def test_a_digest_with_no_command_reads_no_persist_issued(client, session):
    item, source = await _item_with_source(session)
    await _revision(session, source)

    block = _block(await _detail(client, item))
    assert "no persist issued" in block
    assert "reads the temp copy" in block


@pytest.mark.asyncio
async def test_an_expired_temp_copy_says_replicate_now_would_skip(client, session):
    item, source = await _item_with_source(session)
    await _revision(
        session, source, content_cache_expires_at=datetime.now(UTC) - timedelta(hours=1)
    )

    block = _block(await _detail(client, item))
    assert "<code>blob_expired_locally</code>" in block
    assert "reads the temp copy" not in block


@pytest.mark.asyncio
async def test_requested_reads_open_with_its_command(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    command = await _persist(session, revision)

    block = _block(await _detail(client, item))
    assert "badge--info" in block
    assert "Requested" in block
    assert command.command_id in block


@pytest.mark.asyncio
async def test_a_non_terminal_failure_reads_retrying_with_its_reason(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    await _persist(session, revision, reason="store_unavailable", terminal=False, detail="503")

    block = _block(await _detail(client, item))
    assert "Retrying" in block
    assert '<code title="503">store_unavailable</code>' in block


@pytest.mark.asyncio
async def test_open_past_the_horizon_reads_differently_from_requested(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    await _persist(session, revision, ago=timedelta(hours=7))

    block = _block(await _detail(client, item))
    assert "badge--warning" in block
    assert "past the 6 h horizon" in block
    assert "badge--info" not in block


@pytest.mark.asyncio
async def test_failed_reads_the_reason_and_waits_for_a_re_observation(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    await _persist(session, revision, state="failed", reason="blob_expired", terminal=True)

    block = _block(await _detail(client, item))
    assert "badge--danger" in block
    assert "<code>blob_expired</code>" in block
    assert "next re-observation" in block


@pytest.mark.asyncio
async def test_abandoned_counts_its_attempts(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    for hours in (21, 14):
        await _persist(session, revision, state="abandoned", ago=timedelta(hours=hours))

    block = _block(await _detail(client, item))
    assert "badge--warning" in block
    assert f"no answer within 6 h · 2 of {1 + MAX_REISSUES} attempts abandoned" in block


@pytest.mark.asyncio
async def test_past_the_re_issue_cap_waits_for_a_re_observation(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    for i in range(MAX_REISSUES + 1):
        await _persist(session, revision, state="abandoned", ago=timedelta(hours=7 * (i + 1)))

    block = _block(await _detail(client, item))
    assert "badge--danger" in block
    assert "re-issue cap" in block
    assert "next re-observation" in block


# ---------------------------------------------------------------------------
# 4. Which ledger rows
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_re_issue_from_another_carrier_counts(client, session):
    """The reaper re-issues from ``_freshest_carrier``: same bytes, maybe another revision."""
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    other_source = InfoSource(url="https://example.com/same-bytes", source_specs=[])
    session.add(other_source)
    await session.flush()
    carrier = await _revision(session, other_source)
    await _persist(session, revision, state="abandoned", ago=timedelta(hours=8))
    command = await _persist(
        session, carrier, state="failed", reason="source_corrupt", terminal=True
    )

    block = _block(await _detail(client, item))
    assert command.command_id in block
    assert "<code>source_corrupt</code>" in block


@pytest.mark.asyncio
async def test_other_digests_and_capture_persists_never_count(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    other = await _revision(
        session, source, ago=timedelta(days=3), blob_fingerprint=OTHER, content_cache_uri="gs://x/y"
    )
    await _persist(session, other, state="failed", reason="other_digest", terminal=True)
    capture = CaptureCommand(
        command_id=str(ULID()),
        info_source_id=source.info_source_id,
        url=source.url,
        viewport_width=1280,
        viewport_height=800,
        full_page=True,
        state="stored",
    )
    session.add(capture)
    await session.flush()
    session.add(
        PersistCommand(
            command_id=str(ULID()),
            capture_command_id=capture.command_id,
            content_fingerprint=DIGEST,
            blob_uri=f"gs://co-gcs-captures/temp/{DIGEST}.bin",
            media_type="image/png",
            state="failed",
            reason="capture_store",
            terminal=True,
            closed_at=datetime.now(UTC),
        )
    )
    await session.flush()

    block = _block(await _detail(client, item))
    assert "no persist issued" in block
    assert "other_digest" not in block
    assert "capture_store" not in block
    assert str(revision.source_revision_id) in block


# ---------------------------------------------------------------------------
# 5. What it costs
# ---------------------------------------------------------------------------


async def _statements(client, test_engine, item) -> list[str]:
    statements: list[str] = []

    def _record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", _record)
    try:
        await _detail(client, item)
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", _record)
    assert statements, "before_cursor_execute captured nothing - listener not live"
    return statements


def _ledger_reads(statements: list[str]) -> list[str]:
    return [s for s in statements if "persist_commands" in s]


@pytest.mark.asyncio
async def test_a_persisted_revision_reads_no_ledger(client, session, test_engine):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source, persisted_at=datetime.now(UTC))
    await _persist(session, revision, state="persisted")

    assert _ledger_reads(await _statements(client, test_engine, item)) == []


@pytest.mark.asyncio
async def test_an_unpersisted_revision_reads_the_ledger_once(client, session, test_engine):
    """Once for this block; Revision History's Persisted column (#652) reads it once more."""
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    await _persist(session, revision, state="abandoned", ago=timedelta(hours=9))
    await _persist(session, revision)

    assert len(_ledger_reads(await _statements(client, test_engine, item))) == 2


@pytest.mark.asyncio
async def test_no_digest_reads_no_ledger(client, session, test_engine):
    item, source = await _item_with_source(session)
    await _revision(session, source, blob_fingerprint=None)

    assert _ledger_reads(await _statements(client, test_engine, item)) == []


@pytest.mark.asyncio
async def test_a_kept_digest_on_an_unstamped_revision_renders_without_a_date(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(session, source)
    await _persist(session, revision, state="persisted")

    block = _block(await _detail(client, item))
    assert "badge--warning" in block
    assert "no persisted_at" in block
    assert "reads the temp copy" in block
