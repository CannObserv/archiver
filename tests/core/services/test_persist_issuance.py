"""Issuing ``content.persist`` (archiver#276 PR C, replicator persist contract).

What is pinned here:

- **Off unless switched on.** ``ARCHIVER_PERSIST_ISSUANCE`` gates every issue,
  because the go-live order is Replicator enables, *then* Archiver issues
  (broker#64): a command sent before ``replicator.persist`` existed would never
  be delivered.
- **One open command per digest.** The object belongs to its digest, and a
  success stamps every revision carrying it, so a second open command for the
  same bytes buys nothing (decision 3).
- **The pair travels together (P4).** The command carries the revision's
  ``blob_fingerprint`` and ``content_cache_uri`` as recorded, never a rebuilt URI.
- **The reaper re-issues (P3).** Silence means Replicator is still retrying, so
  an open command past the horizon is abandoned and, within a cap, re-issued
  under a fresh ``command_id``. A duplicate persist is a no-op success, which
  is why re-issue is safe here and is not for replicate.
"""

import logging
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from co_core.pure.adapters.bus.streams import CONTENT_PERSIST
from co_core.pure.models.changes import ContentPersistCommand
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    CaptureCommand,
    ChangesOutboxRow,
    InfoSource,
    PersistCommand,
    SourceRevision,
)
from src.core.replication.permanent_store import PERMANENT_BUCKET, permanent_blob_uri
from src.core.services import persist_issuance
from src.core.services.persist_issuance import (
    MAX_REISSUES,
    REASON_NO_FACT,
    issuance_enabled,
    issue_capture_persist,
    issue_persist,
    persist_missing_captures,
    reap_open_persists,
    revision_store_commands,
    revision_store_commands_by_digest,
)
from src.core.services.persist_writeback import (
    STATE_ABANDONED,
    STATE_FAILED,
    STATE_PERSISTED,
    STATE_REQUESTED,
)

DIGEST = "a" * 64
OTHER_DIGEST = "b" * 64
BLOB_URI = f"gs://co-gcs-blobs/blobs/{DIGEST}.bin"
HORIZON = timedelta(hours=6)


@pytest.fixture
def enabled(monkeypatch):
    monkeypatch.setenv(persist_issuance.ISSUANCE_ENV, "1")


async def _revision(
    session,
    *,
    url: str = "https://example.com/persist-issue",
    digest: str | None = DIGEST,
    uri: str | None = BLOB_URI,
    fp: str = "a",
    **overrides,
) -> SourceRevision:
    source = InfoSource(url=url, source_specs=[])
    session.add(source)
    await session.flush()
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + fp * 64,
        captured_at=datetime.now(UTC),
        blob_fingerprint=digest,
        content_cache_uri=uri,
        **{"source_media_type": "text/html", **overrides},
    )
    session.add(revision)
    await session.flush()
    return revision


async def _count(session, model, *where) -> int:
    return (
        await session.execute(select(func.count()).select_from(model).where(*where))
    ).scalar_one()


async def _persist_outbox(session) -> list[ChangesOutboxRow]:
    result = await session.execute(
        select(ChangesOutboxRow).where(ChangesOutboxRow.topic == CONTENT_PERSIST)
    )
    return list(result.scalars().all())


# --- the switch ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, False), ("", False), ("0", False), ("no", False), ("1", True), (" TRUE ", True)],
)
def test_issuance_is_off_unless_switched_on(raw, expected):
    assert issuance_enabled(raw) is expected


@pytest.mark.asyncio
async def test_nothing_is_issued_while_switched_off(session, monkeypatch):
    monkeypatch.delenv(persist_issuance.ISSUANCE_ENV, raising=False)
    revision = await _revision(session)

    assert await issue_persist(session, revision) is None
    assert await _count(session, PersistCommand) == 0
    assert await _persist_outbox(session) == []


# --- issuing ---


