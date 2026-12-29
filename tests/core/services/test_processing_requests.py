"""Processing requests: request, cache, dispatch under the throttle, facts, re-issue, reaper.

archiver#662 slice C. Archiver issues ``content.process`` for ``audio_features`` (over a
stored analysis copy) and ``align`` (over two stored envelopes), and applies Processor's
``processing_complete`` / ``processing_failed`` facts from ``content.derived``.
"""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from co_core.pure.align.models import (
    ALIGNMENT_MEDIA_TYPE,
    ANALYSIS_AUDIO_MEDIA_TYPE,
    AUDIO_ENVELOPE_MEDIA_TYPE,
)
from co_core.pure.align.spec import ALIGN_ALGORITHM_VERSION, AlignSpec, FeaturesSpec
from co_core.pure.models.changes import (
    ContentProcessCommandEmit,
    ProcessingCompleteEvent,
    ProcessingFailedEvent,
)
from sqlalchemy import select
from ulid import ULID

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoSource,
    MediaOutput,
    MediaPreservation,
    ProcessingCommand,
    ProcessingRequest,
)
from src.core.services import processing_requests as pr
from src.core.services.replication_writeback import UnknownCommandError

ON = {pr.ISSUANCE_ENV: "1"}
OFF: dict[str, str] = {}
OCCURRED = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
ANALYSIS = "a" * 64
FEATURES_FP = FeaturesSpec().fingerprint()
SEGMENTS = {"segments": [{"key": "s1", "start_us": 0, "end_us": 60_000_000}]}


async def _analysis_copy(session, digest: str = ANALYSIS, *, uri: str | None = "") -> InfoSource:
    """A stored ``analysis-audio/1`` output, as slice B records it."""
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    item = InfoItem(name="hearing", rep_fields={})
    session.add_all([source, item])
    await session.flush()
    preservation = MediaPreservation(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=["analysis-audio/1"],
        state="stored",
    )
    session.add(preservation)
    await session.flush()
    session.add(
        MediaOutput(
            preservation_id=preservation.preservation_id,
            output="analysis-audio/1",
            status="stored",
            content_fingerprint=digest,
            uri=f"gs://co-gcs-replicator/blobs/{digest}.bin" if uri == "" else uri,
            media_type=ANALYSIS_AUDIO_MEDIA_TYPE,
            size_bytes=1024,
        )
    )
    await session.flush()
    return source


async def _envelope(
    session, digest: str, *, empty: bool = False, uri: str | None = ""
) -> ProcessingRequest:
    """A stored ``audio_features`` request whose output is the envelope ``digest``."""
    source = await _analysis_copy(session, digest=f"{digest[:-1]}0")
    request = ProcessingRequest(
        processor="audio_features",
        info_source_id=source.info_source_id,
        input_digests=[f"{digest[:-1]}0"],
        inputs=[],
        spec=FeaturesSpec().to_spec(),
        spec_fingerprint=FEATURES_FP,
        media_type=ANALYSIS_AUDIO_MEDIA_TYPE,
        state="stored",
        empty=empty,
        output_digest=None if empty else f"sha256:{digest}",
        output_uri=None
        if empty
        else (f"gs://co-gcs-processor/blobs/{digest}.bin" if uri == "" else uri),
        output_size_bytes=0 if empty else 512,
        output_media_type=AUDIO_ENVELOPE_MEDIA_TYPE,
        fact_spec_fingerprint=FEATURES_FP,
    )
    session.add(request)
    await session.flush()
    return request


async def _features(session, digest: str = ANALYSIS, environ=ON, spec=None):
    return await pr.request_processing(
        session, processor="audio_features", inputs=[digest], spec=spec, environ=environ
    )


async def _outbox(session) -> list[dict]:
    rows = await session.execute(
        select(ChangesOutboxRow).where(ChangesOutboxRow.topic == "content.process")
    )
    return [row.payload for row in rows.scalars()]


async def _commands(session, request: ProcessingRequest) -> list[ProcessingCommand]:
    rows = await session.execute(
        select(ProcessingCommand)
        .where(ProcessingCommand.request_id == request.request_id)
        .order_by(ProcessingCommand.attempt)
    )
    return list(rows.scalars())


def _complete(
    command_id: str,
    *,
    digest: str = "e" * 64,
    media_type: str = AUDIO_ENVELOPE_MEDIA_TYPE,
    empty: bool = False,
    fingerprint: str | None = FEATURES_FP,
    occurred_at=OCCURRED,
) -> ProcessingCompleteEvent:
    return ProcessingCompleteEvent(
        occurred_at=occurred_at,
        command_id=command_id,
        info_source_id=str(ULID()),
        empty=empty,
        output_digest=None if empty else f"sha256:{digest}",
        output_uri=None if empty else f"gs://co-gcs-processor/blobs/{digest}.bin",
        output_size_bytes=0 if empty else 512,
        output_media_type=media_type,
        spec_schema_version=1,
        processor_version="0.54.10+1",
        spec_fingerprint=fingerprint,
    )


