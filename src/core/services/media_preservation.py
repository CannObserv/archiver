"""Media preservation: queue, issue ``content.media`` under a throttle, apply its facts.

Slice B of archiver#662, to #410's Q7 decision. A client asks for an Information Item's
media to be preserved (``request_preservation``). Archiver records a
``MediaPreservation``, sends one ``content.media`` command for it when the
switch and the in-flight limit allow (``dispatch``), and applies Replicator's
answer on ``content.artifacts`` (``apply_media_stored`` /
``apply_media_failed``). The wire models are co-core's (cannobserv#861).

**Off unless switched on.** ``ARCHIVER_MEDIA_ISSUANCE`` is set only in
``deploy/archiver.service``, never in an env file. While it is off, a request is
still recorded, ``queued``, so a client can build against the routes. Nothing
is sent until the operator switches it on, after broker#185's thresholds are
live and Replicator has created ``replicator.media``.

**At most N commands in flight** (``ARCHIVER_MEDIA_MAX_IN_FLIGHT``, default 2),
counted on ``content.media`` alone (the design's per-stream amendment,
2026-12-19). Replicator has one media worker; its closing-fact figures (a
restart about 8 h after replicator#371, a transient failure about 12 h, and
broker's pending-entry age of 21 h 10 m) assume two commands open. ``dispatch`` sends the oldest
queued preservations into free slots. It runs after a request, after every
fact that closes a command, and on every reaper tick. A transaction-scoped
advisory lock serializes it, so two writers can't both see a free slot.

**One stem per kept output** (§4). ``full``, ``audio_track`` and
``audio_rendition`` are filed at the item's single active media assignment
(``"purpose": "media"``), with the template rendered once per output and the
output's ``media.*`` values. ``analysis-audio/1`` goes to Replicator's
content-addressed store and needs no assignment. Every refusal happens here,
synchronously, before anything is queued.

**Facts** (§6), correlated on ``command_id``:

- ``media_stored`` always closes the command. **The first success decides** the
  preservation's outputs, and it outranks a failure or an abandon.
- ``media_failed`` closes the command only when ``terminal``, and fails the
  preservation only when it came from the preservation's latest command: a
  late failure from a command already re-issued says nothing about the re-issue.
- An unknown ``command_id`` raises ``UnknownCommandError``, which the consumer
  acks and drops.

**The reaper** (``reap_open_media``) abandons a command still open past
``DEFAULT_REAP_HORIZON`` (24 h: past Replicator's restart (~8 h) and transient
(~12 h) cases and broker's 21 h 10 m pending-entry age, so broker warns first). When
the switch is on, it re-issues the command once under a fresh ``command_id``
(``MAX_MEDIA_REISSUES``), as capture's reaper does. Re-issue is safe here,
unlike replication's, because every output is content-addressed
(``<stem>-<sha256>.<ext>``, ``blobs/<sha256>.bin``), so a rerun never overwrites
anything. It doesn't re-issue earlier, when a later command answers first:
Replicator reclaims a crashed command only after 4 h 10 m idle, so the earlier
one may still be owed.

**A suspended host sends nothing** (archiver#697). Replicator has no notion of
suspension, and yt-dlp's requests are unpaced, so the issuer decides when it
issues (#693 R2). The host is the source's ``domain_name``, its Domain row judged
by ``domain_suspended``, the predicate ``info.registry`` resolves
``active=false`` with. A request on a paused or archived host is refused
``domain_suspended`` (one a stored or open preservation already covers is still
answered: that sends nothing). ``dispatch`` holds a queued row whose host was
suspended after it queued, without blocking the rows behind it, and sends it once
the host resumes (on the next request, fact or reaper sweep). The reaper returns
a preservation whose command it abandons on a suspended host to ``queued``
instead of re-issuing it.

**A caller's ``kind`` is checked against what came back** (archiver#699). The
caller asserts ``kind`` and Archiver files ``full`` under the stem it names, but
Replicator never receives it: it reads the bytes. ``kind_contradiction`` reads the
stored outputs for evidence against it: ``full`` stored with a ``video/*`` or
``audio/*`` type of the other kind, or ``audio_track`` closed ``not_applicable``,
``source_is_audio`` under ``video``. ``fetched`` is not evidence: one video
preservation fetches an mp3 beside its mp4. The file is already written, so this
flags and never refuses: ``apply_media_stored`` logs it at WARNING and every reader
shows it (``PreservationView.kind_mismatch``). Derived on read, so a row stored
before this check is judged too.

**Kept originals** (archiver#700, option D). Every command that files a kept
output sets ``keep_originals``: Replicator also keeps each one in its permanent
store, at the bucket's default class, and reports it as that output's
``kept_uri``, recorded as reported, whatever the output's ``status``. Retention is
the issuer's policy (#693 R1), so it is decided here, not by Replicator. A
Replicator without the field decodes it away and reports no ``kept_uri``: no flag
day. A stored preservation with no kept copies still covers a repeat; its copies
come from a server-side backfill, never a re-download.

**Never capped.** ``content.media`` is a command stream, so it stays out of the
publisher's ``trim_topics`` (broker#185: never XTRIMmed).

Nothing here commits: the caller owns the transaction, so a command row and its
outbox row land together.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import NamedTuple, Protocol

from co_core.pure.adapters.bus.streams import CONTENT_MEDIA
from co_core.pure.models.changes import (
    ContentMediaCommandEmit,
    MediaFailedEvent,
    MediaOutputResult,
    MediaStoredEvent,
)
from pydantic import ValidationError
from sqlalchemy import Select, delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.logging import get_logger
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
from src.core.power_map.snapshots import load_org_values
from src.core.replication.destination import (
    MEDIA_KINDS,
    MediaVars,
    example_occasion,
    render_destination,
)
from src.core.replication.errors import ReplicationRenderError
from src.core.replication.template import PURPOSE_MEDIA, document_purpose
from src.core.services.registry_announcement import domain_suspended
from src.core.services.replication_writeback import UnknownCommandError

logger = get_logger(__name__)

MEDIA_TOPIC = CONTENT_MEDIA

ISSUANCE_ENV = "ARCHIVER_MEDIA_ISSUANCE"
"""Set only in ``deploy/archiver.service``; never in an env file."""
MAX_IN_FLIGHT_ENV = "ARCHIVER_MEDIA_MAX_IN_FLIGHT"
REAP_HORIZON_ENV = "ARCHIVER_MEDIA_REAP_HORIZON"

DEFAULT_MAX_IN_FLIGHT = 2
DEFAULT_REAP_HORIZON = timedelta(hours=24)
MAX_MEDIA_REISSUES = 1
"""Re-issues of one silent command: two commands at most, each given the horizon."""

_TRUTHY = frozenset({"1", "true", "yes", "on"})

OUTPUT_FULL = "full"
OUTPUT_AUDIO_TRACK = "audio_track"
OUTPUT_AUDIO_RENDITION = "audio_rendition"
OUTPUT_ANALYSIS = "analysis-audio/1"
OUTPUTS = (OUTPUT_FULL, OUTPUT_AUDIO_TRACK, OUTPUT_AUDIO_RENDITION, OUTPUT_ANALYSIS)
KEPT_OUTPUTS = frozenset({OUTPUT_FULL, OUTPUT_AUDIO_TRACK, OUTPUT_AUDIO_RENDITION})
"""The outputs filed at the media assignment; ``analysis-audio/1`` is not."""

STATE_QUEUED = "queued"
STATE_REQUESTED = "requested"
STATE_STORED = "stored"
STATE_FAILED = "failed"
STATE_ABANDONED = "abandoned"
OPEN_STATES = frozenset({STATE_QUEUED, STATE_REQUESTED})

OUTPUT_STATUSES = frozenset({"stored", "failed", "not_applicable"})
_COVERING_STATUSES = frozenset({"stored", "not_applicable"})

REASON_NO_FACT = "no_fact_before_horizon"
"""The reaper's local reason, capture's and replication's token for the same thing."""
REASON_SOURCE_IS_AUDIO = "source_is_audio"
"""Replicator's ``not_applicable`` reason for ``audio_track`` on an audio-only source."""

