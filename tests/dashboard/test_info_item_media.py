"""The Media section on InfoItem detail: preservations and processing requests (archiver#687).

``#media``, after Replication. Read-only and static: it doesn't poll and it
doesn't read GCS. Each row's reading comes from ``media_view`` over the
services' own numbers.

1. What renders when nothing was requested
2. Media preservations: the readings, the outputs, the latest command
3. Processing requests: the item's sources, the readings, a stored output
4. A cache answer is the same request: one row, never a second run
5. The cap: newest first, and the rest counted
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.align.spec import FeaturesSpec
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoItemSource,
    InfoSource,
    MediaCommand,
    MediaOutput,
    MediaPreservation,
    ProcessingCommand,
    ProcessingRequest,
)
from src.core.models.domain import Domain
from src.core.services import media_preservation as mp
from src.core.services import processing_requests as pr
from src.dashboard.routes.info_items import MEDIA_CAP

_HEADERS = {"X-ExeDev-UserID": "ext-media", "X-ExeDev-Email": "media@example.com"}
NOW = datetime.now(UTC)
DIGEST = "d" * 64


@pytest.fixture(autouse=True)
def _issuance_off(monkeypatch):
    """The deploy default: both families dark."""
    monkeypatch.delenv(mp.ISSUANCE_ENV, raising=False)
    monkeypatch.delenv(pr.ISSUANCE_ENV, raising=False)
    monkeypatch.delenv(mp.MAX_IN_FLIGHT_ENV, raising=False)
    monkeypatch.delenv(pr.MAX_IN_FLIGHT_ENV, raising=False)
    monkeypatch.delenv("ARCHIVER_MEDIA_REAP_HORIZON", raising=False)


async def _item(session, name: str) -> tuple[InfoItem, InfoSource]:
    item = InfoItem(name=name, rep_fields={})
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    return item, source


def _preservation(item, source, state: str, *, ago: timedelta = timedelta(hours=1), **kw):
    values = dict(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=["full", "analysis-audio/1"],
        kind="video",
        state=state,
        created_at=NOW - ago,
    )
    values.update(kw)
    return MediaPreservation(**values)


def _media_command(preservation, *, ago: timedelta, state="requested", **kw):
    return MediaCommand(
        command_id=str(ULID()),
        preservation_id=preservation.preservation_id,
        attempt=1,
        issued_at=NOW - ago,
        state=state,
        **kw,
    )


def _request(source, state: str, *, ago: timedelta = timedelta(hours=1), **kw):
    values = dict(
        processor="audio_features",
        info_source_id=source.info_source_id,
        input_digests=[DIGEST],
        inputs=[],
        spec={},
        spec_fingerprint="fp",
        state=state,
        created_at=NOW - ago,
    )
    values.update(kw)
    return ProcessingRequest(**values)


def _process_command(request, *, ago: timedelta, state="requested", **kw):
    return ProcessingCommand(
        command_id=str(ULID()),
        request_id=request.request_id,
        attempt=1,
        issued_at=NOW - ago,
        state=state,
        **kw,
    )


async def _section(client, item) -> str:
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    assert r.status_code == 200
    html = r.text
    start = html.index('<section id="media"')
    return html[start : html.index("</section>", start)]


def _block(html: str, row_id) -> str:
    start = html.index(f'id="media-row-{row_id}"')
    return html[start : html.index("</tr>", start)]


# ---------------------------------------------------------------------------
# 1. Nothing requested
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_item_with_nothing_requested_says_so_with_no_table(client, session):
    item, _ = await _item(session, "Media none")

    html = await _section(client, item)

    assert "No media preserved." in html
    assert "No processing requests." in html
    assert "<table" not in html


@pytest.mark.asyncio
async def test_the_section_neither_polls_nor_comes_after_anything_but_replication(client, session):
    item, source = await _item(session, "Media static")
    session.add(_preservation(item, source, "queued"))
    await session.flush()

    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    html = await _section(client, item)

    assert "hx-trigger" not in html and "hx-get" not in html
    assert r.text.index('id="replication"') < r.text.index('<section id="media"')


# ---------------------------------------------------------------------------
# 2. Media preservations
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_queued_preservation_with_issuance_off_says_nothing_is_sent(client, session):
    item, source = await _item(session, "Media off")
    queued = _preservation(item, source, "queued")
    session.add(queued)
    await session.flush()

    row = _block(await _section(client, item), queued.preservation_id)

    assert 'data-reading="issuance_off"' in row
    assert "Issuance is off on this server" in row


@pytest.mark.asyncio
async def test_a_queued_preservation_with_issuance_on_waits_on_the_services_count(
    client, session, monkeypatch
):
    monkeypatch.setenv(mp.ISSUANCE_ENV, "1")
    item, source = await _item(session, "Media cap")
    busy = _preservation(item, source, "requested", ago=timedelta(hours=3))
    queued = _preservation(item, source, "queued")
    session.add_all([busy, queued])
    await session.flush()
    session.add(_media_command(busy, ago=timedelta(hours=2)))
    await session.flush()

    row = _block(await _section(client, item), queued.preservation_id)

    assert 'data-reading="waiting"' in row
    assert "Waiting for a free slot: 1 of 2 commands open." in row


@pytest.mark.asyncio
async def test_a_queued_preservation_on_a_suspended_host_reads_held(client, session, monkeypatch):
    """archiver#697: dispatch skips it, so the row names the host, not the slot count."""
    monkeypatch.setenv(mp.ISSUANCE_ENV, "1")
    item, source = await _item(session, "Media held")
    host = f"h{ULID()}.example".lower()
    session.add(Domain(name=host, is_active=False))
    source.domain_name = host
    queued = _preservation(item, source, "queued")
    session.add(queued)
    await session.flush()

    row = _block(await _section(client, item), queued.preservation_id)

    assert 'data-reading="held"' in row
    assert f'href="/dashboard/domains/{host}"' in row
    assert "Waiting for a free slot" not in row


