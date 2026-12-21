"""Media preservation: request, dispatch under the throttle, facts, reaper (archiver#662 slice B).

#410's Q7 decision is the spec: one ``content.media`` command per preservation,
listing its outputs; one rendered stem per kept output (§4); ``media_stored``
always closes the command, and a ``media_failed`` closes it only when terminal (§6).
"""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.models.changes import MediaFailedEvent, MediaOutputResult, MediaStoredEvent
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    MediaCommand,
    MediaOutput,
    MediaPreservation,
    RepSpec,
)
from src.core.models.domain import Domain
from src.core.services import media_preservation as mp
from src.core.services.replication_writeback import UnknownCommandError

ON = {mp.ISSUANCE_ENV: "1"}
OFF: dict[str, str] = {}
SHA = "a" * 64
OCCURRED = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)

MEDIA_DOC = {
    "provider": "gcs",
    "credentials_alias": "gcs-publication",
    "purpose": "media",
    "path_template": "media/{event.date_slug}/{media.kind}-tvw/{event.date_slug}-{media.label}-tvw",
    "required_fields": ["event.date_slug"],
    "object_options": {"storage_class": "ARCHIVE"},
}
REVISION_DOC = {
    "provider": "gcs",
    "credentials_alias": "gcs-publication",
    "path_template": "pages/{source_revision.id}.{source_revision.ext}",
    "required_fields": [],
}


async def _item(session, *, bound: bool = True, **item_fields) -> tuple[InfoItem, InfoSource]:
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    item = InfoItem(
        name="hearing", rep_fields={"event": {"date_slug": "2026_12_01"}}, **item_fields
    )
    session.add_all([source, item])
    await session.flush()
    if bound:
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
        await session.flush()
    return item, source


async def _assign(session, item: InfoItem, document: dict = MEDIA_DOC) -> InfoItemRepSpec:
    spec = RepSpec(provider="gcs", name=f"spec-{ULID()}", schema_version=1, document=document)
    session.add(spec)
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime.now(UTC),
    )
    session.add(assignment)
    await session.flush()
    return assignment


async def _media_outbox(session) -> list[dict]:
    rows = (
        await session.execute(
            select(ChangesOutboxRow).where(ChangesOutboxRow.topic == "content.media")
        )
    ).scalars()
    return [row.payload for row in rows]


async def _commands(session, preservation: MediaPreservation) -> list[MediaCommand]:
    rows = await session.execute(
        select(MediaCommand)
        .where(MediaCommand.preservation_id == preservation.preservation_id)
        .order_by(MediaCommand.attempt)
    )
    return list(rows.scalars())


async def _request(session, item, outputs=("analysis-audio/1",), environ=ON, **kw):
    return await mp.request_preservation(
        session, item.info_item_id, outputs=list(outputs), environ=environ, **kw
    )


def _stored(command_id: str, *, outputs=None, occurred_at=OCCURRED) -> MediaStoredEvent:
    return MediaStoredEvent(
        occurred_at=occurred_at,
        command_id=command_id,
        url="https://tvw.org/watch/x",
        info_source_id=str(ULID()),
        tools={"ffmpeg": "7.1"},
        fetched=[
            {
                "url": "https://m-download.invintus.com/x_audio.mp3",
                "via": "invintus",
                "sha256": SHA,
                "size_bytes": 4096,
                "media_type": "audio/mpeg",
                "container_start_us": 0,
                "duration_us": 3_600_000_000,
                "fetched_at": occurred_at,
            }
        ],
        outputs=outputs
        or [
            {
                "output": "analysis-audio/1",
                "status": "stored",
                "content_fingerprint": "b" * 64,
                "uri": "gs://co-gcs-replicator/blobs/" + "b" * 64 + ".bin",
                "media_type": "audio/ogg",
                "size_bytes": 1024,
                "source_sha256": SHA,
                "method": "encoded",
            }
        ],
    )


def _failed(command_id: str, *, terminal: bool, occurred_at=OCCURRED, **kw) -> MediaFailedEvent:
    return MediaFailedEvent(
        occurred_at=occurred_at,
        command_id=command_id,
        url="https://tvw.org/watch/x",
        info_source_id=str(ULID()),
        reason=kw.pop("reason", "origin_refused"),
        terminal=terminal,
        **kw,
    )


# --- settings ---