# pg_advisory_xact_lock's key for every media write that reads the in-flight
# count or the queue. One key: the traffic is a backfill's, not a hot path.
_LOCK_KEY = 662_000_001


class ReapResult(NamedTuple):
    """One reaper pass: commands abandoned, and how many of those were re-issued."""

    abandoned: int
    reissued: int


class MediaRequestError(ValueError):
    """A request Archiver refuses before anything is queued. ``code`` is the API's."""

    code = "invalid_request"


class InvalidOutputs(MediaRequestError):
    """``outputs`` is empty, repeats one, or names one off the vocabulary."""

    code = "invalid_outputs"


class InvalidKind(MediaRequestError):
    """``kind`` is neither ``video`` nor ``audio``."""

    code = "invalid_kind"


class KindRequired(MediaRequestError):
    """``full`` is filed under the item's kind (§4), which the request must name."""

    code = "kind_required"


class NoSource(MediaRequestError):
    """No source was named and the item has no active binding."""

    code = "no_source"


class SourceNotBound(MediaRequestError):
    """The named source has never been bound to this item."""

    code = "source_not_bound"


class NoMediaAssignment(MediaRequestError):
    """A kept output was asked for, but the item has no active media assignment."""

    code = "no_media_assignment"


class AmbiguousMediaAssignment(MediaRequestError):
    """The item has more than one active media assignment."""

    code = "ambiguous_media_assignment"


class Unrenderable(MediaRequestError):
    """A kept output's stem won't render from the item's bag."""

    code = "unrenderable"


class DomainSuspended(MediaRequestError):
    """The source's host is paused or archived (archiver#697): nothing is sent there."""

    code = "domain_suspended"


class InvalidCommand(MediaRequestError):
    """The command co-core's Emit would refuse: the alias rule, the provider."""

    code = "invalid_destination"


def issuance_enabled(environ: Mapping[str, str] = os.environ) -> bool:
    """Whether ``content.media`` may be sent. Read per call, so a test flips it."""
    return (environ.get(ISSUANCE_ENV) or "").strip().lower() in _TRUTHY