@pytest.mark.asyncio
async def test_an_eligible_revision_gets_one_command_and_one_outbox_row(session, enabled):
    revision = await _revision(session)

    command = await issue_persist(session, revision)

    assert command is not None
    assert command.state == STATE_REQUESTED
    assert command.source_revision_id == revision.source_revision_id
    assert command.content_fingerprint == DIGEST
    assert command.blob_uri == BLOB_URI
    assert command.media_type == "text/html"
    [row] = await _persist_outbox(session)
    assert row.payload["command_id"] == command.command_id
    assert row.payload["content_fingerprint"] == DIGEST
    assert row.payload["blob_uri"] == BLOB_URI
    assert row.payload["media_type"] == "text/html"
    assert row.payload["event_type"] == "content_persist"


@pytest.mark.asyncio
async def test_an_unknown_media_type_is_sent_as_octet_stream(session, enabled):
    revision = await _revision(session, source_media_type=None)

    command = await issue_persist(session, revision)

    assert command.media_type == "application/octet-stream"


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"digest": None},
        {"uri": None},
        {"persisted_at": datetime(2026, 9, 26, tzinfo=UTC)},
    ],
    ids=["no-digest", "no-blob", "already-persisted"],
)
async def test_an_ineligible_revision_is_not_issued(session, enabled, overrides):
    revision = await _revision(session, **overrides)

    assert await issue_persist(session, revision) is None
    assert await _count(session, PersistCommand) == 0


@pytest.mark.asyncio
async def test_an_open_command_for_the_same_bytes_suppresses_a_second(session, enabled):
    """Another source's revision with identical bytes: its success stamps both."""
    first = await _revision(session, url="https://example.com/one")
    second = await _revision(session, url="https://example.com/two", fp="b")
    await issue_persist(session, first)

    assert await issue_persist(session, second) is None
    assert await _count(session, PersistCommand) == 1


@pytest.mark.asyncio
async def test_a_closed_command_does_not_block_a_rearm(session, enabled):
    """Decision 3's retry path: after a terminal failure, the next occasion re-issues."""
    revision = await _revision(session)
    failed = await issue_persist(session, revision)
    failed.state = STATE_FAILED
    failed.closed_at = datetime.now(UTC)

    again = await issue_persist(session, revision)

    assert again is not None
    assert again.command_id != failed.command_id


@pytest.mark.asyncio
@pytest.mark.parametrize("switched_on", [True, False])
async def test_bytes_already_kept_are_adopted_not_reissued(session, monkeypatch, switched_on):
    """Another revision's success already names this digest: its persisted_at is
    the digest's minimum over every fact, so the new revision takes it and no
    command goes out. Knowledge, not issuance, so the switch does not gate it (CR 11)."""
    if switched_on:
        monkeypatch.setenv(persist_issuance.ISSUANCE_ENV, "1")
    kept_at = datetime(2026, 9, 26, 12, 0, tzinfo=UTC)
    await _revision(session, url="https://example.com/kept", persisted_at=kept_at)
    later = await _revision(session, url="https://example.com/later", fp="b")

    assert await issue_persist(session, later) is None
    assert later.persisted_at == kept_at
    assert await _count(session, PersistCommand) == 0


@pytest.mark.asyncio
async def test_issuance_does_not_commit(session, enabled):
    revision = await _revision(session)
    await issue_persist(session, revision)

    await session.rollback()

    assert await _count(session, PersistCommand) == 0


# --- the reaper ---


async def _stale(session, revision, *, age: timedelta = HORIZON + timedelta(minutes=1)):
    command = await issue_persist(session, revision)
    command.issued_at = datetime.now(UTC) - age
    await session.flush()
    return command