@pytest.mark.parametrize(
    ("raw", "expected"), [(None, 2), ("", 2), ("3", 3), ("1", 1), ("0", 2), ("-1", 2), ("x", 2)]
)
def test_max_in_flight_defaults_to_two(raw, expected):
    environ = {} if raw is None else {mp.MAX_IN_FLIGHT_ENV: raw}
    assert mp.max_in_flight(environ) == expected


@pytest.mark.parametrize(("raw", "on"), [(None, False), ("0", False), ("1", True), ("on", True)])
def test_issuance_is_off_unless_switched_on(raw, on):
    environ = {} if raw is None else {mp.ISSUANCE_ENV: raw}
    assert mp.issuance_enabled(environ) is on


# --- the request ---


async def test_with_issuance_off_a_request_queues_and_sends_nothing(session):
    item, source = await _item(session)
    preservation, created = await _request(session, item, environ=OFF)
    assert created
    assert preservation.state == "queued"
    assert preservation.info_source_id == source.info_source_id
    assert preservation.url == source.url
    assert await _media_outbox(session) == []


async def test_with_issuance_on_a_request_is_sent(session):
    item, source = await _item(session)
    preservation, _ = await _request(session, item)

    assert preservation.state == "requested"
    [command] = await _commands(session, preservation)
    [payload] = await _media_outbox(session)
    assert payload["event_type"] == "content_media"
    assert payload["command_id"] == command.command_id
    assert payload["outputs"] == ["analysis-audio/1"]
    assert payload["destination"] is None
    assert payload["url"] == source.url
    assert payload["info_source_id"] == str(source.info_source_id)


async def test_kept_outputs_render_one_stem_each(session):
    """#410 §4: full and audio_track of a video item sit in video-*, the rendition in audio-*."""
    item, _ = await _item(session)
    assignment = await _assign(session, item)
    await _assign(session, item, REVISION_DOC)  # a revision assignment is not a candidate

    preservation, _ = await _request(
        session,
        item,
        outputs=["full", "audio_track", "audio_rendition", "analysis-audio/1"],
        kind="video",
    )

    [payload] = await _media_outbox(session)
    assert payload["destination"] == {
        "provider": "gcs",
        "credentials_alias": "gcs-publication",
        "stems": {
            "full": "media/2026_12_01/video-tvw/2026_12_01-video-tvw",
            "audio_track": "media/2026_12_01/video-tvw/2026_12_01-audio-tvw",
            "audio_rendition": "media/2026_12_01/audio-tvw/2026_12_01-audio-tvw",
        },
        "object_options": {"storage_class": "ARCHIVE"},
        "info_item_rep_spec_id": str(assignment.id),
    }
    assert preservation.info_item_rep_spec_id == assignment.id
    assert preservation.destination == payload["destination"]


async def test_an_audio_items_full_is_filed_as_audio(session):
    item, _ = await _item(session)
    await _assign(session, item)
    await _request(session, item, outputs=["full"], kind="audio")
    [payload] = await _media_outbox(session)
    assert payload["destination"]["stems"] == {
        "full": "media/2026_12_01/audio-tvw/2026_12_01-audio-tvw"
    }


async def test_full_needs_the_items_kind(session):
    item, _ = await _item(session)
    await _assign(session, item)
    with pytest.raises(mp.KindRequired):
        await _request(session, item, outputs=["full"])


@pytest.mark.parametrize("outputs", [[], ["full", "full"], ["captions"]])
async def test_outputs_must_be_a_non_empty_unique_known_list(session, outputs):
    item, _ = await _item(session)
    with pytest.raises(mp.InvalidOutputs):
        await _request(session, item, outputs=outputs, kind="video")


async def test_kept_outputs_need_a_media_assignment(session):
    item, _ = await _item(session)
    await _assign(session, item, REVISION_DOC)
    with pytest.raises(mp.NoMediaAssignment):
        await _request(session, item, outputs=["audio_rendition"])


async def test_two_media_assignments_are_ambiguous(session):
    item, _ = await _item(session)
    await _assign(session, item)
    await _assign(session, item)
    with pytest.raises(mp.AmbiguousMediaAssignment):
        await _request(session, item, outputs=["audio_rendition"])


async def test_an_unrenderable_stem_is_refused_before_anything_is_queued(session):
    item, _ = await _item(session)
    item.rep_fields = {}
    await _assign(session, item)
    with pytest.raises(mp.Unrenderable):
        await _request(session, item, outputs=["audio_rendition"])
    assert (await session.execute(select(MediaPreservation))).scalars().all() == []