@pytest.mark.asyncio
async def test_a_malformed_horizon_warns_once_not_on_every_render(
    client, session, monkeypatch, caplog
):
    """The detail page resolves the horizon per distinct value (archiver#687 CR 4):
    a bad env value warns once, and the page still reads against the default."""
    monkeypatch.setenv("ARCHIVER_MEDIA_REAP_HORIZON", "not-a-horizon-cr4")
    item, source = await _item(session, "Media bad horizon")
    stuck = _preservation(item, source, "requested", ago=timedelta(hours=26))
    session.add(stuck)
    await session.flush()
    session.add(_media_command(stuck, ago=timedelta(hours=25)))
    await session.flush()

    with caplog.at_level(logging.WARNING, logger="src.core.changes.replication_reaper"):
        await _section(client, item)
        html = await _section(client, item)

    warnings = [r for r in caplog.records if "malformed media reap horizon" in r.getMessage()]
    assert len(warnings) == 1
    assert "No answer for over 24 h" in _block(html, stuck.preservation_id)


@pytest.mark.asyncio
async def test_an_in_flight_and_a_stalled_preservation_read_against_the_reapers_horizon(
    client, session, monkeypatch
):
    monkeypatch.setenv("ARCHIVER_MEDIA_REAP_HORIZON", str(17 * 3600))
    item, source = await _item(session, "Media stall")
    flying = _preservation(item, source, "requested", ago=timedelta(hours=3))
    stuck = _preservation(item, source, "requested", ago=timedelta(hours=20))
    session.add_all([flying, stuck])
    await session.flush()
    flying_command = _media_command(flying, ago=timedelta(hours=2))
    session.add_all([flying_command, _media_command(stuck, ago=timedelta(hours=18))])
    await session.flush()

    html = await _section(client, item)

    assert 'data-reading="requested"' in _block(html, flying.preservation_id)
    assert flying_command.command_id in _block(html, flying.preservation_id)
    stalled = _block(html, stuck.preservation_id)
    assert 'data-reading="stalled"' in stalled
    assert "No answer for over 17 h" in stalled