@pytest.mark.asyncio
async def test_a_silent_command_is_abandoned_and_reissued(session, enabled):
    revision = await _revision(session)
    stale = await _stale(session, revision)

    abandoned, reissued = await reap_open_persists(session, horizon=HORIZON)

    assert (abandoned, reissued) == (1, 1)
    assert stale.state == STATE_ABANDONED
    assert stale.reason == REASON_NO_FACT
    assert stale.closed_at is not None
    fresh = (
        await session.execute(select(PersistCommand).where(PersistCommand.state == STATE_REQUESTED))
    ).scalar_one()
    assert fresh.command_id != stale.command_id
    assert fresh.content_fingerprint == DIGEST
    assert len(await _persist_outbox(session)) == 2


@pytest.mark.asyncio
async def test_a_recent_command_is_left_open(session, enabled):
    revision = await _revision(session)
    await _stale(session, revision, age=timedelta(minutes=5))

    assert await reap_open_persists(session, horizon=HORIZON) == (0, 0)


@pytest.mark.asyncio
async def test_switched_off_the_reaper_abandons_without_reissuing(session, enabled, monkeypatch):
    revision = await _revision(session)
    await _stale(session, revision)
    monkeypatch.delenv(persist_issuance.ISSUANCE_ENV)

    assert await reap_open_persists(session, horizon=HORIZON) == (1, 0)
    assert await _count(session, PersistCommand, PersistCommand.state == STATE_REQUESTED) == 0


@pytest.mark.asyncio
async def test_a_revision_persisted_meanwhile_is_not_reissued(session, enabled):
    """Another command for the same digest succeeded while this one was silent."""
    revision = await _revision(session)
    await _stale(session, revision)
    revision.persisted_at = datetime.now(UTC)

    assert await reap_open_persists(session, horizon=HORIZON) == (1, 0)


async def _raw_command(
    session, revision, *, state: str = STATE_REQUESTED, age: timedelta = HORIZON * 2
) -> PersistCommand:
    """A command row as an earlier pass left it, bypassing issuance's dedupe."""
    command = PersistCommand(
        command_id=f"pcmd-{await _count(session, PersistCommand)}",
        source_revision_id=revision.source_revision_id,
        content_fingerprint=revision.blob_fingerprint,
        blob_uri=revision.content_cache_uri,
        media_type="text/html",
        state=state,
        issued_at=datetime.now(UTC) - age,
        closed_at=None if state == STATE_REQUESTED else datetime.now(UTC) - age,
    )
    session.add(command)
    await session.flush()
    return command


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prior_abandoned", "expected"), [(MAX_REISSUES - 1, (1, 1)), (MAX_REISSUES, (1, 0))]
)
async def test_reissues_stop_at_the_cap(session, enabled, prior_abandoned, expected):
    """A digest nothing ever answers gets MAX_REISSUES more tries, then is left
    abandoned rather than re-issued forever."""
    revision = await _revision(session)
    for _ in range(prior_abandoned):
        await _raw_command(session, revision, state=STATE_ABANDONED)
    await _raw_command(session, revision)

    assert await reap_open_persists(session, horizon=HORIZON) == expected


@pytest.mark.asyncio
async def test_two_silent_commands_for_one_digest_reissue_once(session, enabled):
    """Two revisions sharing bytes can each hold a command from before dedupe saw
    the other; one re-issue covers both, since a success stamps every revision."""
    first = await _revision(session, url="https://example.com/one")
    second = await _revision(session, url="https://example.com/two", fp="b")
    await _raw_command(session, first)
    await _raw_command(session, second)

    assert await reap_open_persists(session, horizon=HORIZON) == (2, 1)


@pytest.mark.asyncio
async def test_a_reissue_follows_the_digest_not_the_occasioning_revision(session, enabled):
    """The occasioning revision moved to new bytes (decision 2) and already holds
    a command for them; another revision still carries the abandoned digest and
    is the one to re-issue from (CR 9)."""
    moved = await _revision(session, url="https://example.com/moved")
    still = await _revision(
        session,
        url="https://example.com/still",
        fp="b",
        content_cache_expires_at=datetime.now(UTC) + timedelta(days=5),
    )
    await _raw_command(session, moved)
    moved.blob_fingerprint = OTHER_DIGEST
    moved.content_cache_uri = f"gs://co-gcs-blobs/blobs/{OTHER_DIGEST}.bin"
    await issue_persist(session, moved)

    assert await reap_open_persists(session, horizon=HORIZON) == (1, 1)
    reissue = (
        await session.execute(
            select(PersistCommand).where(
                PersistCommand.state == STATE_REQUESTED,
                PersistCommand.content_fingerprint == DIGEST,
            )
        )
    ).scalar_one()
    assert reissue.source_revision_id == still.source_revision_id