def max_in_flight(environ: Mapping[str, str] = os.environ) -> int:
    """``ARCHIVER_MEDIA_MAX_IN_FLIGHT``, parsed defensively: a typo keeps the default.

    Below 1 is a typo too: zero would stop issuance, which is the switch's job.
    """
    raw = (environ.get(MAX_IN_FLIGHT_ENV) or "").strip()
    if not raw:
        return DEFAULT_MAX_IN_FLIGHT
    try:
        value = int(raw)
    except ValueError:
        value = 0
    if value < 1:
        logger.warning(
            "Ignoring an unusable media in-flight limit; using the default",
            extra={"value": raw, "default": DEFAULT_MAX_IN_FLIGHT},
        )
        return DEFAULT_MAX_IN_FLIGHT
    return value


def media_vars_for(output: str, kind: str | None) -> MediaVars:
    """The output's ``media.*`` values (#410 §4's table)."""
    if output == OUTPUT_FULL:
        if kind is None:
            raise KindRequired("full is filed under the item's kind: name kind (video or audio)")
        return MediaVars(kind=kind, label=kind)
    if output == OUTPUT_AUDIO_TRACK:
        return MediaVars(kind="video", label="audio")
    if output == OUTPUT_AUDIO_RENDITION:
        return MediaVars(kind="audio", label="audio")
    raise InvalidOutputs(f"{output!r} is not filed at a destination")


# --- the request ---


async def request_preservation(
    session: AsyncSession,
    info_item_id: ULID,
    *,
    outputs: Sequence[str],
    kind: str | None = None,
    info_source_id: ULID | None = None,
    refresh: bool = False,
    environ: Mapping[str, str] = os.environ,
) -> tuple[MediaPreservation, bool]:
    """Record a preservation and send it if a slot is free. Caller commits.

    Returns ``(preservation, created)``. ``created`` is ``False`` when an existing
    preservation covers the request and is returned instead (see
    :func:`_covering`). A paused or archived item preserves like any other:
    ``watch_active`` stops Watcher's schedule, not this.

    Raises:
        LookupError: no such item.
        MediaRequestError: a subclass naming the refusal; nothing is written.
            ``DomainSuspended`` when the source's host is paused or archived,
            unless a covering preservation answers.
    """
    _check_request(outputs, kind)
    await _lock(session)
    item = await session.get(InfoItem, info_item_id)
    if item is None:
        raise LookupError(f"no InfoItem {info_item_id}")
    source = await _resolve_source(session, item, info_source_id)

    existing = await _covering(session, item, source, outputs, kind, refresh=refresh)
    if existing is not None:
        return existing, False
    host = await _suspended_host(session, source)
    if host is not None:
        raise DomainSuspended(
            f"{host} is paused or archived: resume the domain to preserve media from it"
        )

    destination, assignment_id = await _destination(session, item, outputs, kind)
    emit = _emit(
        command_id=str(ULID()),
        url=source.url,
        info_source_id=source.info_source_id,
        outputs=outputs,
        destination=destination,
    )
    preservation = MediaPreservation(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=list(outputs),
        kind=kind,
        info_item_rep_spec_id=assignment_id,
        destination=_destination_as_sent(emit),
        refresh=refresh,
        created_at=datetime.now(UTC),
        state=STATE_QUEUED,
    )
    session.add(preservation)
    await session.flush()
    logger.info(
        "Media preservation requested",
        extra={
            "preservation_id": str(preservation.preservation_id),
            "info_item_id": str(item.info_item_id),
            "info_source_id": str(source.info_source_id),
            "outputs": list(outputs),
            "refresh": refresh,
        },
    )
    await dispatch(session, environ=environ)
    return preservation, True


def _check_request(outputs: Sequence[str], kind: str | None) -> None:
    if not outputs:
        raise InvalidOutputs("outputs must name at least one output")
    unknown = [o for o in outputs if o not in OUTPUTS]
    if unknown:
        raise InvalidOutputs(f"unknown outputs {unknown}; the outputs are {list(OUTPUTS)}")
    if len(set(outputs)) != len(outputs):
        raise InvalidOutputs("outputs must not repeat an output")
    if kind is not None and kind not in MEDIA_KINDS:
        raise InvalidKind(f"kind must be one of {sorted(MEDIA_KINDS)}, got {kind!r}")
    if OUTPUT_FULL in outputs and kind is None:
        raise KindRequired("full is filed under the item's kind: name kind (video or audio)")


async def _resolve_source(
    session: AsyncSession, item: InfoItem, info_source_id: ULID | None
) -> InfoSource:
    """The named source, if the item has ever bound it, else the active binding's."""
    binding = select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
    if info_source_id is None:
        row = (
            await session.execute(binding.where(InfoItemSource.deactivated_at.is_(None)))
        ).scalar_one_or_none()
        if row is None:
            raise NoSource(f"InfoItem {item.info_item_id} has no active source binding")
        info_source_id = row.info_source_id
    else:
        bound = (
            await session.execute(
                binding.where(InfoItemSource.info_source_id == info_source_id).limit(1)
            )
        ).scalar_one_or_none()
        if bound is None:
            raise SourceNotBound(
                f"InfoSource {info_source_id} has never been bound to InfoItem {item.info_item_id}"
            )
    source = await session.get(InfoSource, info_source_id)
    if source is None:  # unreachable: a binding's foreign key holds it
        raise SourceNotBound(f"no InfoSource {info_source_id}")
    return source


