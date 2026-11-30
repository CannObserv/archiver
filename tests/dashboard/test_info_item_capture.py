"""The active source's latest capture on InfoItem detail (archiver#502).

A read-only view of what InfoSource detail's Viewport Capture card shows: no
button, no poll, no storage read. Issuing and the policy stay on the source.

Covers the ``#ii-capture`` block on GET /dashboard/info-items/{id}:

1. Which source: the active binding's only. None with no active binding; a
   previous primary's capture never shows
2. The switch: off says so and links nowhere
3. Each state: not captured, pending (static, no poll), stored (the image from
   the source's image route, or the note saying why not), failed, no answer
4. What it costs: one capture_commands read with the switch on, none with it
   off, and no storage read
"""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.util.hashing import sha256
from sqlalchemy import event
from ulid import ULID

from src.core import capture_reader
from src.core.capture_reader import CaptureReader
from src.core.models import CaptureCommand, InfoItem, InfoItemSource, InfoSource, SourceRevision
from src.core.services.capture import ENABLED_ENV
from src.dashboard.capture_view import NOTE_NO_READER
from tests.core.test_capture_reader import FakeBlob, FakeStorage

_HEADERS = {"X-ExeDev-UserID": "ext-item-capture", "X-ExeDev-Email": "itemcap@example.com"}

PNG = b"\x89PNG\r\n\x1a\n" + b"an item capture" * 40
DIGEST = sha256(PNG)
TEMP = f"gs://co-gcs-captures/temp/{DIGEST}.bin"


@pytest.fixture
def capture_on(monkeypatch):
    monkeypatch.setenv(ENABLED_ENV, "1")


@pytest.fixture
def capture_off(monkeypatch):
    monkeypatch.delenv(ENABLED_ENV, raising=False)


@pytest.fixture
def storage(client, monkeypatch) -> FakeStorage:
    """A bound reader over a fake bucket, so a stored capture has an image URL."""
    fake = FakeStorage({TEMP: FakeBlob(PNG)})
    monkeypatch.setattr(capture_reader, "_bound", CaptureReader(fake))
    return fake


@pytest.fixture
def no_reader(client, monkeypatch):
    monkeypatch.setattr(capture_reader, "_bound", None)


async def _item_with_source(session, *, url="https://example.com/item-capture", active=True):
    item = InfoItem(name="Capture view item")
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


async def _command(session, source, *, state="requested", ago=timedelta(minutes=3), **fields):
    values = dict(
        command_id=str(ULID()),
        info_source_id=source.info_source_id,
        url=source.url,
        viewport_width=1280,
        viewport_height=800,
        full_page=True,
        issued_at=datetime.now(UTC) - ago,
        state=state,
    )
    values.update(fields)
    command = CaptureCommand(**values)
    session.add(command)
    await session.flush()
    return command


async def _stored(session, source, **fields):
    values = dict(
        content_fingerprint=DIGEST,
        blob_uri=TEMP,
        media_type="image/png",
        size_bytes=len(PNG),
        image_width=1280,
        image_height=2400,
        final_url=source.url,
        captured_at=datetime.now(UTC) - timedelta(minutes=2),
        blob_expires_at=datetime.now(UTC) + timedelta(days=7),
    )
    values.update(fields)
    return await _command(session, source, state="stored", **values)


async def _detail(client, item):
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert r.status_code == 200
    return r.text


def _block(text: str) -> str:
    """The ``#ii-capture`` block alone, up to the next section."""
    start = text.rindex("<div", 0, text.index('id="ii-capture"'))
    return text[start:].split('aria-label="Watcher"')[0]


# ---------------------------------------------------------------------------
# 1. Which source
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_active_binding_shows_no_block(client, session, capture_on):
    item = InfoItem(name="Unbound")
    session.add(item)
    await session.flush()
    text = await _detail(client, item)
    assert 'id="ii-capture"' not in text


@pytest.mark.asyncio
async def test_a_previous_primarys_capture_never_shows(client, session, capture_on, storage):
    """Succession history: the deactivated source keeps its capture on its own page."""
    item, old = await _item_with_source(session, url="https://example.com/old", active=False)
    old_command = await _stored(session, old)
    new = InfoSource(url="https://example.com/new", source_specs=[])
    session.add(new)
    await session.flush()
    session.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=new.info_source_id))
    await session.flush()

    block = _block(await _detail(client, item))
    assert "Not captured yet." in block
    assert old_command.command_id not in block
    assert f"/dashboard/info-sources/{new.info_source_id}" in block


@pytest.mark.asyncio
async def test_shows_the_latest_command_only(client, session, capture_on, storage):
    item, source = await _item_with_source(session)
    await _command(session, source, state="failed", reason="timeout", ago=timedelta(hours=2))
    latest = await _stored(session, source, ago=timedelta(minutes=3))

    block = _block(await _detail(client, item))
    assert latest.command_id in block
    assert "timeout" not in block


# ---------------------------------------------------------------------------
# 2. The switch
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_switch_off_says_capture_is_off(client, session, capture_off, storage):
    item, source = await _item_with_source(session)
    await _stored(session, source)

    block = _block(await _detail(client, item))
    assert "Viewport capture is off on this server." in block
    assert "<img" not in block
    # Nothing to follow: the source page renders no card while the switch is off.
    assert "#capture-card" not in block