@pytest.mark.asyncio
async def test_a_persisted_command_is_never_reaped(session, enabled):
    revision = await _revision(session)
    command = await _stale(session, revision)
    command.state = STATE_PERSISTED
    command.closed_at = datetime.now(UTC)

    assert await reap_open_persists(session, horizon=HORIZON) == (0, 0)


# --- the ledger a revision's bytes have (archiver#299, the item page's read) ---


@pytest.mark.asyncio
async def test_revision_store_commands_are_the_digests_newest_first(session):
    """What the reaper counts: each carrier's rows, none in the captures bucket."""
    revision = await _revision(session)
    carrier = await _revision(session, url="https://example.com/same-bytes")
    other = await _revision(session, url="https://example.com/other", digest=OTHER_DIGEST)
    oldest = await _raw_command(session, revision, state=STATE_ABANDONED, age=HORIZON * 3)
    newest = await _raw_command(session, carrier, age=timedelta(seconds=1))
    await _raw_command(session, other, state=STATE_FAILED, age=timedelta(seconds=2))
    capture = await _stored_capture(session, digest=DIGEST)
    session.add(
        PersistCommand(
            command_id="pcmd-capture-bucket",
            capture_command_id=capture.command_id,
            content_fingerprint=DIGEST,
            blob_uri=f"gs://co-gcs-captures/temp/{DIGEST}.bin",
            media_type="image/png",
            state=STATE_REQUESTED,
        )
    )
    await session.flush()

    rows = await revision_store_commands(session, DIGEST)
    assert [r.command_id for r in rows] == [newest.command_id, oldest.command_id]


@pytest.mark.asyncio
async def test_revision_store_commands_by_digest_groups_each_digest_newest_first(session):
    """Revision History's batch (archiver#652): the single-digest read's rows, per digest."""
    revision = await _revision(session)
    carrier = await _revision(session, url="https://example.com/same-bytes")
    other = await _revision(session, url="https://example.com/other", digest=OTHER_DIGEST)
    unasked = await _revision(session, url="https://example.com/unasked", digest="c" * 64)
    oldest = await _raw_command(session, revision, state=STATE_ABANDONED, age=HORIZON * 3)
    newest = await _raw_command(session, carrier, age=timedelta(seconds=1))
    failed = await _raw_command(session, other, state=STATE_FAILED, age=timedelta(seconds=2))
    await _raw_command(session, unasked)
    capture = await _stored_capture(session, digest=DIGEST)
    session.add(
        PersistCommand(
            command_id="pcmd-capture-bucket-batch",
            capture_command_id=capture.command_id,
            content_fingerprint=DIGEST,
            blob_uri=f"gs://co-gcs-captures/temp/{DIGEST}.bin",
            media_type="image/png",
            state=STATE_REQUESTED,
        )
    )
    await session.flush()

    rows = await revision_store_commands_by_digest(
        session, [DIGEST, OTHER_DIGEST, DIGEST, "d" * 64]
    )
    assert {d: [r.command_id for r in cs] for d, cs in rows.items()} == {
        DIGEST: [newest.command_id, oldest.command_id],
        OTHER_DIGEST: [failed.command_id],
    }
    assert rows[DIGEST] == await revision_store_commands(session, DIGEST)


@pytest.mark.asyncio
async def test_revision_store_commands_by_digest_of_nothing_reads_nothing(session):
    with patch.object(session, "execute", side_effect=AssertionError("read the ledger")):
        assert await revision_store_commands_by_digest(session, []) == {}