async def _covering(
    session: AsyncSession,
    item: InfoItem,
    source: InfoSource,
    outputs: Sequence[str],
    kind: str | None,
    *,
    refresh: bool,
) -> MediaPreservation | None:
    """An existing preservation that already answers this request, or ``None``.

    Same item and source, every requested output among its own, and the same
    ``kind`` when ``full`` is asked (its stem depends on it). One that is still
    open is returned even on ``refresh``: it is fetching anyway. A closed one
    covers only when each requested output came back ``stored`` or
    ``not_applicable``, and never on ``refresh``.
    """
    candidates = (
        await session.execute(
            select(MediaPreservation)
            .where(
                MediaPreservation.info_item_id == item.info_item_id,
                MediaPreservation.info_source_id == source.info_source_id,
            )
            .order_by(MediaPreservation.created_at.desc(), MediaPreservation.preservation_id.desc())
        )
    ).scalars()
    wanted = set(outputs)
    for candidate in candidates:
        if not wanted <= set(candidate.outputs):
            continue
        if OUTPUT_FULL in wanted and candidate.kind != kind:
            continue
        if candidate.state in OPEN_STATES:
            return candidate
        if refresh or candidate.state != STATE_STORED:
            continue
        statuses = await output_statuses(session, candidate)
        if all(statuses.get(o) in _COVERING_STATUSES for o in wanted):
            return candidate
    return None


class PreservationView(NamedTuple):
    """A preservation with its reported outputs (by name) and its latest command.

    ``held_by`` names the suspended host a ``queued`` row waits on (#697), else ``None``.
    """

    preservation: MediaPreservation
    outputs: dict[str, MediaOutput]
    latest: MediaCommand | None
    held_by: str | None = None

    @property
    def kind_mismatch(self) -> str | None:
        """How the stored outputs contradict the caller's ``kind`` (#699), else ``None``."""
        return kind_contradiction(self.preservation.kind, self.outputs)


class _Reported(Protocol):
    """What ``kind_contradiction`` reads of an output: a row, or a fact's entry."""

    status: str | None
    reason: str | None
    media_type: str | None


_KIND_TYPES = frozenset({"video", "audio"})


def kind_contradiction(kind: str | None, outputs: Mapping[str, _Reported]) -> str | None:
    """Name the evidence in ``outputs`` against the caller's ``kind``, or ``None``.

    Two signs, each a fact about the bytes: ``full`` stored with a ``video/*`` or
    ``audio/*`` type of the other kind, and ``audio_track`` closed
    ``not_applicable``/``source_is_audio`` under ``video``. Anything else (no
    ``kind``, ``full`` not stored or typed outside the two) is no evidence.
    """
    if kind is None:
        return None
    found = []
    full = outputs.get(OUTPUT_FULL)
    if full is not None and full.status == "stored" and full.media_type:
        family = full.media_type.split("/", 1)[0]
        if family in _KIND_TYPES and family != kind:
            found.append(f"full was stored as {full.media_type}")
    track = outputs.get(OUTPUT_AUDIO_TRACK)
    if (
        kind == "video"
        and track is not None
        and (track.status, track.reason) == ("not_applicable", REASON_SOURCE_IS_AUDIO)
    ):
        found.append(f"audio_track was not applicable ({REASON_SOURCE_IS_AUDIO})")
    if not found:
        return None
    return f"asked as {kind}, but " + "; ".join(found)


async def view(session: AsyncSession, preservation: MediaPreservation) -> PreservationView:
    """What a reader is shown of ``preservation``: its outputs and latest command."""
    rows = await session.execute(
        select(MediaOutput).where(MediaOutput.preservation_id == preservation.preservation_id)
    )
    latest = (await session.execute(_latest_query(preservation))).scalar_one_or_none()
    held_by = None
    if preservation.state == STATE_QUEUED:
        domain = await _host_of(session, preservation.info_source_id)
        held_by = domain.name if domain_suspended(domain) else None
    return PreservationView(preservation, {o.output: o for o in rows.scalars()}, latest, held_by)


async def item_views(
    session: AsyncSession, info_item_id: ULID, *, limit: int
) -> tuple[list[PreservationView], int]:
    """The item's newest ``limit`` preservations as ``view`` shows each, and how many it has.

    The dashboard's read (archiver#687): three queries for the page, not two
    per row. The latest command is ``_latest_query``'s, in its order.
    """
    total = (
        await session.execute(
            select(func.count())
            .select_from(MediaPreservation)
            .where(MediaPreservation.info_item_id == info_item_id)
        )
    ).scalar_one()
    preservations = list(
        (
            await session.execute(
                select(MediaPreservation)
                .where(MediaPreservation.info_item_id == info_item_id)
                .order_by(
                    MediaPreservation.created_at.desc(), MediaPreservation.preservation_id.desc()
                )
                .limit(limit)
            )
        ).scalars()
    )
    ids = [p.preservation_id for p in preservations]
    if not ids:
        return [], total
    outputs: dict[ULID, dict[str, MediaOutput]] = {}
    for row in (
        await session.execute(select(MediaOutput).where(MediaOutput.preservation_id.in_(ids)))
    ).scalars():
        outputs.setdefault(row.preservation_id, {})[row.output] = row
    latest = {
        c.preservation_id: c
        for c in (
            await session.execute(
                select(MediaCommand)
                .where(MediaCommand.preservation_id.in_(ids))
                # DISTINCT ON keeps the first row per preservation_id: ``_latest_query``'s order.
                .order_by(
                    MediaCommand.preservation_id,
                    MediaCommand.attempt.desc(),
                    MediaCommand.issued_at.desc(),
                    MediaCommand.command_id.desc(),
                )
                .distinct(MediaCommand.preservation_id)
            )
        ).scalars()
    }
    held = await _held_hosts(session, [p for p in preservations if p.state == STATE_QUEUED])
    views = [
        PreservationView(
            p,
            outputs.get(p.preservation_id, {}),
            latest.get(p.preservation_id),
            held.get(p.preservation_id),
        )
        for p in preservations
    ]
    return views, total