def _failed(
    command_id: str,
    *,
    reason: str = "input_unreadable",
    terminal: bool = True,
    occurred_at=OCCURRED,
    processor_version: str | None = None,
) -> ProcessingFailedEvent:
    return ProcessingFailedEvent(
        occurred_at=occurred_at,
        command_id=command_id,
        info_source_id=str(ULID()),
        reason=reason,
        terminal=terminal,
        detail="from the test",
        processor_version=processor_version,
    )


POST_SPLIT = "0.54.13+1"
"""A Processor on co-core 0.54.13 or later names its build on every failure
(processor#225), and tells a give-up (``attempts_exhausted``) from a verdict."""


# --- settings ---


@pytest.mark.parametrize(
    ("raw", "expected"),
    [(None, 2), ("", 2), ("2", 2), ("1", 1), ("0", 2), ("-1", 2), ("x", 2), ("3", 2), ("50", 2)],
)
def test_max_in_flight_defaults_to_two_and_never_exceeds_the_ceiling(raw, expected):
    environ = {} if raw is None else {pr.MAX_IN_FLIGHT_ENV: raw}
    assert pr.max_in_flight(environ) == expected


# Processor's half of the fairness bound, from CannObserv/processor
# docs/specs/2026-09-29-processor-service-design.md, Section 4 ("Why the bound is
# N x max_attempts x T_max"). Its tests/test_settings.py holds these defaults.
_PROCESSOR_MAX_ATTEMPTS = 3
_PROCESSOR_T_MAX_S = 240  # align's child timeout, the longest transform's
_WATCHER_OWN_EXTRACTION_S = 120  # extract's child timeout
_WATCHER_SILENCE_LINE_S = 1800  # WATCHER_PROCESS_COMMAND_TIMEOUT_SECONDS, watcher#504


def _watchers_worst_wait(n: int) -> int:
    return n * _PROCESSOR_MAX_ATTEMPTS * _PROCESSOR_T_MAX_S + _WATCHER_OWN_EXTRACTION_S


def test_the_ceiling_keeps_watchers_worst_wait_under_its_line():
    """archiver#695. Processor's consumer is serial, so a Watcher ``extract`` can
    wait behind every outstanding Archiver command: N x 3 x 240 + 120 s. At the
    ceiling (2) that is 1,560 s, under Watcher's 1,800 s line; one more (2,280 s)
    breaks it. Raising the ceiling is a Processor spec Section 4 amendment first:
    this test fails before production would."""
    assert _watchers_worst_wait(pr.MAX_IN_FLIGHT_CEILING) == 1560
    assert _watchers_worst_wait(pr.MAX_IN_FLIGHT_CEILING) < _WATCHER_SILENCE_LINE_S
    assert _watchers_worst_wait(pr.MAX_IN_FLIGHT_CEILING + 1) >= _WATCHER_SILENCE_LINE_S
    assert pr.DEFAULT_MAX_IN_FLIGHT <= pr.MAX_IN_FLIGHT_CEILING


def test_a_limit_over_the_ceiling_is_clamped_and_warned_once(caplog, monkeypatch):
    monkeypatch.setattr(pr, "_REPORTED_LIMITS", set(), raising=False)
    with caplog.at_level(logging.WARNING, logger=pr.__name__):
        for _ in range(3):
            assert pr.max_in_flight({pr.MAX_IN_FLIGHT_ENV: "3"}) == pr.MAX_IN_FLIGHT_CEILING
    [warned] = [r for r in caplog.records if "ceiling" in r.getMessage()]
    assert (warned.value, warned.ceiling) == ("3", pr.MAX_IN_FLIGHT_CEILING)


def test_an_unusable_limit_is_warned_once_per_value(caplog, monkeypatch):
    """Read on every dispatch: a typo must not flood the journal."""
    monkeypatch.setattr(pr, "_REPORTED_LIMITS", set(), raising=False)
    with caplog.at_level(logging.WARNING, logger=pr.__name__):
        for _ in range(3):
            pr.max_in_flight({pr.MAX_IN_FLIGHT_ENV: "x"})
        pr.max_in_flight({pr.MAX_IN_FLIGHT_ENV: "0"})
    warned = [r for r in caplog.records if "in-flight limit" in r.getMessage()]
    assert [r.value for r in warned] == ["x", "0"]