# --- the permanent store ---


def test_the_permanent_uri_is_derived_from_the_digest():
    assert PERMANENT_BUCKET == "co-gcs-replicator"
    assert permanent_blob_uri(DIGEST) == f"gs://co-gcs-replicator/blobs/{DIGEST}.bin"


# --- a stored capture's persist (archiver#380 slice B, capture contract C3) ---

CAPTURE_DIGEST = "c" * 64
CAPTURE_URI = f"gs://co-gcs-blobs/blobs/{CAPTURE_DIGEST}.bin"


async def _stored_capture(
    session,
    *,
    digest: str = CAPTURE_DIGEST,
    url: str = "https://example.com/capture-persist",
    expires_in: timedelta | None = timedelta(days=7),
    **overrides,
) -> CaptureCommand:
    source = InfoSource(url=url, source_specs=[])
    session.add(source)
    await session.flush()
    values = dict(
        command_id=str(ULID()),
        info_source_id=source.info_source_id,
        url=url,
        viewport_width=1280,
        viewport_height=800,
        full_page=True,
        state="stored",
        content_fingerprint=digest,
        blob_uri=f"gs://co-gcs-blobs/blobs/{digest}.bin",
        media_type="image/png",
        blob_expires_at=None if expires_in is None else datetime.now(UTC) + expires_in,
    )
    values.update(overrides)
    capture = CaptureCommand(**values)
    session.add(capture)
    await session.flush()
    return capture


@pytest.mark.asyncio
async def test_a_stored_capture_gets_one_persist_with_the_facts_values(session, enabled):
    capture = await _stored_capture(session)

    command = await issue_capture_persist(session, capture)
    await session.flush()

    assert command is not None
    assert command.capture_command_id == capture.command_id
    assert command.source_revision_id is None
    assert command.state == STATE_REQUESTED
    [row] = await _persist_outbox(session)
    wire = ContentPersistCommand.model_validate(row.payload)
    # C3: the fact's three values, verbatim.
    assert wire.command_id == command.command_id
    assert wire.content_fingerprint == CAPTURE_DIGEST
    assert wire.blob_uri == CAPTURE_URI
    assert wire.media_type == "image/png"


@pytest.mark.asyncio
async def test_nothing_is_issued_for_a_capture_while_switched_off(session, monkeypatch):
    monkeypatch.delenv(persist_issuance.ISSUANCE_ENV, raising=False)
    capture = await _stored_capture(session)
    assert await issue_capture_persist(session, capture) is None
    assert await _persist_outbox(session) == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "overrides",
    [
        {"state": "requested"},
        {"state": "failed"},
        {"content_fingerprint": None},
        {"blob_uri": None},
        {"persisted_at": datetime(2026, 11, 11, tzinfo=UTC)},
    ],
)
async def test_an_ineligible_capture_is_not_issued(session, enabled, overrides):
    capture = await _stored_capture(session, **overrides)
    assert await issue_capture_persist(session, capture) is None
    assert await _persist_outbox(session) == []


@pytest.mark.asyncio
async def test_an_expired_capture_is_not_issued(session, enabled):
    """Past blob_expires_at the temp bytes may be gone; a persist would only fail."""
    capture = await _stored_capture(session, expires_in=-timedelta(minutes=1))
    assert await issue_capture_persist(session, capture) is None
    assert await _persist_outbox(session) == []


@pytest.mark.asyncio
async def test_an_unknown_horizon_is_issued(session, enabled):
    capture = await _stored_capture(session, expires_in=None)
    assert await issue_capture_persist(session, capture) is not None


@pytest.mark.asyncio
async def test_an_open_persist_for_the_digest_suppresses_a_capture_persist(session, enabled):
    first = await _stored_capture(session)
    twin = await _stored_capture(session, url="https://example.com/capture-twin")
    assert await issue_capture_persist(session, first) is not None
    await session.flush()
    assert await issue_capture_persist(session, twin) is None
    assert len(await _persist_outbox(session)) == 1