# ---------------------------------------------------------------------------
# 3. Each state
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_never_captured_says_so_and_links_to_the_source(client, session, capture_on):
    item, source = await _item_with_source(session)

    block = _block(await _detail(client, item))
    assert "Viewport Capture" in block
    assert "Not captured yet." in block
    assert f'href="/dashboard/info-sources/{source.info_source_id}#capture-card"' in block


@pytest.mark.asyncio
async def test_offers_no_button_and_no_form(client, session, capture_on):
    """Issuing and editing stay on the source (#502's scope)."""
    item, source = await _item_with_source(session)
    await _command(session, source)

    block = _block(await _detail(client, item))
    assert "<form" not in block
    assert "<button" not in block
    assert "capture-now" not in block


@pytest.mark.asyncio
async def test_pending_is_static(client, session, capture_on):
    """One polling card in the app: the source's (open question 3)."""
    item, source = await _item_with_source(session)
    await _command(session, source, state="requested")

    block = _block(await _detail(client, item))
    assert "Capture pending" in block
    assert "hx-get" not in block
    assert "hx-trigger" not in block
    assert "source page" in block


@pytest.mark.asyncio
async def test_stored_shows_the_image_from_the_sources_route(client, session, capture_on, storage):
    item, source = await _item_with_source(session)
    command = await _stored(session, source)

    block = _block(await _detail(client, item))
    url = f"/dashboard/info-sources/{source.info_source_id}/captures/{command.command_id}.png"
    assert "Stored" in block
    assert "1280 × 2400 px" in block
    assert f'src="{url}"' in block
    assert "Open full size" in block
    # The bounded scroll region (STYLE.md .capture-image): one tab stop, no link inside.
    region = re.search(r'<div class="capture-image"[^>]*>(.*?)</div>', block, re.S)
    assert region is not None
    assert 'tabindex="0"' in region.group(0) and 'role="region"' in region.group(0)
    assert "<a " not in region.group(1)


@pytest.mark.asyncio
async def test_stored_without_a_reader_says_why_and_renders_no_img(
    client, session, capture_on, no_reader
):
    item, source = await _item_with_source(session)
    await _stored(session, source)

    block = _block(await _detail(client, item))
    assert NOTE_NO_READER in block
    assert "<img" not in block


@pytest.mark.asyncio
async def test_stored_expired_unkept_shows_the_pill_and_no_image(
    client, session, capture_on, storage
):
    """The temp blob is gone and nothing kept it: the pill says so, no <img>, no note."""
    item, source = await _item_with_source(session)
    await _stored(session, source, blob_expires_at=datetime.now(UTC) - timedelta(hours=1))

    block = _block(await _detail(client, item))
    assert "Stored" in block
    assert "status-pill--expired" in block
    assert "<img" not in block
    assert "No image" not in block


@pytest.mark.asyncio
async def test_never_says_captured(client, session, capture_on, storage):
    """Revision History's Captured is Watcher's observation time, not this (#502)."""
    item, source = await _item_with_source(session)
    await _stored(session, source)

    block = _block(await _detail(client, item))
    assert "Captured" not in block
    assert "rendered" in block


@pytest.mark.asyncio
async def test_failed_names_the_reason(client, session, capture_on):
    item, source = await _item_with_source(session)
    await _command(session, source, state="failed", reason="navigation_timeout", status_code=504)

    block = _block(await _detail(client, item))
    assert "Capture failed" in block
    assert "navigation_timeout" in block
    assert "HTTP 504" in block


@pytest.mark.asyncio
async def test_abandoned_says_no_answer(client, session, capture_on):
    item, source = await _item_with_source(session)
    await _command(session, source, state="abandoned", ago=timedelta(hours=2))

    block = _block(await _detail(client, item))
    assert "No answer" in block


@pytest.mark.asyncio
async def test_on_demand_and_around_a_revision(client, session, capture_on, storage):
    item, source = await _item_with_source(session)
    await _stored(session, source)
    assert "on demand" in _block(await _detail(client, item))

    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="f" * 64,
        captured_at=datetime.now(UTC) - timedelta(minutes=10),
    )
    session.add(revision)
    await session.flush()
    await _stored(session, source, source_revision_id=revision.source_revision_id)

    block = _block(await _detail(client, item))
    assert "around revision" in block
    assert f'href="/dashboard/source-revisions/{revision.source_revision_id}"' in block


# ---------------------------------------------------------------------------
# 4. What it costs
# ---------------------------------------------------------------------------


async def _statements(client, test_engine, item) -> tuple[list[str], str]:
    statements: list[str] = []

    def _record(conn, cursor, statement, parameters, context, executemany):
        statements.append(statement)

    event.listen(test_engine.sync_engine, "before_cursor_execute", _record)
    try:
        text = await _detail(client, item)
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", _record)
    assert statements, "before_cursor_execute captured nothing - listener not live"
    return statements, text


def _capture_reads(statements: list[str]) -> list[str]:
    return [s for s in statements if "capture_commands" in s]


@pytest.mark.asyncio
async def test_switch_on_adds_one_read_and_no_storage_read(
    client, session, test_engine, capture_on, storage
):
    item, source = await _item_with_source(session)
    await _stored(session, source)

    statements, text = await _statements(client, test_engine, item)
    assert "<img" in _block(text)
    assert len(_capture_reads(statements)) == 1
    # The browser fetches the PNG from its own route, after this page committed.
    assert storage.gets == []


@pytest.mark.asyncio
async def test_switch_off_reads_no_capture(client, session, test_engine, capture_off):
    item, source = await _item_with_source(session)
    await _stored(session, source)

    statements, _ = await _statements(client, test_engine, item)
    assert _capture_reads(statements) == []