async def test_an_unknown_item_is_a_lookup_error(session):
    with pytest.raises(LookupError):
        await mp.request_preservation(session, ULID(), outputs=["analysis-audio/1"], environ=ON)


async def test_an_item_with_no_binding_needs_a_source(session):
    item, _ = await _item(session, bound=False)
    with pytest.raises(mp.NoSource):
        await _request(session, item)


async def test_a_previously_bound_source_may_be_named(session):
    item, old = await _item(session)
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    new = InfoSource(url="https://youtube.com/watch?v=x", source_specs=[])
    session.add(new)
    await session.flush()
    session.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=new.info_source_id))
    await session.flush()

    preservation, _ = await _request(session, item, info_source_id=old.info_source_id)
    assert preservation.info_source_id == old.info_source_id
    default, _ = await _request(session, item, refresh=True)
    assert default.info_source_id == new.info_source_id


async def test_a_source_the_item_never_bound_is_refused(session):
    item, _ = await _item(session)
    _, stranger = await _item(session)
    with pytest.raises(mp.SourceNotBound):
        await _request(session, item, info_source_id=stranger.info_source_id)


@pytest.mark.parametrize(
    "fields", [{"watch_active": False}, {"archived_at": datetime(2026, 12, 1, tzinfo=UTC)}]
)
async def test_a_paused_or_archived_item_still_preserves(session, fields):
    """watch_active=false stops Watcher's scheduling, not preservation (#662)."""
    item, _ = await _item(session, **fields)
    preservation, _ = await _request(session, item)
    assert preservation.state == "requested"


# --- the existing preservation ---


async def test_an_open_preservation_covering_the_request_is_returned(session):
    item, _ = await _item(session)
    first, _ = await _request(session, item, outputs=["analysis-audio/1"], environ=OFF)
    again, created = await _request(session, item, outputs=["analysis-audio/1"], environ=OFF)
    assert (again.preservation_id, created) == (first.preservation_id, False)
    refreshed, created = await _request(session, item, refresh=True, environ=OFF)
    assert (refreshed.preservation_id, created) == (first.preservation_id, False)


async def test_a_stored_preservation_covers_until_refresh(session):
    item, _ = await _item(session)
    first, _ = await _request(session, item)
    [command] = await _commands(session, first)
    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    again, created = await _request(session, item)
    assert (again.preservation_id, created) == (first.preservation_id, False)
    fresh, created = await _request(session, item, refresh=True)
    assert created and fresh.preservation_id != first.preservation_id


async def test_a_failed_output_does_not_cover(session):
    item, _ = await _item(session)
    first, _ = await _request(session, item)
    [command] = await _commands(session, first)
    await mp.apply_media_failed(session, _failed(command.command_id, terminal=True), environ=ON)

    again, created = await _request(session, item)
    assert created and again.preservation_id != first.preservation_id


async def test_full_is_covered_only_for_the_same_kind(session):
    item, _ = await _item(session)
    await _assign(session, item)
    first, _ = await _request(session, item, outputs=["full"], kind="video", environ=OFF)
    other, created = await _request(session, item, outputs=["full"], kind="audio", environ=OFF)
    assert created and other.preservation_id != first.preservation_id


# --- domain suspension (archiver#697) ---


async def _on_host(session, source: InfoSource, **domain_fields) -> Domain:
    """Put ``source`` on its own host, with that host's Domain row as given."""
    host = f"h{ULID()}.example".lower()
    domain = Domain(name=host, **domain_fields)
    session.add(domain)
    source.domain_name = host
    await session.flush()
    return domain


@pytest.mark.parametrize(
    "domain_fields",
    [{"is_active": False}, {"archived_at": datetime(2026, 12, 1, tzinfo=UTC)}],
    ids=["paused", "archived"],
)
async def test_a_suspended_host_refuses_the_request_and_writes_nothing(session, domain_fields):
    """Replicator has no notion of suspension (#693 R2): Archiver decides at issue."""
    item, source = await _item(session)
    await _on_host(session, source, **domain_fields)

    with pytest.raises(mp.DomainSuspended) as e:
        await _request(session, item)

    assert e.value.code == "domain_suspended"
    assert source.domain_name in str(e.value)
    count = await session.scalar(
        select(func.count())
        .select_from(MediaPreservation)
        .where(MediaPreservation.info_item_id == item.info_item_id)
    )
    assert count == 0
    assert await _media_outbox(session) == []