@pytest.mark.asyncio
async def test_bytes_already_kept_are_adopted_for_a_capture(session, enabled):
    kept_at = datetime(2026, 11, 1, tzinfo=UTC)
    await _stored_capture(session, persisted_at=kept_at)
    twin = await _stored_capture(session, url="https://example.com/capture-twin")

    assert await issue_capture_persist(session, twin) is None
    assert twin.persisted_at == kept_at
    assert await _persist_outbox(session) == []


# --- the capture catch-up: lost, failed or never-issued persists ---


@pytest.mark.asyncio
async def test_the_catch_up_issues_for_a_stored_unpersisted_capture(session, enabled):
    """A capture stored while issuance was off, or before slice B shipped."""
    capture = await _stored_capture(session)

    assert await persist_missing_captures(session) == 1
    [command] = (await session.execute(select(PersistCommand))).scalars().all()
    assert command.capture_command_id == capture.command_id


@pytest.mark.asyncio
async def test_the_catch_up_reissues_after_an_abandon_or_a_failure(session, enabled):
    capture = await _stored_capture(session)
    first = await issue_capture_persist(session, capture)
    first.state = STATE_FAILED
    first.closed_at = datetime.now(UTC)
    await session.flush()

    assert await persist_missing_captures(session) == 1
    assert await _count(session, PersistCommand) == 2


@pytest.mark.asyncio
async def test_the_catch_up_skips_an_open_persist(session, enabled):
    capture = await _stored_capture(session)
    await issue_capture_persist(session, capture)
    await session.flush()
    assert await persist_missing_captures(session) == 0


@pytest.mark.asyncio
async def test_the_catch_up_stops_at_the_cap(session, enabled):
    capture = await _stored_capture(session)
    for _ in range(1 + MAX_REISSUES):
        command = await issue_capture_persist(session, capture)
        command.state = STATE_ABANDONED
        command.closed_at = datetime.now(UTC)
        await session.flush()

    assert await persist_missing_captures(session) == 0


@pytest.mark.asyncio
async def test_the_catch_up_skips_persisted_expired_and_unstored(session, enabled):
    await _stored_capture(session, persisted_at=datetime(2026, 11, 1, tzinfo=UTC))
    await _stored_capture(
        session, digest="d" * 64, url="https://e.com/1", expires_in=-timedelta(minutes=1)
    )
    await _stored_capture(session, digest="e" * 64, url="https://e.com/2", state="requested")
    assert await persist_missing_captures(session) == 0


@pytest.mark.asyncio
async def test_the_catch_up_issues_once_per_digest(session, enabled):
    await _stored_capture(session)
    await _stored_capture(session, url="https://example.com/capture-twin")
    assert await persist_missing_captures(session) == 1


@pytest.mark.asyncio
async def test_the_catch_up_issues_nothing_while_switched_off(session, monkeypatch):
    monkeypatch.delenv(persist_issuance.ISSUANCE_ENV, raising=False)
    await _stored_capture(session)
    assert await persist_missing_captures(session) == 0


@pytest.mark.asyncio
async def test_the_reaper_does_not_reissue_a_capture_persist_from_a_revision(session, enabled):
    """reap_open_persists abandons a silent capture persist; its re-issue is the
    catch-up's, which reads the capture's own blob_uri."""
    capture = await _stored_capture(session)
    command = await issue_capture_persist(session, capture)
    command.issued_at = datetime.now(UTC) - HORIZON - timedelta(minutes=1)
    await session.flush()

    abandoned, reissued = await reap_open_persists(session, horizon=HORIZON)

    assert (abandoned, reissued) == (1, 0)
    assert command.state == STATE_ABANDONED


async def _capped(session, *, closed_ago: timedelta) -> CaptureCommand:
    capture = await _stored_capture(session)
    for _ in range(1 + MAX_REISSUES):
        command = await issue_capture_persist(session, capture)
        command.state = STATE_FAILED
        command.closed_at = datetime.now(UTC) - closed_ago
        await session.flush()
    return capture