async def _held_hosts(session: AsyncSession, queued: list[MediaPreservation]) -> dict[ULID, str]:
    """Each queued preservation on a suspended host, mapped to that host's name: one query."""
    if not queued:
        return {}
    rows = await session.execute(
        select(MediaPreservation.preservation_id, Domain.name)
        .join(InfoSource, InfoSource.info_source_id == MediaPreservation.info_source_id)
        .join(Domain, Domain.name == InfoSource.domain_name)
        .where(
            MediaPreservation.preservation_id.in_([p.preservation_id for p in queued]),
            _suspended_clause(),
        )
    )
    return {preservation_id: host for preservation_id, host in rows.all()}


async def find_preservation(
    session: AsyncSession, info_item_id: ULID, preservation_id: ULID
) -> MediaPreservation | None:
    """The item's preservation ``preservation_id``, or ``None`` (absent or another item's)."""
    preservation = await session.get(MediaPreservation, preservation_id)
    if preservation is None or preservation.info_item_id != info_item_id:
        return None
    return preservation


async def output_statuses(session: AsyncSession, preservation: MediaPreservation) -> dict:
    """``{output: status}`` for the outputs a fact has reported."""
    rows = await session.execute(
        select(MediaOutput.output, MediaOutput.status).where(
            MediaOutput.preservation_id == preservation.preservation_id
        )
    )
    return dict(rows.tuples().all())


async def _destination(
    session: AsyncSession, item: InfoItem, outputs: Sequence[str], kind: str | None
) -> tuple[dict | None, ULID | None]:
    """The command's destination for the kept outputs, and its assignment's id."""
    kept = [o for o in outputs if o in KEPT_OUTPUTS]
    if not kept:
        return None, None
    rows = (
        await session.execute(
            select(InfoItemRepSpec, RepSpec)
            .join(RepSpec, RepSpec.rep_spec_id == InfoItemRepSpec.rep_spec_id)
            .where(
                InfoItemRepSpec.info_item_id == item.info_item_id,
                InfoItemRepSpec.deactivated_at.is_(None),
            )
            .order_by(InfoItemRepSpec.id)
        )
    ).all()
    media = [(a, s) for a, s in rows if document_purpose(s.document) == PURPOSE_MEDIA]
    if not media:
        raise NoMediaAssignment(
            f"InfoItem {item.info_item_id} has no active media assignment for {kept}"
        )
    if len(media) > 1:
        raise AmbiguousMediaAssignment(
            f"InfoItem {item.info_item_id} has {len(media)} active media assignments: "
            + ", ".join(str(a.id) for a, _ in media)
        )
    assignment, spec = media[0]
    document = spec.document or {}
    org = await load_org_values(session, item)
    stems: dict[str, str] = {}
    for output in kept:
        try:
            stems[output] = render_destination(
                document.get("path_template", ""),
                rep_fields=item.rep_fields or {},
                occasion=example_occasion(),
                org=org,
                media=media_vars_for(output, kind),
            )
        except ReplicationRenderError as e:
            raise Unrenderable(f"{output}: {e}") from e
    return (
        {
            "provider": document.get("provider"),
            "credentials_alias": document.get("credentials_alias"),
            "stems": stems,
            "object_options": document.get("object_options") or None,
            "info_item_rep_spec_id": str(assignment.id),
        },
        assignment.id,
    )


def _emit(
    *,
    command_id: str,
    url: str,
    info_source_id: ULID,
    outputs: Sequence[str],
    destination: dict | None,
) -> ContentMediaCommandEmit:
    """The wire command, validated by co-core's Emit; a refusal is ``InvalidCommand``."""
    try:
        return ContentMediaCommandEmit(
            occurred_at=datetime.now(UTC),
            command_id=command_id,
            url=url,
            info_source_id=str(info_source_id),
            outputs=list(outputs),
            destination=destination,
            source_credentials_alias=None,
            # Option D (#700): every kept output's original also goes to the
            # permanent store, at the bucket's default class (STANDARD, #693).
            keep_originals=any(o in KEPT_OUTPUTS for o in outputs),
            kept_storage_class=None,
        )
    except ValidationError as e:
        raise InvalidCommand(f"the content.media command would be refused: {e}") from e


def _destination_as_sent(emit: ContentMediaCommandEmit) -> dict | None:
    return emit.model_dump(mode="json")["destination"]


# --- dispatch ---