async def test_an_active_host_preserves(session):
    item, source = await _item(session)
    await _on_host(session, source)
    preservation, created = await _request(session, item)
    assert (created, preservation.state) == (True, "requested")


async def test_a_stored_preservation_still_answers_on_a_suspended_host(session):
    """Answering from what is stored fetches nothing, so suspension does not refuse it."""
    item, source = await _item(session)
    domain = await _on_host(session, source)
    stored, _ = await _request(session, item)
    [command] = await _commands(session, stored)
    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)
    domain.is_active = False
    await session.flush()

    again, created = await _request(session, item)

    assert (created, again.preservation_id) == (False, stored.preservation_id)


async def test_dispatch_holds_a_suspended_hosts_queued_row_without_blocking_the_queue(session):
    held_item, held_source = await _item(session)
    domain = await _on_host(session, held_source)
    held, _ = await _request(session, held_item, environ=OFF)
    domain.is_active = False
    other_item, _ = await _item(session)
    other, _ = await _request(session, other_item, environ=OFF)

    issued = await mp.dispatch(session, environ={**ON, mp.MAX_IN_FLIGHT_ENV: "1"})

    assert [c.preservation_id for c in issued] == [other.preservation_id]
    assert (held.state, other.state) == ("queued", "requested")

    domain.is_active = True
    await session.flush()
    issued = await mp.dispatch(session, environ=ON)

    assert [c.preservation_id for c in issued] == [held.preservation_id]
    assert held.state == "requested"


async def test_the_reaper_returns_a_suspended_hosts_preservation_to_the_queue(session):
    """A re-issue is a send too: on a suspended host the row waits for the host instead."""
    item, source = await _item(session)
    domain = await _on_host(session, source)
    preservation, _ = await _request(session, item)
    [first] = await _commands(session, preservation)
    await _age(session, first, 25)
    domain.is_active = False
    await session.flush()

    result = await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON)

    assert result == mp.ReapResult(abandoned=1, reissued=0)
    assert [c.command_id for c in await _commands(session, preservation)] == [first.command_id]
    assert preservation.state == "queued"
    assert len(await _media_outbox(session)) == 1


async def test_item_views_name_the_suspended_host_holding_a_queued_row(session):
    item, source = await _item(session)
    domain = await _on_host(session, source)
    await _request(session, item, environ=OFF)
    domain.is_active = False
    await session.flush()

    [view], _ = await mp.item_views(session, item.info_item_id, limit=10)

    assert view.held_by == domain.name


# --- the throttle ---


async def test_at_most_n_commands_are_in_flight(session):
    preservations = []
    for _ in range(3):
        item, _ = await _item(session)
        preservations.append((await _request(session, item))[0])
    assert [p.state for p in preservations] == ["requested", "requested", "queued"]

    [command] = await _commands(session, preservations[0])
    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    assert preservations[2].state == "requested"
    assert len(await _media_outbox(session)) == 3


async def test_dispatch_issues_the_oldest_queued_once_switched_on(session):
    first_item, _ = await _item(session)
    second_item, _ = await _item(session)
    first, _ = await _request(session, first_item, environ=OFF)
    second, _ = await _request(session, second_item, environ=OFF)

    issued = await mp.dispatch(session, environ={**ON, mp.MAX_IN_FLIGHT_ENV: "1"})

    assert [c.preservation_id for c in issued] == [first.preservation_id]
    assert (first.state, second.state) == ("requested", "queued")


async def test_dispatch_with_issuance_off_sends_nothing(session):
    item, _ = await _item(session)
    await _request(session, item, environ=OFF)
    assert await mp.dispatch(session, environ=OFF) == []


async def _poisoned(session, *, created_at: datetime) -> MediaPreservation:
    """A queued row whose stored destination co-core's Emit now refuses (an alias off the rule)."""
    item, source = await _item(session)
    preservation = MediaPreservation(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=["audio_track"],
        destination={
            "provider": "gcs",
            "credentials_alias": "primary",
            "stems": {"audio_track": "media/x/video-tvw/x-audio-tvw"},
        },
        created_at=created_at,
        state="queued",
    )
    session.add(preservation)
    await session.flush()
    return preservation