@pytest.mark.asyncio
async def test_the_cap_warns_on_the_sweep_after_the_last_command_closed(session, enabled):
    """CR 12: one WARNING when the cap is reached, not one per sweep until expiry."""
    await _capped(session, closed_ago=timedelta(minutes=2))
    with patch.object(persist_issuance.logger, "log") as log:
        await persist_missing_captures(session)
    assert [(c.args[0], c.args[1]) for c in log.call_args_list] == [
        (logging.WARNING, "Capture persist cap reached; the capture expires with the temp store")
    ]


@pytest.mark.asyncio
async def test_the_cap_is_quiet_on_later_sweeps(session, enabled):
    await _capped(session, closed_ago=timedelta(hours=2))
    with patch.object(persist_issuance.logger, "log") as log:
        assert await persist_missing_captures(session) == 0
    assert [c.args[0] for c in log.call_args_list] == [logging.DEBUG]


@pytest.mark.asyncio
async def test_a_revision_adopts_bytes_a_capture_already_kept(session, monkeypatch):
    """CR 14: the digest owns the object, so adoption reads captures too."""
    monkeypatch.setenv(persist_issuance.ISSUANCE_ENV, "1")
    kept_at = datetime(2026, 11, 1, tzinfo=UTC)
    await _stored_capture(session, digest=DIGEST, persisted_at=kept_at)
    revision = await _revision(session)

    assert await issue_persist(session, revision) is None
    assert revision.persisted_at == kept_at
    assert await _persist_outbox(session) == []


# --- one object per store (archiver#380 D4) ---

CAPTURES_TEMP = "gs://co-gcs-captures/temp"


@pytest.mark.asyncio
async def test_a_capture_in_its_own_bucket_adopts_only_from_that_bucket(session, enabled):
    """Bytes kept with the revisions are no copy in the captures bucket: issue one there."""
    kept_at = datetime(2026, 11, 1, tzinfo=UTC)
    await _stored_capture(session, persisted_at=kept_at)  # kept in the old store
    capture = await _stored_capture(
        session,
        url="https://example.com/capture-new-store",
        blob_uri=f"{CAPTURES_TEMP}/{CAPTURE_DIGEST}.bin",
    )

    command = await issue_capture_persist(session, capture)

    assert command is not None
    assert capture.persisted_at is None
    assert command.blob_uri == f"{CAPTURES_TEMP}/{CAPTURE_DIGEST}.bin"


@pytest.mark.asyncio
async def test_captures_in_the_same_bucket_still_share_one_object(session, enabled):
    kept_at = datetime(2026, 11, 1, tzinfo=UTC)
    uri = f"{CAPTURES_TEMP}/{CAPTURE_DIGEST}.bin"
    await _stored_capture(session, blob_uri=uri, persisted_at=kept_at)
    twin = await _stored_capture(session, url="https://example.com/capture-twin", blob_uri=uri)

    assert await issue_capture_persist(session, twin) is None
    assert twin.persisted_at == kept_at


@pytest.mark.asyncio
async def test_a_revision_does_not_adopt_from_the_captures_bucket(session, monkeypatch):
    monkeypatch.setenv(persist_issuance.ISSUANCE_ENV, "1")
    kept_at = datetime(2026, 11, 1, tzinfo=UTC)
    await _stored_capture(
        session,
        digest=DIGEST,
        blob_uri=f"{CAPTURES_TEMP}/{DIGEST}.bin",
        persisted_at=kept_at,
    )
    revision = await _revision(session)

    command = await issue_persist(session, revision)

    assert command is not None
    assert revision.persisted_at is None


@pytest.mark.asyncio
async def test_an_open_persist_in_one_store_does_not_block_the_other(session, enabled):
    revision_capture = await _stored_capture(session)  # old store
    first = await issue_capture_persist(session, revision_capture)
    assert first is not None
    capture = await _stored_capture(
        session,
        url="https://example.com/capture-new-store",
        blob_uri=f"{CAPTURES_TEMP}/{CAPTURE_DIGEST}.bin",
    )

    assert await issue_capture_persist(session, capture) is not None