async def dispatch(
    session: AsyncSession, *, environ: Mapping[str, str] = os.environ
) -> list[MediaCommand]:
    """Send the oldest queued preservations into free in-flight slots. Caller commits.

    Returns the commands sent; none while the switch is off.
    """
    if not issuance_enabled(environ):
        return []
    await _lock(session)
    slots = max_in_flight(environ) - await open_command_count(session)
    if slots <= 0:
        return []
    # A row on a suspended host is held where it is, not skipped past the limit:
    # filtered here, so it never takes a slot from the rows behind it (#697).
    queued = (
        await session.execute(
            select(MediaPreservation)
            .join(InfoSource, InfoSource.info_source_id == MediaPreservation.info_source_id)
            .outerjoin(Domain, Domain.name == InfoSource.domain_name)
            .where(MediaPreservation.state == STATE_QUEUED, ~_suspended_clause())
            .order_by(MediaPreservation.created_at, MediaPreservation.preservation_id)
            .limit(slots)
            .with_for_update(of=MediaPreservation, skip_locked=True)
        )
    ).scalars()
    sent = []
    for preservation in queued:
        command = await _contained_issue(session, preservation)
        if command is None:
            continue
        preservation.state = STATE_REQUESTED
        preservation.issued_at = command.issued_at
        sent.append(command)
    await session.flush()
    return sent


async def open_command_count(session: AsyncSession) -> int:
    """Commands sent and not yet answered: what ``dispatch`` holds under ``max_in_flight``."""
    return (
        await session.execute(
            select(func.count())
            .select_from(MediaCommand)
            .where(MediaCommand.state == STATE_REQUESTED, MediaCommand.closed_at.is_(None))
        )
    ).scalar_one()


async def _contained_issue(
    session: AsyncSession, preservation: MediaPreservation
) -> MediaCommand | None:
    """Issue one queued preservation in a savepoint; a refused one fails alone.

    ``dispatch`` runs inside every fact and every reaper sweep, so one row the
    Emit now refuses (a later co-core tightening, while the queue waited) must
    not roll back those writes or block the rows behind it (CR 1).
    """
    try:
        async with session.begin_nested():
            command = _issue(session, preservation)
            await session.flush()
    except InvalidCommand as e:
        logger.error(
            "Queued media preservation refused at issue; failing it",
            extra={"preservation_id": str(preservation.preservation_id), "error": str(e)},
        )
        preservation.reason = InvalidCommand.code
        preservation.detail = str(e)[:2000]
        _close_preservation(preservation, STATE_FAILED)
        return None
    return command


def _issue(
    session: AsyncSession,
    preservation: MediaPreservation,
    *,
    reissue_of: str | None = None,
    attempt: int = 1,
) -> MediaCommand:
    """Add one command row and its outbox row, from what the preservation recorded."""
    emit = _emit(
        command_id=str(ULID()),
        url=preservation.url,
        info_source_id=preservation.info_source_id,
        outputs=preservation.outputs,
        destination=preservation.destination,
    )
    command = MediaCommand(
        command_id=emit.command_id,
        preservation_id=preservation.preservation_id,
        reissue_of=reissue_of,
        attempt=attempt,
        issued_at=emit.occurred_at,
        state=STATE_REQUESTED,
    )
    session.add(command)
    session.add(ChangesOutboxRow(topic=MEDIA_TOPIC, payload=emit.model_dump(mode="json")))
    logger.info(
        "Media command issued",
        extra={
            "command_id": emit.command_id,
            "preservation_id": str(preservation.preservation_id),
            "reissue_of": reissue_of,
            "attempt": attempt,
        },
    )
    return command


# --- the facts ---


async def apply_media_stored(
    session: AsyncSession,
    fact: MediaStoredEvent,
    *,
    environ: Mapping[str, str] = os.environ,
) -> MediaPreservation:
    """Record ``media_stored``: it always closes the command. Does not commit.

    The first success decides the preservation's outputs. A success from a
    command already abandoned or failed still stores, since the media exists.

    Raises:
        UnknownCommandError: the registry never issued this command.
    """
    command = await _load(session, fact.command_id)
    preservation = await _preservation_of(session, command)
    if command.state == STATE_STORED:
        logger.info(
            "Redelivered media success; keeping the first",
            extra={"command_id": fact.command_id, "occurred_at": fact.occurred_at.isoformat()},
        )
        return preservation

    command.reason = None
    command.detail = None
    command.status_code = None
    _close(command, STATE_STORED, fact.occurred_at)
    if preservation.state == STATE_STORED:
        logger.info(
            "Media success for a preservation another command already stored; keeping the first",
            extra={
                "command_id": fact.command_id,
                "preservation_id": str(preservation.preservation_id),
                "stored_command_id": preservation.stored_command_id,
            },
        )
    else:
        await _write_outputs(session, preservation, command.command_id, fact.outputs)
        preservation.tools = dict(fact.tools)
        preservation.fetched = [f.model_dump(mode="json") for f in fact.fetched]
        preservation.stored_command_id = command.command_id
        preservation.reason = None
        preservation.detail = None
        _close_preservation(preservation, STATE_STORED)
        logger.info(
            "Media preserved",
            extra={
                "command_id": fact.command_id,
                "preservation_id": str(preservation.preservation_id),
                "outputs": {o.output: o.status for o in fact.outputs},
            },
        )
        _warn_on_kind(preservation, command.command_id, fact.outputs)
    await dispatch(session, environ=environ)
    return preservation