async def test_a_queued_row_the_emit_refuses_fails_alone_and_the_queue_moves_on(session):
    poisoned = await _poisoned(session, created_at=datetime(2026, 1, 1, tzinfo=UTC))
    item, _ = await _item(session)
    good, _ = await _request(session, item, environ=OFF)

    issued = await mp.dispatch(session, environ=ON)

    assert [c.preservation_id for c in issued] == [good.preservation_id]
    assert (poisoned.state, poisoned.reason) == ("failed", "invalid_destination")
    assert poisoned.closed_at is not None
    assert await _commands(session, poisoned) == []
    assert len(await _media_outbox(session)) == 1


async def test_a_fact_still_applies_with_a_refused_row_queued(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    poisoned = await _poisoned(session, created_at=datetime(2026, 1, 1, tzinfo=UTC))

    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    assert preservation.state == "stored"
    assert poisoned.state == "failed"


# --- the facts ---


async def test_media_stored_records_each_output_and_closes(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)

    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    assert (preservation.state, command.state) == ("stored", "stored")
    assert preservation.closed_at is not None
    assert preservation.stored_command_id == command.command_id
    assert preservation.tools == {"ffmpeg": "7.1"}
    assert preservation.fetched[0]["duration_us"] == 3_600_000_000
    [output] = (await session.execute(select(MediaOutput))).scalars().all()
    assert (output.output, output.status, output.content_fingerprint) == (
        "analysis-audio/1",
        "stored",
        "b" * 64,
    )
    assert output.command_id == command.command_id


async def test_a_redelivered_success_keeps_the_first(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    later = OCCURRED + timedelta(minutes=5)
    await mp.apply_media_stored(session, _stored(command.command_id, occurred_at=later), environ=ON)
    assert preservation.fetched[0]["fetched_at"].startswith("2026-12-19T12:00")


async def test_partial_success_keeps_each_outputs_status(session):
    item, _ = await _item(session)
    await _assign(session, item)
    preservation, _ = await _request(
        session, item, outputs=["full", "analysis-audio/1"], kind="video"
    )
    [command] = await _commands(session, preservation)
    outputs = [
        {"output": "full", "status": "failed", "reason": "media_too_large"},
        _stored(command.command_id).outputs[0].model_dump(),
    ]
    await mp.apply_media_stored(session, _stored(command.command_id, outputs=outputs), environ=ON)

    statuses = {
        o.output: (o.status, o.reason)
        for o in (await session.execute(select(MediaOutput))).scalars()
    }
    assert statuses == {
        "full": ("failed", "media_too_large"),
        "analysis-audio/1": ("stored", None),
    }
    assert preservation.state == "stored"


# --- kept originals: option D (#700) ---

KEPT_URI = "gs://co-gcs-replicator/blobs/" + SHA + ".bin"


def _kept_full(**overrides) -> dict:
    full = {
        "output": "full",
        "status": "stored",
        "content_fingerprint": SHA,
        "uri": "gs://co-gcs-publication/media/x-" + SHA + ".mp4",
        "media_type": "video/mp4",
        "size_bytes": 4096,
        "source_sha256": SHA,
        "method": "fetched",
        "kept_uri": KEPT_URI,
    }
    full.update(overrides)
    return full


async def test_a_kept_output_asks_replicator_to_keep_its_original(session):
    """Retention is the issuer's policy (#693 R1): every command filing a kept output
    opts in, at the bucket's default class (STANDARD, the operator's choice)."""
    item, _ = await _item(session)
    await _assign(session, item)

    await _request(session, item, outputs=["full", "analysis-audio/1"], kind="video")

    [payload] = await _media_outbox(session)
    assert payload["keep_originals"] is True
    assert payload["kept_storage_class"] is None


async def test_analysis_audio_alone_asks_to_keep_nothing_more(session):
    """``analysis-audio/1`` is in the permanent store already."""
    item, _ = await _item(session)

    await _request(session, item)

    [payload] = await _media_outbox(session)
    assert payload["keep_originals"] is False


async def test_a_reissued_command_still_asks_to_keep_the_originals(session):
    item, _ = await _item(session)
    await _assign(session, item)
    preservation, _ = await _request(session, item, outputs=["full"], kind="video")
    [first] = await _commands(session, preservation)
    await _age(session, first, 25)

    await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON)

    _, second = await _commands(session, preservation)
    by_command = {p["command_id"]: p for p in await _media_outbox(session)}
    assert by_command[second.command_id]["keep_originals"] is True


async def test_media_stored_records_each_outputs_kept_copy(session):
    """Read, never derived (#698's rule): the URI is the one the fact reported."""
    item, _ = await _item(session)
    await _assign(session, item)
    preservation, _ = await _request(session, item, outputs=["full"], kind="video")
    [command] = await _commands(session, preservation)

    await mp.apply_media_stored(
        session, _stored(command.command_id, outputs=[_kept_full()]), environ=ON
    )

    [output] = (await session.execute(select(MediaOutput))).scalars().all()
    assert output.kept_uri == KEPT_URI
    assert (await mp.view(session, preservation)).outputs["full"].kept_uri == KEPT_URI


async def test_a_terminal_failure_still_records_a_kept_copy(session):
    """``kept_uri`` is independent of ``status``: the bytes are kept when the
    destination copy fails, and the issuer must hear so (replicator#388 decision 2)."""
    item, _ = await _item(session)
    await _assign(session, item)
    preservation, _ = await _request(session, item, outputs=["full"], kind="video")
    [command] = await _commands(session, preservation)
    failed = {
        "output": "full",
        "status": "failed",
        "reason": "provider_disabled",
        "kept_uri": KEPT_URI,
    }

    await mp.apply_media_failed(
        session,
        _failed(command.command_id, terminal=True, reason="provider_disabled", outputs=[failed]),
        environ=ON,
    )

    assert preservation.state == "failed"
    [output] = (await session.execute(select(MediaOutput))).scalars().all()
    assert (output.status, output.kept_uri) == ("failed", KEPT_URI)


async def test_a_stored_preservation_without_kept_copies_still_covers(session):
    """Stored before option D, or by a Replicator without it: no ``kept_uri``. It
    still answers a repeat; a server-side backfill fills the copies, never a
    re-download (operator, #700)."""
    item, _ = await _item(session)
    await _assign(session, item)
    first, _ = await _request(session, item, outputs=["full"], kind="video")
    [command] = await _commands(session, first)
    await mp.apply_media_stored(
        session, _stored(command.command_id, outputs=[_kept_full(kept_uri=None)]), environ=ON
    )

    again, created = await _request(session, item, outputs=["full"], kind="video")

    assert (again.preservation_id, created) == (first.preservation_id, False)


# --- the kind the caller asserted, against what came back (#699) ---


def _reported(**by_output: dict) -> dict[str, MediaOutputResult]:
    return {name: MediaOutputResult(output=name, **fields) for name, fields in by_output.items()}


AUDIO_FULL = {"status": "stored", "media_type": "audio/mpeg"}
VIDEO_FULL = {"status": "stored", "media_type": "video/mp4"}
NO_VIDEO = {"status": "not_applicable", "reason": "source_is_audio"}


@pytest.mark.parametrize(
    ("kind", "outputs", "named"),
    [
        ("video", _reported(full=AUDIO_FULL), "audio/mpeg"),
        ("audio", _reported(full=VIDEO_FULL), "video/mp4"),
        ("video", _reported(audio_track=NO_VIDEO), "source_is_audio"),
    ],
)
def test_a_kind_the_reported_bytes_contradict_is_named(kind, outputs, named):
    contradiction = mp.kind_contradiction(kind, outputs)

    assert contradiction is not None
    assert kind in contradiction
    assert named in contradiction


@pytest.mark.parametrize(
    ("kind", "outputs"),
    [
        # Production's own video row: fetched an mp3 and an mp4, filed the mp4.
        (
            "video",
            _reported(full=VIDEO_FULL, audio_track={"status": "stored", "media_type": "audio/mp4"}),
        ),
        ("audio", _reported(full=AUDIO_FULL, audio_track=NO_VIDEO)),
        ("video", _reported(full={"status": "failed", "reason": "media_too_large"})),
        ("video", _reported(full={"status": "stored", "media_type": "application/octet-stream"})),
        ("video", _reported(full={"status": "stored"})),
        (None, _reported(**{"analysis-audio/1": {"status": "stored", "media_type": "audio/ogg"}})),
        ("video", {}),
    ],
)
def test_no_contradiction_without_evidence_against_the_kind(kind, outputs):
    assert mp.kind_contradiction(kind, outputs) is None


async def test_a_contradicted_kind_still_stores_and_is_flagged(session, caplog):
    """The file is already written under the kind's stem: flag it, never refuse."""
    item, _ = await _item(session)
    await _assign(session, item)
    preservation, _ = await _request(session, item, outputs=["full"], kind="video")
    [command] = await _commands(session, preservation)
    full = {
        "output": "full",
        "status": "stored",
        "content_fingerprint": SHA,
        "uri": "gs://co-gcs-publication/media/x.mp3",
        "media_type": "audio/mpeg",
        "size_bytes": 4096,
        "source_sha256": SHA,
        "method": "fetched",
    }

    with caplog.at_level(logging.WARNING, logger=mp.__name__):
        await mp.apply_media_stored(
            session, _stored(command.command_id, outputs=[full]), environ=ON
        )

    assert preservation.state == "stored"
    [warned] = [r for r in caplog.records if "kind" in r.getMessage()]
    assert warned.levelno == logging.WARNING
    assert (warned.kind, warned.preservation_id) == ("video", str(preservation.preservation_id))
    assert "audio/mpeg" in warned.kind_mismatch
    assert (await mp.view(session, preservation)).kind_mismatch == warned.kind_mismatch


async def test_an_agreeing_kind_stores_without_a_warning(session, caplog):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)

    with caplog.at_level(logging.WARNING, logger=mp.__name__):
        await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]
    assert (await mp.view(session, preservation)).kind_mismatch is None