@pytest.mark.asyncio
async def test_a_stored_preservation_lists_each_output_with_its_status(client, session):
    item, source = await _item(session, "Media stored")
    stored = _preservation(item, source, "stored", closed_at=NOW - timedelta(minutes=5))
    session.add(stored)
    await session.flush()
    session.add_all(
        [
            MediaOutput(preservation_id=stored.preservation_id, output="full", status="stored"),
            MediaOutput(
                preservation_id=stored.preservation_id,
                output="analysis-audio/1",
                status="not_applicable",
            ),
        ]
    )
    await session.flush()

    row = _block(await _section(client, item), stored.preservation_id)

    assert 'data-reading="stored"' in row
    assert "<code>full</code>: stored" in row
    assert "<code>analysis-audio/1</code>: not_applicable" in row
    assert "closed " + stored.closed_at.strftime("%Y-%m-%d %H:%M UTC") in row


@pytest.mark.asyncio
async def test_a_stored_output_names_its_permanent_copy(client, session):
    """archiver#700: a kept output has two copies, the cohort's and the publication."""
    item, source = await _item(session, "Media kept")
    stored = _preservation(item, source, "stored", outputs=["full", "audio_track"])
    session.add(stored)
    await session.flush()
    kept = f"gs://co-gcs-replicator/blobs/{DIGEST}.bin"
    session.add_all(
        [
            MediaOutput(
                preservation_id=stored.preservation_id,
                output="full",
                status="stored",
                media_type="video/mp4",
                kept_uri=kept,
            ),
            MediaOutput(
                preservation_id=stored.preservation_id, output="audio_track", status="stored"
            ),
        ]
    )
    await session.flush()

    row = _block(await _section(client, item), stored.preservation_id)

    assert row.count("data-kept-uri") == 1
    assert kept in row


@pytest.mark.asyncio
async def test_a_stored_preservation_whose_kind_the_bytes_contradict_says_so(client, session):
    """archiver#699: `full` is filed under the kind's stem, so a wrong kind is flagged."""
    item, source = await _item(session, "Media kind mismatch")
    stored = _preservation(item, source, "stored", outputs=["full"], kind="video")
    session.add(stored)
    await session.flush()
    session.add(
        MediaOutput(
            preservation_id=stored.preservation_id,
            output="full",
            status="stored",
            media_type="audio/mpeg",
        )
    )
    await session.flush()

    row = _block(await _section(client, item), stored.preservation_id)

    assert 'data-reading="stored"' in row
    assert "data-kind-mismatch" in row
    assert "audio/mpeg" in row


@pytest.mark.asyncio
async def test_a_stored_preservation_whose_kind_agrees_shows_no_mismatch(client, session):
    item, source = await _item(session, "Media kind agrees")
    stored = _preservation(item, source, "stored", outputs=["full"], kind="video")
    session.add(stored)
    await session.flush()
    session.add(
        MediaOutput(
            preservation_id=stored.preservation_id,
            output="full",
            status="stored",
            media_type="video/mp4",
        )
    )
    await session.flush()

    row = _block(await _section(client, item), stored.preservation_id)

    assert "data-kind-mismatch" not in row


@pytest.mark.asyncio
async def test_a_failed_preservation_shows_its_reason_and_detail(client, session):
    item, source = await _item(session, "Media failed")
    failed = _preservation(
        item, source, "failed", reason="origin_refused", detail="HTTP 403 from the origin"
    )
    session.add(failed)
    await session.flush()
    session.add(
        _media_command(failed, ago=timedelta(minutes=50), state="failed", reason="origin_refused")
    )
    await session.flush()

    row = _block(await _section(client, item), failed.preservation_id)

    assert 'data-reading="failed"' in row
    assert "<code>origin_refused</code>" in row and "HTTP 403 from the origin" in row
    assert "attempt 1" in row


# ---------------------------------------------------------------------------
# 3. Processing requests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_requests_on_any_of_the_items_sources_are_listed_and_no_others(client, session):
    item, source = await _item(session, "Proc sources")
    old_source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    stranger = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    session.add_all([old_source, stranger])
    await session.flush()
    session.add(
        InfoItemSource(
            info_item_id=item.info_item_id,
            info_source_id=old_source.info_source_id,
            deactivated_at=NOW - timedelta(days=1),
        )
    )
    mine, previous, theirs = (
        _request(source, "queued"),
        _request(old_source, "queued", processor="align"),
        _request(stranger, "queued"),
    )
    session.add_all([mine, previous, theirs])
    await session.flush()

    html = await _section(client, item)

    assert f'id="media-row-{mine.request_id}"' in html
    assert f'id="media-row-{previous.request_id}"' in html
    assert f'id="media-row-{theirs.request_id}"' not in html


