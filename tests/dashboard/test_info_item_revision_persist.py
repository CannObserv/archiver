"""Revision History's Persisted column on InfoItem detail (archiver#652).

Every listed revision's persist reading, after Cache: the Persistence block's
badge map (``_persist_badge.html``), each reading decided by ``persist_view``.
The ledger rows come from one batched read keyed on digest, never one per row.

Covers section 4 of GET /dashboard/info-items/{id}:

1. Where: a Persisted header after Cache, one cell per revision
2. Each reading: persisted (date in the badge's title), not persisted,
   nothing to persist (no digest; no blob), requested, retrying, stalled,
   failed, abandoned, capped, unstamped
3. What it costs: one ledger read for the whole column, whatever the row
   count; none when no revision needs the ledger
"""

from __future__ import annotations

import re
import secrets
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event
from ulid import ULID

from src.core.models import InfoItem, InfoItemSource, InfoSource, PersistCommand, SourceRevision
from src.core.services.persist_issuance import MAX_REISSUES

_HEADERS = {"X-ExeDev-UserID": "ext-rev-persist", "X-ExeDev-Email": "revpersist@example.com"}


def _digest() -> str:
    return secrets.token_hex(32)


async def _item_with_source(session):
    item = InfoItem(name="Revision persist item")
    source = InfoSource(url=f"https://example.com/rev-persist-{ULID()}", source_specs=[])
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    return item, source


async def _revision(session, source, *, ago=timedelta(hours=1), **fields) -> SourceRevision:
    digest = _digest()
    values = dict(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + secrets.token_hex(32),
        captured_at=datetime.now(UTC) - ago,
        blob_fingerprint=digest,
        content_cache_uri=f"gs://co-gcs-blobs/temp/{digest}.bin",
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


def _history(html: str) -> str:
    start = html.index('<section aria-label="Revision History"')
    return html[start : html.index("</section>", start)]


def _row(html: str, revision: SourceRevision) -> str:
    history = _history(html)
    at = history.index(f"/dashboard/source-revisions/{revision.source_revision_id}")
    return history[history.rindex("<tr", 0, at) : history.index("</tr>", at)]


def _persisted_cell(row: str) -> str:
    return re.findall(r"<td\b.*?</td>", row, re.S)[4]


def _badge(row: str) -> tuple[str, str]:
    """The Persisted cell's badge: (modifier, label)."""
    m = re.search(r'<span class="badge badge--(\w+)"[^>]*>([^<]*)</span>', _persisted_cell(row))
    assert m, _persisted_cell(row)
    return m.group(1), m.group(2).strip()


# ---------------------------------------------------------------------------
# 1. Where
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_persisted_header_follows_cache(client, session):
    item, source = await _item_with_source(session)
    await _revision(session, source)

    history = _history(await _detail(client, item))
    headers = re.findall(r'<th class="data-table__th">([^<]*)</th>', history)
    assert headers == ["Fingerprint", "Source", "Captured", "Cache", "Persisted"]


# ---------------------------------------------------------------------------
# 2. Each reading
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_every_revision_carries_its_own_reading(client, session):
    item, source = await _item_with_source(session)
    rows: dict[str, SourceRevision] = {}

    rows["persisted"] = await _revision(
        session,
        source,
        ago=timedelta(hours=12),
        persisted_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC),
    )
    rows["not_issued"] = await _revision(session, source, ago=timedelta(hours=11))
    rows["no_digest"] = await _revision(
        session, source, ago=timedelta(hours=10), blob_fingerprint=None
    )
    rows["no_blob"] = await _revision(
        session, source, ago=timedelta(hours=9), content_cache_uri=None
    )
    rows["requested"] = await _revision(session, source, ago=timedelta(hours=8))
    await _persist(session, rows["requested"])
    rows["retrying"] = await _revision(session, source, ago=timedelta(hours=7))
    await _persist(session, rows["retrying"], reason="source_unavailable")
    rows["stalled"] = await _revision(session, source, ago=timedelta(hours=6))
    await _persist(session, rows["stalled"], ago=timedelta(hours=9))
    rows["failed"] = await _revision(session, source, ago=timedelta(hours=5))
    await _persist(session, rows["failed"], state="failed", reason="source_corrupt", terminal=True)
    rows["abandoned"] = await _revision(session, source, ago=timedelta(hours=4))
    await _persist(session, rows["abandoned"], state="abandoned", ago=timedelta(hours=9))
    rows["capped"] = await _revision(session, source, ago=timedelta(hours=3))
    for n in range(MAX_REISSUES + 1):
        await _persist(session, rows["capped"], state="abandoned", ago=timedelta(hours=20 - n))
    rows["unstamped"] = await _revision(session, source, ago=timedelta(hours=2))
    await _persist(session, rows["unstamped"], state="persisted")

    html = await _detail(client, item)
    assert {k: _badge(_row(html, r)) for k, r in rows.items()} == {
        "persisted": ("success", "Persisted"),
        "not_issued": ("muted", "Not persisted"),
        "no_digest": ("muted", "Nothing to persist"),
        "no_blob": ("muted", "Nothing to persist"),
        "requested": ("info", "Requested"),
        "retrying": ("info", "Retrying"),
        "stalled": ("warning", "Requested"),
        "failed": ("danger", "Failed"),
        "abandoned": ("warning", "Abandoned"),
        "capped": ("danger", "Abandoned"),
        "unstamped": ("warning", "Unstamped"),
    }