@pytest.mark.parametrize(("raw", "on"), [(None, False), ("0", False), ("1", True), ("on", True)])
def test_issuance_is_off_unless_switched_on(raw, on):
    environ = {} if raw is None else {pr.ISSUANCE_ENV: raw}
    assert pr.issuance_enabled(environ) is on


# --- the request ---


async def test_with_issuance_off_an_audio_features_request_queues_and_sends_nothing(session):
    source = await _analysis_copy(session)
    request, created = await _features(session, environ=OFF)

    assert created
    assert request.state == "queued"
    assert request.processor == "audio_features"
    assert request.info_source_id == source.info_source_id
    assert request.input_digests == [ANALYSIS]
    assert request.inputs == [
        {"uri": f"gs://co-gcs-replicator/blobs/{ANALYSIS}.bin", "digest": ANALYSIS}
    ]
    assert request.spec == FeaturesSpec().to_spec()
    assert request.spec_fingerprint == FEATURES_FP
    assert request.media_type == ANALYSIS_AUDIO_MEDIA_TYPE
    assert await _outbox(session) == []


async def test_with_issuance_on_an_audio_features_request_is_sent(session):
    source = await _analysis_copy(session)
    request, _ = await _features(session)

    assert request.state == "requested"
    assert request.issued_at is not None
    [command] = await _commands(session, request)
    [payload] = await _outbox(session)
    ContentProcessCommandEmit.model_validate(payload)
    assert payload["event_type"] == "content_process"
    assert payload["command_id"] == command.command_id
    assert payload["processor"] == "audio_features"
    assert payload["input_uri"] == f"gs://co-gcs-replicator/blobs/{ANALYSIS}.bin"
    assert payload["input_digest"] == ANALYSIS
    assert payload["extra_inputs"] == []
    assert payload["media_type"] == ANALYSIS_AUDIO_MEDIA_TYPE
    assert payload["source_spec"] == {"algorithm_version": 1}
    assert payload["info_source_id"] == str(source.info_source_id)


# Where a producer filed it is its fact's word (archiver#698): Replicator and
# Processor each report the URI co-core's ``BlobStore.uri_for`` built in their
# configured bucket. A rebuilt one would diverge silently the day a bucket moves.
MOVED_ANALYSIS = f"gs://co-gcs-replicator-2/kept/blobs/{ANALYSIS}.bin"


async def test_an_audio_features_input_is_the_uri_its_media_fact_reported(session):
    await _analysis_copy(session, uri=MOVED_ANALYSIS)
    request, _ = await _features(session)

    assert request.inputs == [{"uri": MOVED_ANALYSIS, "digest": ANALYSIS}]
    [payload] = await _outbox(session)
    assert payload["input_uri"] == MOVED_ANALYSIS


async def test_align_inputs_are_the_uris_their_processing_facts_reported(session):
    reference_uri = f"gs://co-processor-out/derived/{'c' * 64}.bin"
    target_uri = f"gs://co-processor-out/derived/{'d' * 64}.bin"
    await _envelope(session, "c" * 64, uri=reference_uri)
    await _envelope(session, "d" * 64, uri=target_uri)

    await pr.request_processing(
        session, processor="align", inputs=["c" * 64, "d" * 64], spec=SEGMENTS, environ=ON
    )

    [payload] = await _outbox(session)
    assert payload["input_uri"] == reference_uri
    assert payload["extra_inputs"] == [{"uri": target_uri, "digest": "d" * 64}]


async def test_a_default_align_request_is_sent_at_algorithm_version_4(session):
    """co-core 0.61.0 sets ``ALIGN_ALGORITHM_VERSION`` to 4 (archiver#741).

    A spec that names no version is stored and sent at 4, and its fingerprint is no
    earlier version's: an earlier result never answers it. The next bump changes this test.
    """
    await _envelope(session, "c" * 64)
    await _envelope(session, "d" * 64)

    request, created = await pr.request_processing(
        session, processor="align", inputs=["c" * 64, "d" * 64], spec=SEGMENTS, environ=ON
    )

    assert created
    assert request.spec["algorithm_version"] == 4
    [payload] = await _outbox(session)
    assert payload["source_spec"]["algorithm_version"] == 4
    earlier = {
        AlignSpec.model_validate({**SEGMENTS, "algorithm_version": version}).fingerprint()
        for version in (1, 2, 3)
    }
    assert len(earlier) == 3
    assert request.spec_fingerprint not in earlier