@pytest.mark.asyncio
async def test_processing_readings_use_their_own_switch_cap_and_horizon(
    client, session, monkeypatch
):
    monkeypatch.setenv(pr.ISSUANCE_ENV, "1")
    # 1, not media's default 2: a cap of its own, and under the ceiling (archiver#695).
    monkeypatch.setenv(pr.MAX_IN_FLIGHT_ENV, "1")
    item, source = await _item(session, "Proc readings")
    queued = _request(source, "queued")
    stuck = _request(source, "requested", ago=timedelta(hours=30))
    session.add_all([queued, stuck])
    await session.flush()
    session.add(_process_command(stuck, ago=pr.DEFAULT_REAP_HORIZON))
    await session.flush()

    html = await _section(client, item)

    assert "Waiting for a free slot: 1 of 1 commands open." in _block(html, queued.request_id)
    assert "No answer for over 24 h" in _block(html, stuck.request_id)


@pytest.mark.asyncio
async def test_a_stored_request_shows_its_output_but_never_reads_it(client, session):
    item, source = await _item(session, "Proc stored")
    stored = _request(
        source,
        "stored",
        processor="align",
        empty=False,
        output_digest="sha256:" + "e" * 64,
        output_uri="gs://co-gcs-processor/blobs/" + "e" * 64 + ".bin",
        output_size_bytes=2048,
        output_media_type="application/vnd.cannobserv.alignment+json",
        processor_version="1.4.0",
        closed_at=NOW,
    )
    empty = _request(source, "stored", empty=True, processor_version="1.4.0", closed_at=NOW)
    session.add_all([stored, empty])
    await session.flush()

    html = await _section(client, item)
    row = _block(html, stored.request_id)

    assert "sha256:" + "e" * 64 in row
    assert "application/vnd.cannobserv.alignment+json" in row
    assert "2,048 bytes" in row and "processor 1.4.0" in row
    assert "Empty: no output" in _block(html, empty.request_id)
    assert "output_inline" not in html


# ---------------------------------------------------------------------------
# 4. A cache answer
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_repeat_answered_from_the_cache_adds_no_row(client, session):
    """The 200 writes nothing: the repeat is the same request, not a second run."""
    item, source = await _item(session, "Proc cache")
    preservation = _preservation(item, source, "stored")
    session.add(preservation)
    await session.flush()
    session.add(
        MediaOutput(
            preservation_id=preservation.preservation_id,
            output="analysis-audio/1",
            status="stored",
            content_fingerprint=DIGEST,
            uri=f"gs://co-gcs-replicator/blobs/{DIGEST}.bin",  # as reported (archiver#698)
        )
    )
    await session.flush()

    first, created = await pr.request_processing(
        session, processor="audio_features", inputs=[DIGEST], spec=None
    )
    again, created_again = await pr.request_processing(
        session, processor="audio_features", inputs=[DIGEST], spec=None
    )
    await session.flush()

    html = await _section(client, item)

    assert (created, created_again) == (True, False)
    assert again.request_id == first.request_id
    assert html.count('id="media-row-') == 2  # the preservation and one request
    assert first.spec_fingerprint == FeaturesSpec().fingerprint()


# ---------------------------------------------------------------------------
# 5. The cap
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_each_block_shows_the_newest_and_counts_the_rest(client, session):
    item, source = await _item(session, "Media cap rows")
    rows = [
        _preservation(item, source, "queued", ago=timedelta(minutes=i))
        for i in range(MEDIA_CAP + 2)
    ]
    session.add_all(rows)
    await session.flush()

    html = await _section(client, item)

    assert html.count('id="media-row-') == MEDIA_CAP
    assert f'id="media-row-{rows[0].preservation_id}"' in html
    assert f"Showing the newest {MEDIA_CAP} of {MEDIA_CAP + 2}." in html