async def test_a_non_terminal_failure_leaves_the_command_open(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)

    await mp.apply_media_failed(
        session, _failed(command.command_id, terminal=False, attempts=1), environ=ON
    )

    assert (command.state, command.reason, command.attempts) == ("requested", "origin_refused", 1)
    assert preservation.state == "requested"


async def test_a_terminal_failure_fails_the_preservation(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)

    await mp.apply_media_failed(
        session,
        _failed(
            command.command_id,
            terminal=True,
            outputs=[{"output": "analysis-audio/1", "status": "failed", "reason": "no_audio"}],
        ),
        environ=ON,
    )

    assert (command.state, preservation.state, preservation.reason) == (
        "failed",
        "failed",
        "origin_refused",
    )
    [output] = (await session.execute(select(MediaOutput))).scalars().all()
    assert (output.status, output.reason) == ("failed", "no_audio")


async def test_a_success_outranks_an_earlier_failure(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    await mp.apply_media_failed(session, _failed(command.command_id, terminal=True), environ=ON)

    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    assert (command.state, preservation.state, preservation.reason) == ("stored", "stored", None)


async def test_a_success_after_a_failure_restamps_closed_at(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    await mp.apply_media_failed(session, _failed(command.command_id, terminal=True), environ=ON)
    failed_at = datetime(2026, 1, 1, tzinfo=UTC)
    preservation.closed_at = failed_at

    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    assert preservation.closed_at > failed_at


async def test_a_failure_never_overrides_a_success(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    await mp.apply_media_stored(session, _stored(command.command_id), environ=ON)

    await mp.apply_media_failed(session, _failed(command.command_id, terminal=True), environ=ON)

    assert (command.state, preservation.state) == ("stored", "stored")


async def test_a_fact_about_an_unknown_command_raises(session):
    with pytest.raises(UnknownCommandError):
        await mp.apply_media_stored(session, _stored(str(ULID())), environ=ON)
    with pytest.raises(UnknownCommandError):
        await mp.apply_media_failed(session, _failed(str(ULID()), terminal=True), environ=ON)


# --- the reaper ---


async def _age(session, command: MediaCommand, hours: float) -> None:
    command.issued_at = datetime.now(UTC) - timedelta(hours=hours)
    await session.flush()


async def test_a_silent_command_is_abandoned_and_re_issued_once(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [first] = await _commands(session, preservation)
    await _age(session, first, 25)

    result = await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON)

    assert result == mp.ReapResult(abandoned=1, reissued=1)
    first_, second = await _commands(session, preservation)
    assert (first_.state, first_.reason) == ("abandoned", mp.REASON_NO_FACT)
    assert (second.attempt, second.reissue_of, second.state) == (2, first.command_id, "requested")
    assert preservation.state == "requested"
    by_command = {p["command_id"]: p for p in await _media_outbox(session)}
    assert by_command[second.command_id]["outputs"] == by_command[first.command_id]["outputs"]

    await _age(session, second, 25)
    result = await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON)

    assert result == mp.ReapResult(abandoned=1, reissued=0)
    assert (preservation.state, preservation.reason) == ("abandoned", mp.REASON_NO_FACT)


async def test_a_command_inside_the_horizon_is_left_alone(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    await _age(session, command, 23)
    assert await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON) == (
        mp.ReapResult(0, 0)
    )


async def test_with_issuance_off_the_reaper_abandons_without_re_issuing(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [command] = await _commands(session, preservation)
    await _age(session, command, 25)

    result = await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=OFF)

    assert result == mp.ReapResult(abandoned=1, reissued=0)
    assert preservation.state == "abandoned"


async def test_a_late_success_from_an_abandoned_command_still_stores(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [first] = await _commands(session, preservation)
    await _age(session, first, 25)
    await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON)

    await mp.apply_media_stored(session, _stored(first.command_id), environ=ON)

    assert preservation.state == "stored"
    assert preservation.stored_command_id == first.command_id


async def test_a_late_failure_from_a_superseded_command_does_not_fail_the_preservation(session):
    item, _ = await _item(session)
    preservation, _ = await _request(session, item)
    [first] = await _commands(session, preservation)
    await _age(session, first, 25)
    await mp.reap_open_media(session, horizon=timedelta(hours=24), environ=ON)

    await mp.apply_media_failed(session, _failed(first.command_id, terminal=True), environ=ON)

    assert first.state == "failed"
    assert preservation.state == "requested"


def test_the_default_horizon_exceeds_replicators_worst_case():
    """Replicator's worst case before a closing fact is 12 h 10 m (replicator#362)."""
    assert mp.DEFAULT_REAP_HORIZON == timedelta(hours=24)
    assert mp.DEFAULT_REAP_HORIZON > timedelta(hours=12, minutes=30)


# --- the dashboard's reads (archiver#687) ---


def _preservation(item, source, *, created_at: datetime, state: str = "queued", **kw):
    return MediaPreservation(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=["analysis-audio/1"],
        state=state,
        created_at=created_at,
        **kw,
    )


def _command(preservation, *, attempt: int, issued_at: datetime, state="requested", **kw):
    return MediaCommand(
        command_id=str(ULID()),
        preservation_id=preservation.preservation_id,
        attempt=attempt,
        issued_at=issued_at,
        state=state,
        **kw,
    )


@pytest.mark.asyncio
async def test_open_command_count_is_the_count_dispatch_throttles_on(session):
    item, source = await _item(session)
    first = _preservation(item, source, created_at=OCCURRED, state="requested")
    second = _preservation(item, source, created_at=OCCURRED, state="stored")
    session.add_all([first, second])
    await session.flush()
    session.add_all(
        [
            _command(first, attempt=1, issued_at=OCCURRED),
            _command(second, attempt=1, issued_at=OCCURRED, state="stored", closed_at=OCCURRED),
        ]
    )
    await session.flush()

    assert await mp.open_command_count(session) == 1


@pytest.mark.asyncio
async def test_item_views_are_newest_first_with_outputs_latest_command_and_a_total(session):
    item, source = await _item(session)
    other, other_source = await _item(session)
    old = _preservation(item, source, created_at=OCCURRED, state="requested")
    new = _preservation(item, source, created_at=OCCURRED + timedelta(hours=1))
    middle = _preservation(item, source, created_at=OCCURRED + timedelta(minutes=30))
    session.add_all([old, new, middle, _preservation(other, other_source, created_at=OCCURRED)])
    await session.flush()
    first = _command(old, attempt=1, issued_at=OCCURRED, state="abandoned", closed_at=OCCURRED)
    reissue = _command(old, attempt=2, issued_at=OCCURRED + timedelta(hours=24))
    session.add_all([first, reissue])
    session.add(MediaOutput(preservation_id=old.preservation_id, output="full", status="failed"))
    await session.flush()

    views, total = await mp.item_views(session, item.info_item_id, limit=2)
    everything, _ = await mp.item_views(session, item.info_item_id, limit=5)

    assert total == 3
    assert [v.preservation.preservation_id for v in views] == [
        new.preservation_id,
        middle.preservation_id,
    ]
    assert views[0].latest is None and views[0].outputs == {}
    (oldest,) = [v for v in everything if v.preservation.preservation_id == old.preservation_id]
    assert oldest.latest.command_id == reissue.command_id
    assert set(oldest.outputs) == {"full"}