async def test_an_earlier_versions_alignment_answers_only_a_spec_that_names_it(session):
    """After a bump, stored alignments still answer their own version and no default request."""
    await _envelope(session, "c" * 64)
    await _envelope(session, "d" * 64)
    inputs = ["c" * 64, "d" * 64]
    named = {**SEGMENTS, "algorithm_version": ALIGN_ALGORITHM_VERSION - 1}
    earlier, _ = await pr.request_processing(
        session, processor="align", inputs=inputs, spec=named, environ=ON
    )
    [command] = await _commands(session, earlier)
    fact = _complete(
        command.command_id,
        media_type=ALIGNMENT_MEDIA_TYPE,
        fingerprint=AlignSpec.model_validate(named).fingerprint(),
    )
    await pr.apply_processing_complete(session, fact, environ=ON)
    assert earlier.state == "stored"

    default, created = await pr.request_processing(
        session, processor="align", inputs=inputs, spec=SEGMENTS, environ=ON
    )
    assert created
    assert default.spec["algorithm_version"] == ALIGN_ALGORITHM_VERSION

    again, created = await pr.request_processing(
        session, processor="align", inputs=inputs, spec=named, environ=ON
    )
    assert (again.request_id, created) == (earlier.request_id, False)


async def test_a_stored_copy_with_no_reported_uri_is_not_an_input(session):
    """Nothing to send it as: Archiver never invents where a producer filed it."""
    await _analysis_copy(session, uri=None)
    with pytest.raises(pr.UnknownInput):
        await _features(session)


async def test_a_prefixed_input_digest_is_stored_bare(session):
    await _analysis_copy(session)
    request, _ = await _features(session, digest=f"sha256:{ANALYSIS}", environ=OFF)
    assert request.input_digests == [ANALYSIS]


async def test_an_align_request_names_the_reference_then_the_target(session):
    reference = await _envelope(session, "c" * 64)
    target = await _envelope(session, "d" * 64)

    request, created = await pr.request_processing(
        session,
        processor="align",
        inputs=[reference.output_digest, "d" * 64],
        spec=SEGMENTS,
        environ=ON,
    )

    assert created
    assert request.info_source_id == target.info_source_id
    assert request.input_digests == ["c" * 64, "d" * 64]
    assert request.spec == AlignSpec.model_validate(SEGMENTS).to_spec()
    assert request.spec_fingerprint == AlignSpec.model_validate(SEGMENTS).fingerprint()
    assert request.media_type is None
    [payload] = await _outbox(session)
    ContentProcessCommandEmit.model_validate(payload)
    assert payload["input_uri"] == f"gs://co-gcs-processor/blobs/{'c' * 64}.bin"
    assert payload["input_digest"] == "c" * 64
    assert payload["extra_inputs"] == [
        {"uri": f"gs://co-gcs-processor/blobs/{'d' * 64}.bin", "digest": "d" * 64}
    ]
    assert payload["media_type"] is None
    assert payload["source_spec"]["window_ms"] == 10_000  # sent whole, defaults filled


@pytest.mark.parametrize("processor", ["extract", "transcribe", ""])
async def test_only_the_media_processors_are_accepted(session, processor):
    await _analysis_copy(session)
    with pytest.raises(pr.UnsupportedProcessor):
        await pr.request_processing(
            session, processor=processor, inputs=[ANALYSIS], spec=None, environ=OFF
        )


@pytest.mark.parametrize(
    ("processor", "inputs"),
    [
        ("audio_features", []),
        ("audio_features", [ANALYSIS, ANALYSIS]),
        ("audio_features", ["not-a-digest"]),
        ("audio_features", ["A" * 64]),
        ("align", ["c" * 64]),
        ("align", ["c" * 64, "d" * 64, "e" * 64]),
    ],
)
async def test_inputs_must_be_the_processors_count_of_digests(session, processor, inputs):
    with pytest.raises(pr.InvalidInputs):
        await pr.request_processing(
            session, processor=processor, inputs=inputs, spec=None, environ=OFF
        )


async def test_an_unrecorded_analysis_copy_is_refused(session):
    with pytest.raises(pr.UnknownInput):
        await _features(session, digest="f" * 64)


async def test_a_failed_analysis_output_is_not_an_input(session):
    await _analysis_copy(session)
    output = (await session.execute(select(MediaOutput))).scalar_one()
    output.status = "failed"
    await session.flush()
    with pytest.raises(pr.UnknownInput):
        await _features(session)


async def test_an_align_input_must_be_a_stored_non_empty_envelope(session):
    await _envelope(session, "c" * 64)
    await _envelope(session, "d" * 64, empty=True)
    with pytest.raises(pr.UnknownInput):
        await pr.request_processing(
            session, processor="align", inputs=["c" * 64, "d" * 64], spec=SEGMENTS, environ=OFF
        )


