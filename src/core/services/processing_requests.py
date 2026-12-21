"""Processing requests: validate, cache, issue ``content.process`` under a throttle, apply facts.

Slice C of archiver#662. A client asks Archiver to run one of Processor's media
transforms over inputs Archiver recorded (``request_processing``):

- ``audio_features``: one input, an ``analysis-audio/1`` copy a media
  preservation stored (slice B), by its digest.
- ``align``: two inputs, reference then target, each the envelope a stored
  ``audio_features`` request produced, by its digest.

``extract`` is Watcher's, and is refused here.

**Inputs are never taken from the caller.** The caller names digests; Archiver
reads each one's store URI from its own record of the producer's fact
(``media_outputs.uri`` for an analysis copy, ``processing_requests.output_uri``
for an envelope; archiver#698), never rebuilding a bucket layout, and the
``info_source_id`` the contract reports (the analysis copy's source, or the
target's). The spec is validated by the processor's
co-core model and sent whole (``to_spec()``), so its defaults are filled.

**The cache index** is (``processor``, ``input_digests`` in order,
``spec_fingerprint``). A repeat is answered from a request that is open (on the
fingerprint computed at the request), stored (on the fact's own
``spec_fingerprint``: Processor's word, never a local one; an ``empty`` outcome
included), or failed with a **verdict** (archiver#704): ``extraction_error`` from a
Processor that names its build (``processor_version``, on the request's own
fingerprint). Processor split the give-up out as ``attempts_exhausted`` in co-core
0.54.13 (processor#224), and the same release put ``processor_version`` on every
failure (processor#225), so its presence marks a post-split verdict: the same
inputs and spec fail the same way again. A pre-split ``extraction_error`` (no
``processor_version``) may be a give-up after strikes (archiver#694), so it, every
other failure and an abandon let a repeat issue again. Stored outranks open, open
outranks a verdict.

**Off unless switched on.** ``ARCHIVER_PROCESSING_ISSUANCE`` is set only in
``deploy/archiver.service``. While it is off a request is recorded ``queued``
and nothing is sent. **At most N commands in flight**
(``ARCHIVER_PROCESSING_MAX_IN_FLIGHT``, default 2, also unit-only, clamped to a
ceiling of 2: ``MAX_IN_FLIGHT_CEILING``, archiver#695), counted on
``content.process`` alone. ``dispatch`` sends the oldest queued requests into
free slots, under a transaction-scoped advisory lock.

**Facts**, correlated on ``command_id``:

- ``processing_complete`` always closes the command. The first success decides
  the request's output, and it outranks a failure or an abandon. An output of
  the wrong type for the processor fails the request ``unexpected_output``.
- ``processing_failed`` closes the command only when ``terminal``, and fails the
  request only when it came from the request's latest command.
- An unknown ``command_id`` (Watcher's ``extract`` traffic shares the stream)
  raises ``UnknownCommandError``, which the consumer acks and drops quietly.

**Re-issue (Watcher's issuer rule).** Processor answers in order, so a command
still silent when one issued after it is answered was lost, once it has been
open past ``REISSUE_GRACE``, Processor's own bound. It is abandoned, freeing its
in-flight slot, and re-issued once under a fresh ``command_id`` when it was a
first attempt its open request still waits on; a lost re-issue abandons its
request. **The reaper** abandons a command still open after
``DEFAULT_REAP_HORIZON`` (24 h), and its request with it.

**Never capped.** ``content.process`` is a command stream: never XTRIMmed.

Nothing here commits: the caller owns the transaction, so a command row and its
outbox row land together.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import NamedTuple

from co_core.pure.adapters.bus.streams import CONTENT_PROCESS
from co_core.pure.align.models import (
    ALIGNMENT_MEDIA_TYPE,
    ANALYSIS_AUDIO_MEDIA_TYPE,
    AUDIO_ENVELOPE_MEDIA_TYPE,
)
from co_core.pure.align.spec import AlignSpec, FeaturesSpec
from co_core.pure.models.changes import (
    ContentProcessCommandEmit,
    ProcessingCompleteEvent,
    ProcessingFailedEvent,
    ProcessInputEmit,
)
from co_core.pure.util.blobstore import validate_fingerprint
from co_core.pure.util.hashing import bare_sha256
from pydantic import ValidationError
from sqlalchemy import Select, and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.logging import get_logger
from src.core.models import (
    ChangesOutboxRow,
    MediaOutput,
    MediaPreservation,
    ProcessingCommand,
    ProcessingRequest,
)
from src.core.services.media_preservation import OUTPUT_ANALYSIS
from src.core.services.replication_writeback import UnknownCommandError

logger = get_logger(__name__)

PROCESS_TOPIC = CONTENT_PROCESS

ISSUANCE_ENV = "ARCHIVER_PROCESSING_ISSUANCE"
MAX_IN_FLIGHT_ENV = "ARCHIVER_PROCESSING_MAX_IN_FLIGHT"

DEFAULT_MAX_IN_FLIGHT = 2
# The fairness bound protecting Watcher's ``extract`` on Processor's serial
# consumer (archiver#695; CannObserv/processor docs/specs/
# 2026-09-29-processor-service-design.md, Section 4): a Watcher command can wait
# behind every open Archiver command, N x 3 attempts x 240 s + 120 s. At 2 that is
# 1,560 s, under Watcher's 1,800 s line; at 3 it is 2,280 s. N is the total across
# processors (``open_command_count``). Raising this is a reviewed change citing a
# Processor spec amendment, never a setting.
MAX_IN_FLIGHT_CEILING = 2
DEFAULT_REAP_HORIZON = timedelta(hours=24)
# Processor's own bound on one command: three attempts of at most 240 s, twice
# over, plus two minutes of slack (2 x 3 x 240 + 120 s = 26 min). A command open
# longer than this, with a later one answered, was lost.
REISSUE_GRACE = timedelta(minutes=30)
MAX_REISSUES = 1

_TRUTHY = frozenset({"1", "true", "yes", "on"})

# Unusable ``MAX_IN_FLIGHT_ENV`` values already warned about: the knob is read on
# every dispatch, so a typo is reported once per value, not per fact.
_REPORTED_LIMITS: set[str] = set()

PROCESSOR_AUDIO_FEATURES = "audio_features"
PROCESSOR_ALIGN = "align"
PROCESSORS = (PROCESSOR_AUDIO_FEATURES, PROCESSOR_ALIGN)

_SPECS: dict[str, type[FeaturesSpec] | type[AlignSpec]] = {
    PROCESSOR_AUDIO_FEATURES: FeaturesSpec,
    PROCESSOR_ALIGN: AlignSpec,
}
_INPUT_COUNTS = {PROCESSOR_AUDIO_FEATURES: 1, PROCESSOR_ALIGN: 2}
_MEDIA_TYPES = {PROCESSOR_AUDIO_FEATURES: ANALYSIS_AUDIO_MEDIA_TYPE, PROCESSOR_ALIGN: None}
OUTPUT_MEDIA_TYPES = {
    PROCESSOR_AUDIO_FEATURES: AUDIO_ENVELOPE_MEDIA_TYPE,
    PROCESSOR_ALIGN: ALIGNMENT_MEDIA_TYPE,
}

STATE_QUEUED = "queued"
STATE_REQUESTED = "requested"
STATE_STORED = "stored"
STATE_FAILED = "failed"
STATE_ABANDONED = "abandoned"
OPEN_STATES = frozenset({STATE_QUEUED, STATE_REQUESTED})
VERDICT_FAILURES = frozenset({"extraction_error"})
"""Failures that are an answer: the same inputs and spec fail the same way again.
Cached only with ``processor_version`` set (archiver#704); see ``_cached``."""

REASON_NO_FACT = "no_fact_before_horizon"
REASON_SUPERSEDED = "no_fact_after_a_later_answer"
REASON_UNEXPECTED_OUTPUT = "unexpected_output"

# pg_advisory_xact_lock's key for every processing write that reads the
# in-flight count, the queue or the cache index.
_LOCK_KEY = 662_000_002


class ProcessingRequestError(ValueError):
    """A request Archiver refuses before anything is queued. ``code`` is the API's."""

    code = "invalid_request"


class UnsupportedProcessor(ProcessingRequestError):
    """Not ``audio_features`` or ``align``: ``extract`` is Watcher's."""

    code = "unsupported_processor"


class InvalidInputs(ProcessingRequestError):
    """The wrong number of inputs for the processor, or one that is not a sha256 digest."""

    code = "invalid_inputs"


class UnknownInput(ProcessingRequestError):
    """An input digest Archiver holds no stored output for."""

    code = "unknown_input"


class InvalidSpec(ProcessingRequestError):
    """The processor's spec model refuses ``spec``."""

    code = "invalid_spec"


class InvalidCommand(ProcessingRequestError):
    """The command co-core's Emit would refuse."""

    code = "invalid_command"


class RequestOutcome(NamedTuple):
    """The request a caller is answered with, and whether this call created it."""

    request: ProcessingRequest
    created: bool


class RequestView(NamedTuple):
    """A request and its latest command (``None`` while queued)."""

    request: ProcessingRequest
    latest: ProcessingCommand | None


def issuance_enabled(environ: Mapping[str, str] = os.environ) -> bool:
    """Whether ``content.process`` may be sent. Read per call, so a test flips it."""
    return (environ.get(ISSUANCE_ENV) or "").strip().lower() in _TRUTHY


def max_in_flight(environ: Mapping[str, str] = os.environ) -> int:
    """``ARCHIVER_PROCESSING_MAX_IN_FLIGHT``, parsed defensively: a typo keeps the default.

    Below 1 is a typo too: zero would stop issuance, which is the switch's job.
    Above ``MAX_IN_FLIGHT_CEILING`` is clamped to it (archiver#695): more would
    break Watcher's bound on Processor's queue. Each unusable or clamped value is
    warned about once per process.
    """
    raw = (environ.get(MAX_IN_FLIGHT_ENV) or "").strip()
    if not raw:
        return DEFAULT_MAX_IN_FLIGHT
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        if raw not in _REPORTED_LIMITS:
            _REPORTED_LIMITS.add(raw)
            logger.warning(
                "Ignoring an unusable processing in-flight limit; using the default",
                extra={"value": raw, "default": DEFAULT_MAX_IN_FLIGHT},
            )
        return DEFAULT_MAX_IN_FLIGHT
    if value > MAX_IN_FLIGHT_CEILING:
        if raw not in _REPORTED_LIMITS:
            _REPORTED_LIMITS.add(raw)
            logger.warning(
                "Clamping the processing in-flight limit to its ceiling",
                extra={"value": raw, "ceiling": MAX_IN_FLIGHT_CEILING},
            )
        return MAX_IN_FLIGHT_CEILING
    return value


# --- the request ---


async def request_processing(
    session: AsyncSession,
    *,
    processor: str,
    inputs: Sequence[str],
    spec: dict | None = None,
    environ: Mapping[str, str] = os.environ,
) -> RequestOutcome:
    """Answer a request from the cache, or record it and dispatch. Does not commit.

    Raises:
        ProcessingRequestError: a subclass naming what was refused.
    """
    if processor not in PROCESSORS:
        raise UnsupportedProcessor(
            f"processor must be one of {list(PROCESSORS)}; got {processor!r}"
        )
    digests = _digests(processor, inputs)
    model = _spec(processor, spec)
    source_spec = model.to_spec()
    fingerprint = model.fingerprint()
    info_source_id, wire_inputs = await _resolve_inputs(session, processor, digests)

    await _lock(session)
    cached = await _cached(session, processor, digests, fingerprint)
    if cached is not None:
        return RequestOutcome(cached, False)

    request = ProcessingRequest(
        processor=processor,
        info_source_id=info_source_id,
        input_digests=digests,
        inputs=wire_inputs,
        spec=source_spec,
        spec_fingerprint=fingerprint,
        media_type=_MEDIA_TYPES[processor],
        state=STATE_QUEUED,
    )
    session.add(request)
    await session.flush()
    logger.info(
        "Processing requested",
        extra={
            "request_id": str(request.request_id),
            "processor": processor,
            "spec_fingerprint": fingerprint,
        },
    )
    await dispatch(session, environ=environ)
    return RequestOutcome(request, True)


def _digests(processor: str, inputs: Sequence[str]) -> list[str]:
    """The inputs as bare hex, in order; ``sha256:<hex>`` is accepted and stripped."""
    wanted = _INPUT_COUNTS[processor]
    if len(inputs) != wanted:
        raise InvalidInputs(f"{processor} takes {wanted} input(s); got {len(inputs)}")
    digests = []
    for value in inputs:
        try:
            bare = bare_sha256(value) if value.startswith("sha256:") else value
            digests.append(validate_fingerprint(bare))
        except (AttributeError, ValueError) as e:
            raise InvalidInputs(f"input {value!r} is not a sha256 digest") from e
    return digests


def _spec(processor: str, spec: dict | None) -> FeaturesSpec | AlignSpec:
    try:
        return _SPECS[processor].model_validate(spec or {})
    except ValidationError as e:
        raise InvalidSpec(f"spec is not a valid {processor} spec: {e}") from e


async def _resolve_inputs(
    session: AsyncSession, processor: str, digests: list[str]
) -> tuple[ULID, list[dict]]:
    """The reported source, and each input as the ``{uri, digest}`` pair it is sent as.

    The URI is the one the producer's fact reported, as Archiver recorded it
    (archiver#698): ``media_outputs.uri`` for an analysis rendition,
    ``processing_requests.output_uri`` for an envelope. Each came from co-core's
    ``BlobStore.uri_for`` in the producer's configured bucket, so it is accepted by
    construction, and it stays right when a bucket moves. A stored row without
    one is not an input: Archiver never rebuilds where a producer filed it.
    """
    if processor == PROCESSOR_AUDIO_FEATURES:
        [digest] = digests
        found = await _analysis_source(session, digest)
        if found is None:
            raise UnknownInput(f"no stored {OUTPUT_ANALYSIS} copy has digest {digest}")
        source, uri = found
        return source, [{"uri": uri, "digest": digest}]
    sources, pairs = [], []
    for digest in digests:
        found = await _envelope_source(session, digest)
        if found is None:
            raise UnknownInput(f"no stored audio_features envelope has digest {digest}")
        source, uri = found
        sources.append(source)
        pairs.append({"uri": uri, "digest": digest})
    return sources[-1], pairs  # the target's source, per the contract


async def _analysis_source(session: AsyncSession, digest: str) -> tuple[ULID, str] | None:
    """The newest stored analysis copy with ``digest``: its source and its reported URI."""
    row = (
        await session.execute(
            select(MediaPreservation.info_source_id, MediaOutput.uri)
            .join(MediaOutput, MediaOutput.preservation_id == MediaPreservation.preservation_id)
            .where(
                MediaOutput.output == OUTPUT_ANALYSIS,
                MediaOutput.status == STATE_STORED,
                MediaOutput.content_fingerprint == digest,
                MediaOutput.uri.is_not(None),
            )
            .order_by(MediaPreservation.created_at.desc(), MediaPreservation.preservation_id.desc())
            .limit(1)
        )
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def _envelope_source(session: AsyncSession, digest: str) -> tuple[ULID, str] | None:
    """The newest stored envelope with ``digest``: its source and its reported URI."""
    row = (
        await session.execute(
            select(ProcessingRequest.info_source_id, ProcessingRequest.output_uri)
            .where(
                ProcessingRequest.processor == PROCESSOR_AUDIO_FEATURES,
                ProcessingRequest.state == STATE_STORED,
                ProcessingRequest.empty.is_(False),
                ProcessingRequest.output_digest == f"sha256:{digest}",
                ProcessingRequest.output_uri.is_not(None),
            )
            .order_by(ProcessingRequest.created_at.desc(), ProcessingRequest.request_id.desc())
            .limit(1)
        )
    ).one_or_none()
    return (row[0], row[1]) if row is not None else None


async def _cached(
    session: AsyncSession, processor: str, digests: list[str], fingerprint: str
) -> ProcessingRequest | None:
    """The request that already answers this key: stored, then open, then a verdict.

    A verdict is a failed ``extraction_error`` carrying ``processor_version``: from
    a post-split Processor, where a give-up is ``attempts_exhausted`` (archiver#704).
    Without it, the failure may be a give-up (archiver#694) and answers nothing.
    """
    rows = (
        await session.execute(
            select(ProcessingRequest)
            .where(
                ProcessingRequest.processor == processor,
                ProcessingRequest.input_digests == digests,
                or_(
                    and_(
                        ProcessingRequest.state.in_(OPEN_STATES),
                        ProcessingRequest.spec_fingerprint == fingerprint,
                    ),
                    and_(
                        ProcessingRequest.state == STATE_STORED,
                        ProcessingRequest.fact_spec_fingerprint == fingerprint,
                    ),
                    and_(
                        ProcessingRequest.state == STATE_FAILED,
                        ProcessingRequest.reason.in_(VERDICT_FAILURES),
                        ProcessingRequest.processor_version.is_not(None),
                        ProcessingRequest.spec_fingerprint == fingerprint,
                    ),
                ),
            )
            .order_by(ProcessingRequest.created_at.desc(), ProcessingRequest.request_id.desc())
        )
    ).scalars()
    rank = {STATE_STORED: 0, STATE_REQUESTED: 1, STATE_QUEUED: 1, STATE_FAILED: 2}
    return min(rows, key=lambda r: rank[r.state], default=None)


# --- the view ---


async def find_request(session: AsyncSession, request_id: ULID) -> ProcessingRequest | None:
    """The request ``request_id``, or ``None``."""
    return await session.get(ProcessingRequest, request_id)


async def view(session: AsyncSession, request: ProcessingRequest) -> RequestView:
    """What a reader is shown of ``request``: it and its latest command."""
    latest = (await session.execute(_latest_query(request))).scalar_one_or_none()
    return RequestView(request, latest)


async def source_views(
    session: AsyncSession, info_source_ids: Sequence[ULID], *, limit: int
) -> tuple[list[RequestView], int]:
    """The newest ``limit`` requests on any of ``info_source_ids``, and how many there are.

    The dashboard's read (archiver#687). ``info_source_id`` is reporting only,
    the one link from a request to an item's sources. Two queries for the page,
    and the latest command is ``_latest_query``'s, in its order.
    """
    ids = list(info_source_ids)
    if not ids:
        return [], 0
    where = ProcessingRequest.info_source_id.in_(ids)
    total = (
        await session.execute(select(func.count()).select_from(ProcessingRequest).where(where))
    ).scalar_one()
    requests = list(
        (
            await session.execute(
                select(ProcessingRequest)
                .where(where)
                .order_by(ProcessingRequest.created_at.desc(), ProcessingRequest.request_id.desc())
                .limit(limit)
            )
        ).scalars()
    )
    if not requests:
        return [], total
    latest = {
        c.request_id: c
        for c in (
            await session.execute(
                select(ProcessingCommand)
                .where(ProcessingCommand.request_id.in_([r.request_id for r in requests]))
                # DISTINCT ON keeps the first row per request_id: ``_latest_query``'s order.
                .order_by(
                    ProcessingCommand.request_id,
                    ProcessingCommand.attempt.desc(),
                    ProcessingCommand.issued_at.desc(),
                    ProcessingCommand.command_id.desc(),
                )
                .distinct(ProcessingCommand.request_id)
            )
        ).scalars()
    }
    return [RequestView(r, latest.get(r.request_id)) for r in requests], total


async def open_command_count(session: AsyncSession) -> int:
    """Commands sent and not yet answered: what ``dispatch`` holds under ``max_in_flight``."""
    return (
        await session.execute(
            select(func.count())
            .select_from(ProcessingCommand)
            .where(
                ProcessingCommand.state == STATE_REQUESTED,
                ProcessingCommand.closed_at.is_(None),
            )
        )
    ).scalar_one()


# --- dispatch ---


async def dispatch(
    session: AsyncSession, *, environ: Mapping[str, str] = os.environ
) -> list[ProcessingCommand]:
    """Send the oldest queued requests into free in-flight slots. Caller commits.

    Returns the commands sent; none while the switch is off.
    """
    if not issuance_enabled(environ):
        return []
    await _lock(session)
    slots = max_in_flight(environ) - await open_command_count(session)
    if slots <= 0:
        return []
    queued = (
        await session.execute(
            select(ProcessingRequest)
            .where(ProcessingRequest.state == STATE_QUEUED)
            .order_by(ProcessingRequest.created_at, ProcessingRequest.request_id)
            .limit(slots)
            .with_for_update(skip_locked=True)
        )
    ).scalars()
    sent = []
    for request in queued:
        command = await _contained_issue(session, request)
        if command is None:
            continue
        request.state = STATE_REQUESTED
        request.issued_at = command.issued_at
        sent.append(command)
    await session.flush()
    return sent


async def _contained_issue(
    session: AsyncSession, request: ProcessingRequest
) -> ProcessingCommand | None:
    """Issue one queued request in a savepoint; a refused one fails alone.

    ``dispatch`` runs inside every fact and every reaper sweep, so one row the
    Emit now refuses must not roll back those writes or block the rows behind it.
    """
    try:
        async with session.begin_nested():
            command = _issue(session, request)
            await session.flush()
    except InvalidCommand as e:
        logger.error(
            "Queued processing request refused at issue; failing it",
            extra={"request_id": str(request.request_id), "error": str(e)},
        )
        request.reason = InvalidCommand.code
        request.detail = str(e)[:2000]
        _close_request(request, STATE_FAILED)
        return None
    return command


def _emit(request: ProcessingRequest, command_id: str) -> ContentProcessCommandEmit:
    """The wire command, validated by co-core's Emit; a refusal is ``InvalidCommand``."""
    first, *extra = request.inputs
    try:
        return ContentProcessCommandEmit(
            occurred_at=datetime.now(UTC),
            command_id=command_id,
            info_source_id=str(request.info_source_id),
            input_uri=first["uri"],
            input_digest=first["digest"],
            processor=request.processor,
            source_spec=request.spec,
            media_type=request.media_type,
            extra_inputs=[ProcessInputEmit(uri=i["uri"], digest=i["digest"]) for i in extra],
        )
    except (ValidationError, KeyError, TypeError, ValueError) as e:
        raise InvalidCommand(f"the content.process command would be refused: {e}") from e


def _issue(
    session: AsyncSession,
    request: ProcessingRequest,
    *,
    reissue_of: str | None = None,
    attempt: int = 1,
) -> ProcessingCommand:
    """Add one command row and its outbox row, from what the request recorded."""
    emit = _emit(request, str(ULID()))
    command = ProcessingCommand(
        command_id=emit.command_id,
        request_id=request.request_id,
        reissue_of=reissue_of,
        attempt=attempt,
        issued_at=emit.occurred_at,
        state=STATE_REQUESTED,
    )
    session.add(command)
    session.add(ChangesOutboxRow(topic=PROCESS_TOPIC, payload=emit.model_dump(mode="json")))
    logger.info(
        "Processing command issued",
        extra={
            "command_id": emit.command_id,
            "request_id": str(request.request_id),
            "processor": request.processor,
            "reissue_of": reissue_of,
            "attempt": attempt,
        },
    )
    return command


# --- the facts ---


async def apply_processing_complete(
    session: AsyncSession,
    fact: ProcessingCompleteEvent,
    *,
    environ: Mapping[str, str] = os.environ,
) -> ProcessingRequest:
    """Record ``processing_complete``: it always closes the command. Does not commit.

    Raises:
        UnknownCommandError: Archiver never issued this command.
    """
    command = await _load(session, fact.command_id)
    request = await _request_of(session, command)
    await _reissue_silent(session, command, environ)
    if command.state == STATE_STORED:
        logger.info(
            "Redelivered processing success; keeping the first",
            extra={"command_id": fact.command_id, "occurred_at": fact.occurred_at.isoformat()},
        )
        return request

    expected = OUTPUT_MEDIA_TYPES[request.processor]
    if fact.output_media_type != expected:
        await _unexpected_output(session, request, command, fact, expected)
    else:
        command.reason = None
        command.detail = None
        _close(command, STATE_STORED, fact.occurred_at)
        if request.state == STATE_STORED:
            logger.info(
                "Processing success for a request another command already stored; "
                "keeping the first",
                extra={
                    "command_id": fact.command_id,
                    "request_id": str(request.request_id),
                    "decided_by_command_id": request.decided_by_command_id,
                },
            )
        else:
            _record_output(request, command, fact)
    await dispatch(session, environ=environ)
    return request


def _record_output(
    request: ProcessingRequest, command: ProcessingCommand, fact: ProcessingCompleteEvent
) -> None:
    request.empty = fact.empty
    request.output_digest = fact.output_digest
    request.output_uri = fact.output_uri
    request.output_size_bytes = fact.output_size_bytes
    request.output_media_type = fact.output_media_type
    request.processor_version = fact.processor_version
    request.fact_spec_fingerprint = fact.spec_fingerprint
    request.spec_schema_version = fact.spec_schema_version
    request.decided_by_command_id = command.command_id
    request.reason = None
    request.detail = None
    _close_request(request, STATE_STORED)
    logger.info(
        "Processing output stored",
        extra={
            "command_id": command.command_id,
            "request_id": str(request.request_id),
            "empty": fact.empty,
            "output_digest": fact.output_digest,
        },
    )


async def _unexpected_output(
    session: AsyncSession,
    request: ProcessingRequest,
    command: ProcessingCommand,
    fact: ProcessingCompleteEvent,
    expected: str,
) -> None:
    """A success Archiver can't apply: the output is not what the processor produces."""
    detail = f"{request.processor} answered with {fact.output_media_type!r}; expected {expected!r}"
    command.reason = REASON_UNEXPECTED_OUTPUT
    command.detail = detail
    _close(command, STATE_FAILED, fact.occurred_at)
    logger.warning(
        "Processing output of an unexpected type; failing the command",
        extra={
            "command_id": command.command_id,
            "request_id": str(request.request_id),
            "output_media_type": fact.output_media_type,
            "expected": expected,
        },
    )
    latest = await _latest_command(session, request)
    if request.state != STATE_STORED and latest.command_id == command.command_id:
        request.reason = REASON_UNEXPECTED_OUTPUT
        request.detail = detail
        _close_request(request, STATE_FAILED)


async def apply_processing_failed(
    session: AsyncSession,
    fact: ProcessingFailedEvent,
    *,
    environ: Mapping[str, str] = os.environ,
) -> ProcessingRequest:
    """Record ``processing_failed``. It closes the command only when ``terminal``.

    It never overrides a success, and an older fact never overrides a newer one.
    A terminal failure fails the request only when it came from the latest
    command. Does not commit.

    Raises:
        UnknownCommandError: Archiver never issued this command.
    """
    command = await _load(session, fact.command_id)
    request = await _request_of(session, command)
    await _reissue_silent(session, command, environ)
    if command.state == STATE_STORED:
        logger.warning(
            "Ignoring a failure fact for an already-stored processing command",
            extra={"command_id": fact.command_id, "reason": fact.reason},
        )
        return request
    if not fact.terminal and command.state != STATE_REQUESTED:
        logger.info(
            "Ignoring a non-terminal processing fact for a closed command",
            extra={"command_id": fact.command_id, "state": command.state},
        )
        return request
    if command.last_fact_at is not None and fact.occurred_at < command.last_fact_at:
        logger.info(
            "Ignoring a processing fact older than one already applied",
            extra={"command_id": fact.command_id, "occurred_at": fact.occurred_at.isoformat()},
        )
        return request

    command.reason = fact.reason
    command.detail = fact.detail
    command.terminal = fact.terminal
    command.last_fact_at = fact.occurred_at
    logger.log(
        logging.WARNING if fact.terminal else logging.INFO,
        "Processing command failed" if fact.terminal else "Processing attempt failed; retrying",
        extra={
            "command_id": fact.command_id,
            "request_id": str(request.request_id),
            "reason": fact.reason,
            "terminal": fact.terminal,
        },
    )
    if not fact.terminal:
        return request

    _close(command, STATE_FAILED, fact.occurred_at)
    latest = await _latest_command(session, request)
    if request.state != STATE_STORED and latest.command_id == command.command_id:
        request.reason = fact.reason
        request.detail = fact.detail
        request.processor_version = fact.processor_version
        _close_request(request, STATE_FAILED)
    await dispatch(session, environ=environ)
    return request


# --- re-issue after a later answer ---


async def _reissue_silent(
    session: AsyncSession, answered: ProcessingCommand, environ: Mapping[str, str]
) -> None:
    """Close each command issued before ``answered`` and silent past the grace.

    Processor answers in order, so an earlier command still open when a later
    one is answered was lost. Each is abandoned, so it stops holding an
    in-flight slot, and re-issued only when it is a first attempt and still its
    open request's latest command; otherwise its request, if still waiting on
    it, is abandoned too. Nothing happens while the switch is off: nothing is
    dispatched then, so no slot is held.
    """
    if not issuance_enabled(environ):
        return
    cutoff = datetime.now(UTC) - REISSUE_GRACE
    silent = list(
        (
            await session.execute(
                select(ProcessingCommand)
                .where(
                    ProcessingCommand.state == STATE_REQUESTED,
                    ProcessingCommand.closed_at.is_(None),
                    ProcessingCommand.issued_at < answered.issued_at,
                    ProcessingCommand.issued_at <= cutoff,
                    ProcessingCommand.command_id != answered.command_id,
                )
                .order_by(ProcessingCommand.issued_at, ProcessingCommand.command_id)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    for command in silent:
        request = await _request_of(session, command)
        waiting = (
            request.state == STATE_REQUESTED
            and (await _latest_command(session, request)).command_id == command.command_id
        )
        reissue = waiting and command.attempt <= MAX_REISSUES
        command.state = STATE_ABANDONED
        command.reason = REASON_SUPERSEDED
        command.closed_at = datetime.now(UTC)
        logger.warning(
            "Processing command silent after a later one was answered; "
            + ("re-issuing" if reissue else "abandoning"),
            extra={
                "command_id": command.command_id,
                "request_id": str(request.request_id),
                "answered_command_id": answered.command_id,
                "issued_at": command.issued_at.isoformat(),
                "attempt": command.attempt,
                "request_state": request.state,
            },
        )
        await session.flush()
        if reissue and await _contained_reissue(session, request, command):
            continue
        if waiting:
            request.reason = REASON_SUPERSEDED
            request.detail = None
            _close_request(request, STATE_ABANDONED)
    await session.flush()


async def _contained_reissue(
    session: AsyncSession, request: ProcessingRequest, command: ProcessingCommand
) -> bool:
    """Re-issue ``command`` in a savepoint; a defect is logged and the abandon stands."""
    try:
        async with session.begin_nested():
            _issue(session, request, reissue_of=command.command_id, attempt=command.attempt + 1)
            await session.flush()
    except Exception:  # noqa: BLE001 - any defect is logged; the abandon stands
        logger.exception(
            "Processing re-issue failed; the request is abandoned",
            extra={"command_id": command.command_id},
        )
        return False
    return True


# --- the reaper ---


async def reap_open_processing(
    session: AsyncSession,
    *,
    horizon: timedelta = DEFAULT_REAP_HORIZON,
    environ: Mapping[str, str] = os.environ,
) -> int:
    """Abandon commands open past ``horizon``, and each request whose latest one it was.

    Then the queue is dispatched into any freed slot. Returns how many commands
    were abandoned. Does not commit.
    """
    cutoff = datetime.now(UTC) - horizon
    stale = list(
        (
            await session.execute(
                select(ProcessingCommand)
                .where(
                    ProcessingCommand.state == STATE_REQUESTED,
                    ProcessingCommand.closed_at.is_(None),
                    ProcessingCommand.issued_at <= cutoff,
                )
                .order_by(ProcessingCommand.issued_at, ProcessingCommand.command_id)
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    for command in stale:
        command.state = STATE_ABANDONED
        command.reason = REASON_NO_FACT
        command.closed_at = now
        logger.warning(
            "Processing command produced no fact before the horizon; abandoning",
            extra={
                "command_id": command.command_id,
                "request_id": str(command.request_id),
                "issued_at": command.issued_at.isoformat(),
                "horizon_hours": horizon.total_seconds() / 3600,
                "attempt": command.attempt,
            },
        )
        await session.flush()
        request = await _request_of(session, command)
        if request.state != STATE_REQUESTED:
            continue
        if (await _latest_command(session, request)).command_id != command.command_id:
            continue
        request.reason = REASON_NO_FACT
        request.detail = None
        _close_request(request, STATE_ABANDONED)
    await session.flush()
    await dispatch(session, environ=environ)
    return len(stale)


# --- helpers ---


async def _lock(session: AsyncSession) -> None:
    """Serialize processing writes that read the in-flight count, the queue or the cache."""
    await session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))


async def _load(session: AsyncSession, command_id: str) -> ProcessingCommand:
    command = await session.get(ProcessingCommand, command_id)
    if command is None:
        raise UnknownCommandError(command_id)
    return command


async def _request_of(session: AsyncSession, command: ProcessingCommand) -> ProcessingRequest:
    request = await session.get(ProcessingRequest, command.request_id)
    if request is None:  # unreachable: the foreign key cascades
        raise UnknownCommandError(command.command_id)
    return request


async def _latest_command(session: AsyncSession, request: ProcessingRequest) -> ProcessingCommand:
    return (await session.execute(_latest_query(request))).scalar_one()


def _latest_query(request: ProcessingRequest) -> Select:
    return (
        select(ProcessingCommand)
        .where(ProcessingCommand.request_id == request.request_id)
        .order_by(
            ProcessingCommand.attempt.desc(),
            ProcessingCommand.issued_at.desc(),
            ProcessingCommand.command_id.desc(),
        )
        .limit(1)
    )


def _close(command: ProcessingCommand, state: str, occurred_at: datetime) -> None:
    command.state = state
    command.terminal = True
    if command.last_fact_at is None or occurred_at > command.last_fact_at:
        command.last_fact_at = occurred_at
    if command.closed_at is None:
        command.closed_at = datetime.now(UTC)


def _close_request(request: ProcessingRequest, state: str) -> None:
    """Close into ``state``; ``closed_at`` dates the state it now holds."""
    if request.closed_at is None or request.state != state:
        request.closed_at = datetime.now(UTC)
    request.state = state