def _warn_on_kind(
    preservation: MediaPreservation, command_id: str, outputs: Sequence[MediaOutputResult]
) -> None:
    mismatch = kind_contradiction(preservation.kind, {o.output: o for o in outputs})
    if mismatch is None:
        return
    logger.warning(
        "Media kind contradicted by the stored bytes; filed under the asked kind's stem",
        extra={
            "command_id": command_id,
            "preservation_id": str(preservation.preservation_id),
            "kind": preservation.kind,
            "kind_mismatch": mismatch,
        },
    )


async def apply_media_failed(
    session: AsyncSession,
    fact: MediaFailedEvent,
    *,
    environ: Mapping[str, str] = os.environ,
) -> MediaPreservation:
    """Record ``media_failed``. It closes the command only when ``terminal``. Does not commit.

    It never overrides a success, and an older fact never overrides a newer one.
    A terminal failure fails the preservation only when it came from the
    preservation's latest command.

    Raises:
        UnknownCommandError: the registry never issued this command.
    """
    command = await _load(session, fact.command_id)
    preservation = await _preservation_of(session, command)
    if command.state == STATE_STORED:
        logger.warning(
            "Ignoring a failure fact for an already-stored media command",
            extra={"command_id": fact.command_id, "reason": fact.reason},
        )
        return preservation
    if not fact.terminal and command.state != STATE_REQUESTED:
        logger.info(
            "Ignoring a non-terminal media fact for a closed command",
            extra={"command_id": fact.command_id, "state": command.state},
        )
        return preservation
    if command.last_fact_at is not None and fact.occurred_at < command.last_fact_at:
        logger.info(
            "Ignoring a media fact older than one already applied",
            extra={"command_id": fact.command_id, "occurred_at": fact.occurred_at.isoformat()},
        )
        return preservation

    command.reason = fact.reason
    command.detail = fact.detail
    command.status_code = fact.status_code
    command.attempts = fact.attempts
    command.terminal = fact.terminal
    command.last_fact_at = fact.occurred_at
    logger.log(
        logging.WARNING if fact.terminal else logging.INFO,
        "Media command failed" if fact.terminal else "Media attempt failed; still retrying",
        extra={
            "command_id": fact.command_id,
            "preservation_id": str(preservation.preservation_id),
            "reason": fact.reason,
            "terminal": fact.terminal,
        },
    )
    if not fact.terminal:
        return preservation

    _close(command, STATE_FAILED, fact.occurred_at)
    latest = await _latest_command(session, preservation)
    if preservation.state != STATE_STORED and latest.command_id == command.command_id:
        preservation.reason = fact.reason
        preservation.detail = fact.detail
        if fact.outputs:
            await _write_outputs(session, preservation, command.command_id, fact.outputs)
        _close_preservation(preservation, STATE_FAILED)
    await dispatch(session, environ=environ)
    return preservation


async def _write_outputs(
    session: AsyncSession,
    preservation: MediaPreservation,
    command_id: str,
    outputs: Sequence[MediaOutputResult],
) -> None:
    """Replace the preservation's output rows with this fact's.

    The consumer class decodes an output co-core's Emit would refuse, so a
    repeat or an unknown status is logged and skipped here rather than reaching
    the table's constraints, where it would raise on every redelivery.
    """
    await session.execute(
        delete(MediaOutput).where(MediaOutput.preservation_id == preservation.preservation_id)
    )
    seen: set[str] = set()
    for result in outputs:
        if result.output in seen or result.status not in OUTPUT_STATUSES:
            logger.warning(
                "Skipping a malformed media output in a fact",
                extra={"command_id": command_id, "output": result.output, "status": result.status},
            )
            continue
        seen.add(result.output)
        session.add(
            MediaOutput(
                preservation_id=preservation.preservation_id,
                output=result.output,
                status=result.status,
                command_id=command_id,
                content_fingerprint=result.content_fingerprint,
                uri=result.uri,
                public_url=result.public_url,
                media_type=result.media_type,
                size_bytes=result.size_bytes,
                source_sha256=result.source_sha256,
                method=result.method,
                reason=result.reason,
                detail=result.detail,
                kept_uri=result.kept_uri,
            )
        )
    await session.flush()


# --- the reaper ---