@pytest.mark.parametrize(
    "spec",
    [
        {"algorithm_version": 1.0},
        {"knob": 1},
        {"algorithm_version": "1"},
    ],
)
async def test_a_spec_its_model_refuses_is_refused(session, spec):
    await _analysis_copy(session)
    with pytest.raises(pr.InvalidSpec):
        await _features(session, spec=spec, environ=OFF)


async def test_an_align_spec_its_model_refuses_is_refused(session):
    await _envelope(session, "c" * 64)
    await _envelope(session, "d" * 64)
    with pytest.raises(pr.InvalidSpec):
        await pr.request_processing(
            session,
            processor="align",
            inputs=["c" * 64, "d" * 64],
            spec={"hop_ms": 20_000},  # a hop past its window
            environ=OFF,
        )


# --- the cache ---


async def test_an_open_request_answers_a_repeat(session):
    await _analysis_copy(session)
    first, _ = await _features(session)
    again, created = await _features(session)
    assert not created
    assert again.request_id == first.request_id
    assert len(await _outbox(session)) == 1


async def test_a_stored_request_answers_a_repeat_on_the_facts_fingerprint(session):
    await _analysis_copy(session)
    first, _ = await _features(session)
    [command] = await _commands(session, first)
    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)

    again, created = await _features(session)
    assert not created
    assert again.request_id == first.request_id


async def test_a_stored_request_under_another_fingerprint_is_not_a_hit(session):
    await _analysis_copy(session)
    first, _ = await _features(session)
    [command] = await _commands(session, first)
    await pr.apply_processing_complete(
        session, _complete(command.command_id, fingerprint="spec1:sha256:" + "0" * 64), environ=ON
    )

    again, created = await _features(session)
    assert created
    assert again.request_id != first.request_id


async def test_an_empty_outcome_is_a_cached_result(session):
    await _analysis_copy(session)
    first, _ = await _features(session)
    [command] = await _commands(session, first)
    await pr.apply_processing_complete(
        session, _complete(command.command_id, empty=True), environ=ON
    )
    assert first.state == "stored"
    assert first.empty is True

    again, created = await _features(session)
    assert not created
    assert again.request_id == first.request_id


@pytest.mark.parametrize(
    ("reason", "processor_version"),
    [
        # A pre-split extraction_error (no processor_version) may be a give-up
        # after strikes (archiver#694), which a repeat may not meet again.
        ("extraction_error", None),
        # A give-up, split out in co-core 0.54.13 (archiver#704).
        ("attempts_exhausted", POST_SPLIT),
        ("input_unreadable", POST_SPLIT),
        ("dead_lettered", POST_SPLIT),
        ("invalid_input", POST_SPLIT),
    ],
)
async def test_a_failure_that_is_no_verdict_is_not_a_cached_result(
    session, reason, processor_version
):
    await _analysis_copy(session)
    first, _ = await _features(session)
    [command] = await _commands(session, first)
    await pr.apply_processing_failed(
        session,
        _failed(command.command_id, reason=reason, processor_version=processor_version),
        environ=ON,
    )

    again, created = await _features(session)
    assert created
    assert again.request_id != first.request_id
    assert again.state == "requested"


async def test_a_post_split_extraction_error_is_a_cached_verdict(session):
    """archiver#704: from a Processor that names its build, ``extraction_error`` is a
    verdict only, so the same inputs and spec fail the same way again."""
    await _analysis_copy(session)
    first, _ = await _features(session)
    [command] = await _commands(session, first)
    await pr.apply_processing_failed(
        session,
        _failed(command.command_id, reason="extraction_error", processor_version=POST_SPLIT),
        environ=ON,
    )

    again, created = await _features(session)

    assert not created
    assert again.request_id == first.request_id
    assert again.state == "failed"
    assert len(await _commands(session, first)) == 1


async def test_a_terminal_failure_records_the_processor_version(session):
    await _analysis_copy(session)
    first, _ = await _features(session)
    [command] = await _commands(session, first)

    await pr.apply_processing_failed(
        session,
        _failed(command.command_id, reason="extraction_error", processor_version=POST_SPLIT),
        environ=ON,
    )

    assert first.processor_version == POST_SPLIT