@pytest.mark.asyncio
async def test_the_catch_up_counts_and_dedupes_per_store(session, enabled):
    """A static page re-captured after the split can render the very same PNG digest."""
    old = await _stored_capture(session)  # old store, owed a persist
    for i in range(1 + persist_issuance.MAX_REISSUES):  # its cap is spent
        session.add(
            PersistCommand(
                command_id=f"spent-{i}",
                capture_command_id=old.command_id,
                content_fingerprint=CAPTURE_DIGEST,
                blob_uri=old.blob_uri,
                media_type="image/png",
                state="failed",
                closed_at=datetime.now(UTC) - timedelta(days=1),
            )
        )
    new = await _stored_capture(
        session,
        url="https://example.com/capture-new-store",
        blob_uri=f"{CAPTURES_TEMP}/{CAPTURE_DIGEST}.bin",
    )
    await session.flush()

    assert await persist_missing_captures(session) == 1
    issued = (
        (await session.execute(select(PersistCommand).where(PersistCommand.state == "requested")))
        .scalars()
        .all()
    )
    assert [c.capture_command_id for c in issued] == [new.command_id]


async def _captures_store_command(session, *, state: str, digest: str = DIGEST) -> PersistCommand:
    """A persist sent from co-gcs-captures, as the capture catch-up leaves it."""
    capture = await _stored_capture(
        session,
        digest=digest,
        url=f"https://example.com/captures-store-{await _count(session, PersistCommand)}",
        blob_uri=f"{CAPTURES_TEMP}/{digest}.bin",
    )
    command = PersistCommand(
        command_id=f"cap-{await _count(session, PersistCommand)}",
        capture_command_id=capture.command_id,
        content_fingerprint=digest,
        blob_uri=capture.blob_uri,
        media_type="image/png",
        state=state,
        issued_at=datetime.now(UTC) - HORIZON * 2,
        closed_at=None if state == STATE_REQUESTED else datetime.now(UTC) - HORIZON,
    )
    session.add(command)
    await session.flush()
    return command


@pytest.mark.asyncio
async def test_a_silent_captures_store_persist_reissues_no_revision(session, enabled):
    """The reaper re-issues only into the revisions' store (#380 D4): a capture's
    re-issue is the catch-up's, from its own bucket."""
    revision = await _revision(session)  # carries the same digest, in the other store
    command = await _captures_store_command(session, state=STATE_REQUESTED)

    assert await reap_open_persists(session, horizon=HORIZON) == (1, 0)
    assert command.state == STATE_ABANDONED
    assert (
        await _count(
            session,
            PersistCommand,
            PersistCommand.source_revision_id == revision.source_revision_id,
        )
        == 0
    )


@pytest.mark.asyncio
async def test_abandons_in_the_captures_store_do_not_spend_a_revisions_cap(session, enabled):
    revision = await _revision(session)
    for _ in range(MAX_REISSUES):
        await _captures_store_command(session, state=STATE_ABANDONED)
    await _raw_command(session, revision)

    assert await reap_open_persists(session, horizon=HORIZON) == (1, 1)


@pytest.mark.asyncio
async def test_a_capture_in_its_own_bucket_never_adopts_from_a_revision(session, enabled):
    """Across kinds too: a fetched revision's kept bytes are no copy in the captures bucket."""
    revision = await _revision(session, digest=CAPTURE_DIGEST)
    revision.persisted_at = datetime(2026, 11, 1, tzinfo=UTC)
    capture = await _stored_capture(session, blob_uri=f"{CAPTURES_TEMP}/{CAPTURE_DIGEST}.bin")
    await session.flush()

    command = await issue_capture_persist(session, capture)

    assert command is not None
    assert capture.persisted_at is None