async def reap_open_media(
    session: AsyncSession,
    *,
    horizon: timedelta = DEFAULT_REAP_HORIZON,
    environ: Mapping[str, str] = os.environ,
) -> ReapResult:
    """Abandon commands open past ``horizon``, re-issuing each within the cap.

    A preservation whose latest command is abandoned with no re-issue left
    closes ``abandoned``. Then the queue is dispatched into any freed slot. Does
    not commit.
    """
    cutoff = datetime.now(UTC) - horizon
    stale = list(
        (
            await session.execute(
                select(MediaCommand)
                .where(
                    MediaCommand.state == STATE_REQUESTED,
                    MediaCommand.closed_at.is_(None),
                    MediaCommand.issued_at <= cutoff,
                )
                .order_by(MediaCommand.issued_at, MediaCommand.command_id)
                # A row the consumer is writing is judged next tick on its
                # committed state (capture's CR 1).
                .with_for_update(skip_locked=True)
            )
        )
        .scalars()
        .all()
    )
    now = datetime.now(UTC)
    reissued = 0
    for command in stale:
        command.state = STATE_ABANDONED
        command.reason = REASON_NO_FACT
        command.closed_at = now
        logger.warning(
            "Media command produced no fact before the horizon; abandoning",
            extra={
                "command_id": command.command_id,
                "preservation_id": str(command.preservation_id),
                "issued_at": command.issued_at.isoformat(),
                "horizon_hours": horizon.total_seconds() / 3600,
                "attempt": command.attempt,
            },
        )
        await session.flush()
        preservation = await _preservation_of(session, command)
        if preservation.state != STATE_REQUESTED:
            continue
        if (await _latest_command(session, preservation)).command_id != command.command_id:
            continue
        if await _held_by_its_host(session, preservation):
            continue
        if await _contained_reissue(session, preservation, command, environ):
            reissued += 1
            continue
        preservation.reason = REASON_NO_FACT
        preservation.detail = None
        _close_preservation(preservation, STATE_ABANDONED)
    await session.flush()
    await dispatch(session, environ=environ)
    return ReapResult(abandoned=len(stale), reissued=reissued)


async def _contained_reissue(
    session: AsyncSession,
    preservation: MediaPreservation,
    command: MediaCommand,
    environ: Mapping[str, str],
) -> bool:
    """Re-issue ``command`` in a savepoint if it is owed one; a defect is logged."""
    if not issuance_enabled(environ) or command.attempt > MAX_MEDIA_REISSUES:
        return False
    try:
        async with session.begin_nested():
            _issue(
                session, preservation, reissue_of=command.command_id, attempt=command.attempt + 1
            )
            await session.flush()
    except Exception:  # noqa: BLE001 - any defect is logged; the abandon stands
        logger.exception(
            "Media re-issue failed; the preservation is abandoned",
            extra={"command_id": command.command_id},
        )
        return False
    return True


# --- helpers ---


def _suspended_clause():
    """``domain_suspended`` in SQL, over an outer-joined ``Domain`` (no row: not suspended)."""
    return Domain.name.is_not(None) & (Domain.archived_at.is_not(None) | ~Domain.is_active)


async def _host_of(session: AsyncSession, info_source_id: ULID) -> Domain | None:
    """The Domain row of a source's host, ``None`` when it has none."""
    return (
        await session.execute(
            select(Domain)
            .join(InfoSource, InfoSource.domain_name == Domain.name)
            .where(InfoSource.info_source_id == info_source_id)
        )
    ).scalar_one_or_none()


async def _suspended_host(session: AsyncSession, source: InfoSource) -> str | None:
    """The source's host name when ``domain_suspended`` holds for it, else ``None``."""
    domain = await _host_of(session, source.info_source_id)
    return domain.name if domain_suspended(domain) else None


async def _held_by_its_host(session: AsyncSession, preservation: MediaPreservation) -> bool:
    """Return ``preservation`` to the queue instead of re-issuing on a suspended host (#697)."""
    domain = await _host_of(session, preservation.info_source_id)
    if not domain_suspended(domain):
        return False
    preservation.state = STATE_QUEUED
    logger.info(
        "Media re-issue held: the host is suspended; the preservation is queued again",
        extra={"preservation_id": str(preservation.preservation_id), "host": domain.name},
    )
    return True


async def _lock(session: AsyncSession) -> None:
    """Serialize media writes that read the in-flight count or the queue."""
    await session.execute(select(func.pg_advisory_xact_lock(_LOCK_KEY)))


async def _load(session: AsyncSession, command_id: str) -> MediaCommand:
    command = await session.get(MediaCommand, command_id)
    if command is None:
        raise UnknownCommandError(command_id)
    return command


async def _preservation_of(session: AsyncSession, command: MediaCommand) -> MediaPreservation:
    preservation = await session.get(MediaPreservation, command.preservation_id)
    if preservation is None:  # unreachable: the foreign key cascades
        raise UnknownCommandError(command.command_id)
    return preservation


async def _latest_command(session: AsyncSession, preservation: MediaPreservation) -> MediaCommand:
    return (await session.execute(_latest_query(preservation))).scalar_one()


def _latest_query(preservation: MediaPreservation) -> Select:
    return (
        select(MediaCommand)
        .where(MediaCommand.preservation_id == preservation.preservation_id)
        .order_by(
            MediaCommand.attempt.desc(),
            MediaCommand.issued_at.desc(),
            MediaCommand.command_id.desc(),
        )
        .limit(1)
    )


def _close(command: MediaCommand, state: str, occurred_at: datetime) -> None:
    command.state = state
    command.terminal = True
    if command.last_fact_at is None or occurred_at > command.last_fact_at:
        command.last_fact_at = occurred_at
    if command.closed_at is None:
        command.closed_at = datetime.now(UTC)


def _close_preservation(preservation: MediaPreservation, state: str) -> None:
    """Close into ``state``; ``closed_at`` dates the state it now holds (CR 4)."""
    if preservation.closed_at is None or preservation.state != state:
        preservation.closed_at = datetime.now(UTC)
    preservation.state = state