async def test_a_stored_result_outranks_a_cached_verdict(session):
    """Both answer; the stored output is the better answer."""
    await _analysis_copy(session)
    failed, _ = await _features(session)
    [command] = await _commands(session, failed)
    await pr.apply_processing_failed(
        session,
        _failed(command.command_id, reason="extraction_error", processor_version=POST_SPLIT),
        environ=ON,
    )
    # Hide the verdict while a second request issues, then restore it: two rows
    # that both answer, as a verdict and a later success on another build would.
    failed.processor_version = None
    stored, created = await _features(session)
    assert created
    failed.processor_version = POST_SPLIT
    [command] = await _commands(session, stored)
    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)

    again, created = await _features(session)

    assert (again.request_id, created) == (stored.request_id, False)


async def test_another_spec_is_another_result(session):
    reference = await _envelope(session, "c" * 64)
    await _envelope(session, "d" * 64)
    inputs = [reference.output_digest, "d" * 64]
    first, _ = await pr.request_processing(
        session, processor="align", inputs=inputs, spec=SEGMENTS, environ=OFF
    )
    other, created = await pr.request_processing(
        session,
        processor="align",
        inputs=inputs,
        spec={**SEGMENTS, "tolerance_ms": 80},
        environ=OFF,
    )
    assert created
    assert other.request_id != first.request_id


async def test_the_input_order_is_part_of_the_key(session):
    await _envelope(session, "c" * 64)
    await _envelope(session, "d" * 64)
    first, _ = await pr.request_processing(
        session, processor="align", inputs=["c" * 64, "d" * 64], spec=SEGMENTS, environ=OFF
    )
    swapped, created = await pr.request_processing(
        session, processor="align", inputs=["d" * 64, "c" * 64], spec=SEGMENTS, environ=OFF
    )
    assert created
    assert swapped.request_id != first.request_id


# --- dispatch ---


async def test_at_most_n_commands_are_in_flight(session):
    for digest in ("1" * 64, "2" * 64, "3" * 64):
        await _analysis_copy(session, digest=digest)
    one, _ = await _features(session, digest="1" * 64)
    two, _ = await _features(session, digest="2" * 64)
    three, _ = await _features(session, digest="3" * 64)

    assert [one.state, two.state, three.state] == ["requested", "requested", "queued"]
    [command] = await _commands(session, one)
    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)
    assert three.state == "requested"


async def test_dispatch_sends_nothing_while_the_switch_is_off(session):
    await _analysis_copy(session)
    request, _ = await _features(session, environ=OFF)
    assert await pr.dispatch(session, environ=OFF) == []
    sent = await pr.dispatch(session, environ=ON)
    assert [c.request_id for c in sent] == [request.request_id]
    assert request.state == "requested"


async def test_a_queued_request_the_emit_now_refuses_fails_alone(session):
    await _analysis_copy(session, digest="1" * 64)
    await _analysis_copy(session, digest="2" * 64)
    bad, _ = await _features(session, digest="1" * 64, environ=OFF)
    good, _ = await _features(session, digest="2" * 64, environ=OFF)
    bad.spec = {"knob": 1}
    await session.flush()

    sent = await pr.dispatch(session, environ=ON)

    assert [c.request_id for c in sent] == [good.request_id]
    assert bad.state == "failed"
    assert bad.reason == pr.InvalidCommand.code
    assert bad.closed_at is not None


# --- the facts ---


async def test_a_success_stores_the_output(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)

    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)

    assert request.state == "stored"
    assert request.closed_at is not None
    assert request.empty is False
    assert request.output_digest == f"sha256:{'e' * 64}"
    assert request.output_uri == f"gs://co-gcs-processor/blobs/{'e' * 64}.bin"
    assert request.output_size_bytes == 512
    assert request.output_media_type == AUDIO_ENVELOPE_MEDIA_TYPE
    assert request.processor_version == "0.54.10+1"
    assert request.fact_spec_fingerprint == FEATURES_FP
    assert request.spec_schema_version == 1
    assert request.decided_by_command_id == command.command_id
    assert command.state == "stored"
    assert command.closed_at is not None


async def test_a_redelivered_success_keeps_the_first(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)
    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)
    await pr.apply_processing_complete(
        session, _complete(command.command_id, digest="9" * 64), environ=ON
    )
    assert request.output_digest == f"sha256:{'e' * 64}"


async def test_an_output_of_the_wrong_type_fails_the_request(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)

    await pr.apply_processing_complete(
        session, _complete(command.command_id, media_type=ALIGNMENT_MEDIA_TYPE), environ=ON
    )

    assert request.state == "failed"
    assert request.reason == pr.REASON_UNEXPECTED_OUTPUT
    assert ALIGNMENT_MEDIA_TYPE in request.detail
    assert request.output_digest is None
    assert command.state == "failed"
    assert command.reason == pr.REASON_UNEXPECTED_OUTPUT