@pytest.mark.asyncio
async def test_persisted_carries_its_date_in_the_title(client, session):
    item, source = await _item_with_source(session)
    revision = await _revision(
        session, source, persisted_at=datetime(2026, 12, 1, 9, 30, tzinfo=UTC)
    )

    cell = _persisted_cell(_row(await _detail(client, item), revision))
    assert 'title="Persisted 2026-12-01 09:30 UTC"' in cell


@pytest.mark.asyncio
async def test_a_previous_primarys_revision_reads_too(client, session):
    """The column covers every listed revision, not just the active binding's."""
    item, source = await _item_with_source(session)
    old = InfoSource(url=f"https://example.com/rev-persist-old-{ULID()}", source_specs=[])
    session.add(old)
    await session.flush()
    session.add(
        InfoItemSource(
            info_item_id=item.info_item_id,
            info_source_id=old.info_source_id,
            deactivated_at=datetime.now(UTC) - timedelta(days=1),
        )
    )
    await session.flush()
    revision = await _revision(session, old, ago=timedelta(days=2))
    await _persist(session, revision, state="failed", reason="source_corrupt", terminal=True)

    assert _badge(_row(await _detail(client, item), revision)) == ("danger", "Failed")


# ---------------------------------------------------------------------------
# 3. What it costs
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


async def _unpersisted_item(session, count: int) -> InfoItem:
    item, source = await _item_with_source(session)
    for n in range(count):
        revision = await _revision(session, source, ago=timedelta(hours=n + 1))
        await _persist(session, revision, state="failed", reason="source_corrupt", terminal=True)
    return item


@pytest.mark.asyncio
async def test_the_column_reads_the_ledger_once_whatever_the_row_count(
    client, session, test_engine
):
    """One batched read: six unpersisted rows cost what one does."""
    one_item = await _unpersisted_item(session, 1)
    six_item = await _unpersisted_item(session, 6)
    await _detail(client, one_item)  # the first request also upserts its AppUser
    one = await _statements(client, test_engine, one_item)
    six = await _statements(client, test_engine, six_item)

    assert len(six) == len(one)
    # The column's one: the Persistence block's own read went with #654, and
    # the Destinations row warning reads no ledger.
    assert len(_ledger_reads(six)) == len(_ledger_reads(one)) == 1


@pytest.mark.asyncio
async def test_no_revision_needing_the_ledger_reads_none(client, session, test_engine):
    """Persisted and blob-less rows decide without the ledger: no read at all."""
    item, source = await _item_with_source(session)
    await _revision(session, source, ago=timedelta(hours=3), blob_fingerprint=None)
    await _revision(session, source, ago=timedelta(hours=2), content_cache_uri=None)
    await _revision(session, source, persisted_at=datetime.now(UTC))

    assert _ledger_reads(await _statements(client, test_engine, item)) == []