async def test_a_fact_for_a_command_archiver_never_issued_is_unknown(session):
    with pytest.raises(UnknownCommandError):
        await pr.apply_processing_complete(session, _complete(str(ULID())), environ=ON)
    with pytest.raises(UnknownCommandError):
        await pr.apply_processing_failed(session, _failed(str(ULID())), environ=ON)


async def test_a_transient_failure_keeps_the_request_open(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)

    await pr.apply_processing_failed(
        session, _failed(command.command_id, reason="transient", terminal=False), environ=ON
    )

    assert request.state == "requested"
    assert command.state == "requested"
    assert command.reason == "transient"
    assert command.terminal is False


async def test_a_terminal_failure_fails_the_request(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)

    await pr.apply_processing_failed(session, _failed(command.command_id), environ=ON)

    assert request.state == "failed"
    assert request.reason == "input_unreadable"
    assert request.detail == "from the test"
    assert command.state == "failed"
    assert command.closed_at is not None


async def test_a_failure_never_overrides_a_success(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)
    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)
    await pr.apply_processing_failed(session, _failed(command.command_id), environ=ON)
    assert request.state == "stored"
    assert command.state == "stored"


async def test_a_late_success_outranks_an_abandon(session):
    await _analysis_copy(session)
    request, _ = await _features(session)
    [command] = await _commands(session, request)
    command.issued_at = datetime.now(UTC) - timedelta(hours=25)
    await session.flush()
    await pr.reap_open_processing(session, environ=ON)
    assert request.state == "abandoned"

    await pr.apply_processing_complete(session, _complete(command.command_id), environ=ON)

    assert request.state == "stored"
    assert request.reason is None


# --- re-issue after a later answer ---


async def _two_in_flight(session, *, silent_age: timedelta, attempt: int = 1):
    """Two requests sent; the first's command issued ``silent_age`` ago."""
    await _analysis_copy(session, digest="1" * 64)
    await _analysis_copy(session, digest="2" * 64)
    silent, _ = await _features(session, digest="1" * 64)
    answered, _ = await _features(session, digest="2" * 64)
    [silent_command] = await _commands(session, silent)
    [answered_command] = await _commands(session, answered)
    silent_command.issued_at = datetime.now(UTC) - silent_age
    silent_command.attempt = attempt
    await session.flush()
    return silent, silent_command, answered_command


async def test_a_silent_command_is_reissued_once_a_later_one_is_answered(session):
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1)
    )

    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=ON)

    assert silent_command.state == "abandoned"
    assert silent_command.reason == pr.REASON_SUPERSEDED
    assert silent.state == "requested"
    commands = await _commands(session, silent)
    assert [c.attempt for c in commands] == [1, 2]
    assert commands[1].reissue_of == silent_command.command_id
    assert commands[1].command_id in {p["command_id"] for p in await _outbox(session)}


async def test_a_failure_from_a_later_command_also_reissues(session):
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1)
    )
    await pr.apply_processing_failed(session, _failed(answered_command.command_id), environ=ON)
    assert len(await _commands(session, silent)) == 2


async def test_a_command_inside_processors_own_bound_is_not_reissued(session):
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(minutes=10)
    )
    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=ON)
    assert silent_command.state == "requested"
    assert len(await _commands(session, silent)) == 1


async def test_a_silent_reissue_is_abandoned_not_reissued(session):
    """A lost re-issue frees its in-flight slot at the next answer, not the reaper's day."""
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1), attempt=2
    )
    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=ON)
    assert silent_command.state == "abandoned"
    assert silent_command.reason == pr.REASON_SUPERSEDED
    assert silent_command.closed_at is not None
    assert silent.state == "abandoned"
    assert silent.reason == pr.REASON_SUPERSEDED
    assert len(await _commands(session, silent)) == 1


async def test_a_silent_command_of_a_settled_request_is_abandoned(session):
    """Attempt 1's late success stored the request; its lost re-issue frees the slot."""
    await _analysis_copy(session, digest="3" * 64)
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1)
    )
    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=ON)
    await pr.apply_processing_complete(session, _complete(silent_command.command_id), environ=ON)
    assert silent.state == "stored"
    [_, reissue] = await _commands(session, silent)
    reissue.issued_at = datetime.now(UTC) - timedelta(hours=1)
    await session.flush()
    later, _ = await _features(session, digest="3" * 64)
    [later_command] = await _commands(session, later)

    await pr.apply_processing_complete(session, _complete(later_command.command_id), environ=ON)

    assert reissue.state == "abandoned"
    assert reissue.reason == pr.REASON_SUPERSEDED
    assert reissue.closed_at is not None
    assert silent.state == "stored"
    assert silent.decided_by_command_id == silent_command.command_id
    assert len(await _commands(session, silent)) == 2


async def test_nothing_is_reissued_while_the_switch_is_off(session):
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1)
    )
    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=OFF)
    assert silent_command.state == "requested"


async def test_the_silent_commands_own_late_success_still_stores(session):
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1)
    )
    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=ON)
    await pr.apply_processing_complete(session, _complete(silent_command.command_id), environ=ON)
    assert silent.state == "stored"
    assert silent.decided_by_command_id == silent_command.command_id


# --- the reaper ---


async def test_the_reaper_abandons_a_request_silent_past_the_horizon(session):
    await _analysis_copy(session, digest="1" * 64)
    await _analysis_copy(session, digest="2" * 64)
    await _analysis_copy(session, digest="3" * 64)
    old, _ = await _features(session, digest="1" * 64)
    young, _ = await _features(session, digest="2" * 64)
    waiting, _ = await _features(session, digest="3" * 64)
    [command] = await _commands(session, old)
    command.issued_at = datetime.now(UTC) - timedelta(hours=25)
    await session.flush()

    abandoned = await pr.reap_open_processing(session, environ=ON)

    assert abandoned == 1
    assert command.state == "abandoned"
    assert command.reason == pr.REASON_NO_FACT
    assert old.state == "abandoned"
    assert old.reason == pr.REASON_NO_FACT
    assert old.closed_at is not None
    assert young.state == "requested"
    assert waiting.state == "requested"  # the freed slot is dispatched


async def test_the_horizon_is_a_day():
    assert pr.DEFAULT_REAP_HORIZON == timedelta(hours=24)
    assert timedelta(minutes=30) == pr.REISSUE_GRACE


# --- the view ---


async def test_view_shows_the_latest_command(session):
    silent, silent_command, answered_command = await _two_in_flight(
        session, silent_age=timedelta(hours=1)
    )
    await pr.apply_processing_complete(session, _complete(answered_command.command_id), environ=ON)

    shown = await pr.view(session, silent)

    assert shown.request is silent
    assert shown.latest.attempt == 2
    assert await pr.find_request(session, silent.request_id) is silent
    assert await pr.find_request(session, ULID()) is None


# --- the dashboard's reads (archiver#687) ---


def _row(source, *, created_at: datetime, state: str = "queued", processor="audio_features"):
    return ProcessingRequest(
        processor=processor,
        info_source_id=source.info_source_id,
        input_digests=[ANALYSIS],
        inputs=[],
        spec={},
        spec_fingerprint="fp",
        state=state,
        created_at=created_at,
    )


def _process_command(request, *, attempt: int, issued_at: datetime, state="requested", **kw):
    return ProcessingCommand(
        command_id=str(ULID()),
        request_id=request.request_id,
        attempt=attempt,
        issued_at=issued_at,
        state=state,
        **kw,
    )


@pytest.mark.asyncio
async def test_open_command_count_is_the_count_dispatch_throttles_on(session):
    source = await _analysis_copy(session)
    open_one = _row(source, created_at=OCCURRED, state="requested")
    closed = _row(source, created_at=OCCURRED, state="stored")
    session.add_all([open_one, closed])
    await session.flush()
    session.add_all(
        [
            _process_command(open_one, attempt=1, issued_at=OCCURRED),
            _process_command(
                closed, attempt=1, issued_at=OCCURRED, state="stored", closed_at=OCCURRED
            ),
        ]
    )
    await session.flush()

    assert await pr.open_command_count(session) == 1


@pytest.mark.asyncio
async def test_source_views_are_newest_first_with_the_latest_command_and_a_total(session):
    source = await _analysis_copy(session)
    elsewhere = await _analysis_copy(session, "c" * 64)
    old = _row(source, created_at=OCCURRED, state="requested")
    new = _row(source, created_at=OCCURRED + timedelta(hours=1), processor="align")
    session.add_all([old, new, _row(elsewhere, created_at=OCCURRED)])
    await session.flush()
    lost = _process_command(old, attempt=1, issued_at=OCCURRED, state="abandoned")
    reissue = _process_command(old, attempt=2, issued_at=OCCURRED + timedelta(hours=1))
    session.add_all([lost, reissue])
    await session.flush()

    views, total = await pr.source_views(session, [source.info_source_id], limit=1)
    both, _ = await pr.source_views(session, [source.info_source_id], limit=5)
    none, nothing = await pr.source_views(session, [], limit=5)

    assert total == 2
    assert [v.request.request_id for v in views] == [new.request_id]
    assert views[0].latest is None
    assert both[1].latest.command_id == reissue.command_id
    assert (none, nothing) == ([], 0)
