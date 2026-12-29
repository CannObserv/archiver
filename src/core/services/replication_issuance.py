"""Issue ``content.replicate`` for a newly-recorded revision (archiver#169).

Step 5 of the decoupling epic (#137): Archiver becomes the replication issuer.
On a genuinely new SourceRevision, every *active* ``info_item_rep_specs``
assignment reachable from that revision gets one command — never one command
carrying a list, because a ``command_id`` identifies an occasion and N provider
writes fail, retry and complete independently (MUST-1).

**Transactional, through the existing outbox.** The command row and the outbox
row are added to the caller's session alongside the revision insert, so
"revision recorded" and "replication requested" cannot diverge. Archiver already
owns the producer-side guarantee the issuer contract asks for; publishing from
the consumer's hot path would throw it away.

**Nothing here fetches, extracts, or opens a blob.** ``blob_uri`` is passed
through; Replicator reads the bytes. The registry stays the registry.

**Every refusal is recorded.** A skipped assignment writes a row with
``state="skipped"`` and a local reason, because the alternative — a log line —
renders in the dashboard as "not replicated yet" forever (archiver#171). The
skip vocabulary is *local* and deliberately distinct from Replicator's failure
tokens: these are conditions Archiver decided about before publishing, and
naming them ``blob_expired`` would blur who observed what.
"""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from co_core.pure.adapters.bus.streams import CONTENT_REPLICATE
from co_core.pure.models.changes import ContentReplicateCommandEmit
from pydantic import ValidationError
from sqlalchemy import case, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.logging import get_logger
from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    PmOrganization,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.power_map.snapshots import org_values
from src.core.rep_fields import OrgValues
from src.core.replication.destination import (
    RenderOccasion,
    example_occasion,
    find_collisions,
    render_destination,
)
from src.core.replication.errors import ReplicationRenderError
from src.core.replication.permanent_store import permanent_blob_uri
from src.core.replication.template import PURPOSE_MEDIA, document_purpose
from src.core.services.fetch_discontinuity import Actor
from src.core.services.revision_order import newest_first

logger = get_logger(__name__)

CONTENT_REPLICATE_TOPIC = CONTENT_REPLICATE

STATE_REQUESTED = "requested"
STATE_COMPLETE = "complete"
STATE_SKIPPED = "skipped"

# Which existing command answers a repeated ask instead of a new one, first
# preferred (archiver#748). Only ever one for the same revision *and* the same
# rendered destination. The dashboard passes none: a click always issues.
ANSWERED_BY_STORED_OR_OPEN = (STATE_COMPLETE, STATE_REQUESTED)
ANSWERED_BY_OPEN = (STATE_REQUESTED,)

# What started an occasion (archiver#653), stamped on every row it writes, skips
# included. ``ck_replication_commands_trigger`` holds the same two values; NULL
# is a row from before #653, never written by issuance.
TRIGGER_REVISION = "revision"
TRIGGER_MANUAL = "manual"

# Local skip reasons — what Archiver decided *before* publishing. Distinct from
# ``ReplicationFailedEvent.reason``, which is Replicator's vocabulary for what it
# observed after receiving a command.
SKIP_BLOB_ABSENT = "blob_absent"
SKIP_BLOB_EXPIRED = "blob_expired_locally"
SKIP_UNRENDERABLE = "unrenderable"
SKIP_DESTINATION_COLLISION = "destination_collision"
SKIP_UNSUPPORTED_COMMAND = "unsupported_command"

# The consumer holds bytes and nothing else — its blob store discards the media
# type it was handed — so an omitted value writes application/octet-stream into a
# permanent store. Where the registry has no stored value, saying so explicitly
# is the honest substitution; the fetch side already makes it for an origin that
# sent no header.
DEFAULT_MEDIA_TYPE = "application/octet-stream"


class ManualIssuanceError(Exception):
    """A manual re-issue could not even be *attempted* (archiver#171).

    Distinct from a skip on purpose. A skip is an occasion the registry
    considered and declined, and it leaves a row; these are conditions under
    which there is no occasion to consider — no live assignment, no bound source,
    no content. Writing a skip row for them would invent an occasion that never
    existed.
    """

    def __init__(self, assignment_id, message: str) -> None:
        self.assignment_id = assignment_id
        super().__init__(message)


class AssignmentNotActiveError(ManualIssuanceError):
    """The assignment has been deactivated."""

    def __init__(self, assignment_id) -> None:
        super().__init__(assignment_id, f"assignment {assignment_id} is not active")


class NoActiveSourceError(ManualIssuanceError):
    """The InfoItem has no active InfoSource binding to replicate from."""

    def __init__(self, assignment_id) -> None:
        super().__init__(assignment_id, f"assignment {assignment_id} has no active source binding")


class MediaAssignmentError(ManualIssuanceError):
    """The assignment's RepSpec is a media one: it is preserved, never replicated.

    Its template renders one stem per preserved output and names no
    ``source_revision.*`` value (archiver#662, #410 §4), so there is no revision
    occasion to render. Preservation goes through ``media_preservation``.
    """

    def __init__(self, assignment_id) -> None:
        super().__init__(
            assignment_id, f"assignment {assignment_id} is a media assignment, not a replication"
        )


class NoRevisionError(ManualIssuanceError):
    """The bound source has never been captured, so there are no bytes to copy."""

    def __init__(self, assignment_id) -> None:
        super().__init__(assignment_id, f"assignment {assignment_id} has no revision to replicate")


class AssignmentUnreachableError(ManualIssuanceError):
    """The assignment is not in the collision domain its own revision produced.

    Defensive: every join in ``_active_targets`` is guaranteed by the lookups
    ``issue_for_assignment`` already made, so there is no path here today. It is
    raised rather than returning ``None`` because ``None`` is what a *recorded
    skip* returns, and the two mean opposite things — a skip is an occasion the
    registry considered and declined, this is nothing happening and nothing being
    written. Collapsing them lets the dashboard re-render an older ``complete``
    occasion and read as success (archiver#171 CR #31).
    """

    def __init__(self, assignment_id) -> None:
        super().__init__(
            assignment_id,
            f"assignment {assignment_id} is absent from its own revision's active targets",
        )


# The refusal vocabulary, beside the exceptions it keys on. It lived in the
# dashboard route until archiver#171 CR #34: a service owns its vocabulary end to
# end — the skip reasons above are constants here, not strings at the call site —
# and splitting it across two modules is what let a subclass be added without a
# matching entry (CR #28). ``manual_issuance_refusal`` falls back rather than
# raising KeyError, so an unregistered subclass still surfaces as the 422 it is.
MANUAL_ISSUANCE_REFUSALS: dict[type[ManualIssuanceError], tuple[str, str]] = {
    AssignmentNotActiveError: ("not_active", "This assignment is not active"),
    MediaAssignmentError: (
        "media_assignment",
        "This is a media assignment: it files preserved media, and replicates no revision",
    ),
    NoActiveSourceError: (
        "no_active_source",
        "This Information Item has no active source binding to replicate from",
    ),
    NoRevisionError: (
        "no_revision",
        "The bound source has not been captured yet; there is nothing to replicate",
    ),
    AssignmentUnreachableError: (
        "assignment_unreachable",
        "This assignment could not be resolved against its own source; nothing was issued",
    ),
}

_GENERIC_REFUSAL = ("issuance_refused", "This replication could not be issued")


def manual_issuance_refusal(error: ManualIssuanceError) -> tuple[str, str]:
    """``(code, message)`` for a refusal. Never raises on an unregistered subclass."""
    return MANUAL_ISSUANCE_REFUSALS.get(type(error), _GENERIC_REFUSAL)


# A recorded skip, in words. The reason is the code: the row, the dashboard and
# the API's 422 all carry the same one (archiver#748).
SKIP_MESSAGES: dict[str, str] = {
    SKIP_BLOB_ABSENT: "No stored file is recorded for this version; there is nothing to copy",
    SKIP_BLOB_EXPIRED: "This version's stored file has expired; there is nothing left to copy",
    SKIP_UNRENDERABLE: "This assignment's path can't be rendered for this version",
    SKIP_DESTINATION_COLLISION: "Another active assignment renders the same path",
    SKIP_UNSUPPORTED_COMMAND: "This RepSpec doesn't make a command Replicator accepts",
}


def skip_refusal(reason: str) -> tuple[str, str]:
    """``(code, message)`` for a recorded skip. Never raises on an unknown reason."""
    return reason, SKIP_MESSAGES.get(reason, _GENERIC_REFUSAL[1])


@dataclass(frozen=True, slots=True)
class ManualIssuance:
    """What one manual ask came to: always exactly one command row.

    ``new`` is ``False`` when an existing command answered it and nothing was
    written. A new one is either on the wire (``issued``) or a recorded refusal
    (``skipped``).
    """

    command: ReplicationCommand
    new: bool = True

    @property
    def issued(self) -> ReplicationCommand | None:
        """The command this ask put on the wire, if it did."""
        return self.command if self.new and self.command.state == STATE_REQUESTED else None

    @property
    def skipped(self) -> ReplicationCommand | None:
        """The row recording why this ask issued nothing, if it was refused."""
        return self.command if self.new and self.command.state == STATE_SKIPPED else None

    @property
    def refusal(self) -> tuple[str, str] | None:
        """``(code, message)`` when ``skipped``: ``manual_issuance_refusal``'s shape."""
        return None if self.skipped is None else skip_refusal(self.skipped.reason)


@dataclass(frozen=True, slots=True)
class _Origin:
    """What started an occasion (archiver#653): one value for all of its rows."""

    trigger: str
    requested_by: ULID | None = None
    """The clicking operator, or the calling key's owner; only on ``TRIGGER_MANUAL``."""
    requested_by_key: ULID | None = None
    """The API key that called (archiver#748); only on ``TRIGGER_MANUAL``."""


@dataclass(frozen=True, slots=True)
class _Target:
    """One active assignment, with everything a command needs."""

    assignment: InfoItemRepSpec
    document: dict
    rep_fields: dict
    org: OrgValues | None
    """The item's linked Power Map org, from the local snapshot (archiver#304).

    Never fetched from Power Map: replication renders only what archiver holds.
    """


async def issue_for_revision(
    session: AsyncSession, revision: SourceRevision
) -> list[ReplicationCommand]:
    """Mint and enqueue one command per active assignment. Returns the published ones.

    Skipped assignments are persisted too (``state="skipped"``) but are not in
    the return value — the caller's interest is what went on the wire.

    Does not commit: rows are added to ``session`` so they land in the caller's
    transaction alongside the revision.

    **Content that changes back issues nothing**, by decision (archiver#725). A
    destination assigned when the revision was first captured holds it already, at a
    path that carries its id, as every template in use does. One assigned later, or
    whose copy was skipped, waits for Replicate now. A template with a fixed "latest"
    path would keep the version in between, and would reopen this.
    """
    targets = await _active_targets(session, revision)
    if not targets:
        logger.debug(
            "Revision has no active RepSpec assignments; nothing to replicate",
            extra={"source_revision_id": str(revision.source_revision_id)},
        )
        return []
    rows = _issue_targets(
        session,
        revision,
        targets,
        requested={t.assignment.id for t in targets},
        origin=_Origin(TRIGGER_REVISION),
    )
    return [row for row in rows if row.state == STATE_REQUESTED]


async def issue_for_assignment(
    session: AsyncSession,
    assignment: InfoItemRepSpec,
    *,
    actor: Actor,
    answered_by: Sequence[str] = (),
) -> ManualIssuance:
    """Issue one occasion for *assignment* against its item's latest revision.

    The way out of a real gap (archiver#171): a new assignment on *stable*
    content never replicates, because nothing issues until the next revision
    arrives and for a stable InfoItem that may be never. The one function behind
    the dashboard's Replicate now and the API's (archiver#748).

    Deliberately the **same pipeline** as the automatic path rather than a second
    one — blob guard, render, and the full collision domain. Narrowing the
    collision domain to the single requested assignment would let the manual
    button publish exactly what the automatic path refuses.

    A refused occasion comes back as ``skipped``: its row is persisted, so the
    refusal is something the dashboard can render rather than a log line.
    Does not commit, a skip included: the caller does, before it raises.

    Every row the occasion writes, a skip included, records ``trigger='manual'``
    and the *actor*'s ids, keyword-only and required so a new caller has to say
    who asked (archiver#653).

    *answered_by* names the states of an existing command that answer in place of
    a new one: ``ANSWERED_BY_STORED_OR_OPEN``, or ``ANSWERED_BY_OPEN`` to copy
    again. An answer comes before a skip, since nothing has to be read or written.
    **A caller that passes it holds the assignment's row lock**
    (:func:`lock_assignment`), or two repeats at once would both issue.

    Raises:
        AssignmentNotActiveError: the assignment has been deactivated.
        MediaAssignmentError: the assignment's RepSpec is a media one.
        NoActiveSourceError: the InfoItem has no active InfoSource binding.
        NoRevisionError: the bound source has never been captured.
    """
    if assignment.deactivated_at is not None:
        raise AssignmentNotActiveError(assignment.id)
    spec = await session.get(RepSpec, assignment.rep_spec_id)
    if spec is not None and document_purpose(spec.document) == PURPOSE_MEDIA:
        raise MediaAssignmentError(assignment.id)

    binding = await _active_binding(session, assignment.info_item_id)
    if binding is None:
        raise NoActiveSourceError(assignment.id)

    revision = await latest_revision_for_source(session, binding.info_source_id)
    if revision is None:
        raise NoRevisionError(assignment.id)

    targets = await _active_targets(session, revision)
    if not any(target.assignment.id == assignment.id for target in targets):
        raise AssignmentUnreachableError(assignment.id)
    if answered_by:
        [target] = [t for t in targets if t.assignment.id == assignment.id]
        answer = await _answering_command(session, revision, target, answered_by)
        if answer is not None:
            return ManualIssuance(answer, new=False)
    # One requested target writes exactly one row, issued or skipped.
    [row] = _issue_targets(
        session,
        revision,
        targets,
        requested={assignment.id},
        origin=_Origin(TRIGGER_MANUAL, actor.user_id, actor.key_id),
    )
    outcome = ManualIssuance(row)
    logger.info(
        "Manual replication requested",
        extra={
            "info_item_rep_spec_id": str(assignment.id),
            "source_revision_id": str(revision.source_revision_id),
            "surface": actor.surface,
            "issued": outcome.issued is not None,
        },
    )
    return outcome


async def lock_assignment(
    session: AsyncSession, info_item_id: ULID, assignment_id: ULID
) -> InfoItemRepSpec | None:
    """The item's assignment, locked until the caller's transaction ends.

    ``None`` when there is none, or it is another item's. ``FOR NO KEY UPDATE``:
    it queues a repeated ask and a deactivation behind this one, and never blocks
    the foreign key check of a command being inserted for the assignment.
    """
    return (
        await session.execute(
            select(InfoItemRepSpec)
            .where(
                InfoItemRepSpec.id == assignment_id,
                InfoItemRepSpec.info_item_id == info_item_id,
            )
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()


async def _answering_command(
    session: AsyncSession, revision: SourceRevision, target: _Target, states: Sequence[str]
) -> ReplicationCommand | None:
    """The assignment's command for this revision at the path it renders to now.

    The path is compared because a ``rep_fields`` edit moves it, and the copy the
    caller wants is the one at the new path. The first of *states* wins, then the
    newest. ``None`` when nothing renders: issuance then records why.
    """
    try:
        destination = _render(target, occasion_for(revision))
    except ReplicationRenderError:
        return None
    preference = case(
        {state: rank for rank, state in enumerate(states)}, value=ReplicationCommand.state
    )
    return (
        await session.execute(
            select(ReplicationCommand)
            .where(
                ReplicationCommand.info_item_rep_spec_id == target.assignment.id,
                ReplicationCommand.source_revision_id == revision.source_revision_id,
                ReplicationCommand.destination == destination,
                ReplicationCommand.state.in_(states),
            )
            .order_by(
                preference,
                ReplicationCommand.issued_at.desc(),
                ReplicationCommand.command_id.desc(),
            )
            .limit(1)
        )
    ).scalar_one_or_none()


def _render(target: _Target, occasion: RenderOccasion) -> str:
    """Where *target* puts this occasion's copy. Raises ``ReplicationRenderError``."""
    return render_destination(
        target.document.get("path_template", ""),
        rep_fields=target.rep_fields,
        occasion=occasion,
        org=target.org,
    )


async def latest_revision_for_item(
    session: AsyncSession, info_item_id: ULID
) -> SourceRevision | None:
    """The revision ``issue_for_assignment`` would replicate for this item, or ``None``.

    The active binding's current revision. ``None`` covers both of the manual
    path's refusals - no active binding, nothing captured yet - because a
    caller previewing a path (the dashboard's spec picker, archiver#308) has
    the same answer for each: there is no revision to render against.
    """
    binding = await _active_binding(session, info_item_id)
    if binding is None:
        return None
    return await latest_revision_for_source(session, binding.info_source_id)


def occasion_for(revision: SourceRevision) -> RenderOccasion:
    """The render occasion one revision supplies: what issuance renders, and the previews show."""
    return RenderOccasion(
        source_revision_id=str(revision.source_revision_id),
        content_fingerprint=revision.content_fingerprint,
        captured_at=revision.captured_at,
        source_media_type=revision.source_media_type,
    )


async def preview_occasion(session: AsyncSession, info_item_id: ULID) -> RenderOccasion:
    """The occasion a "where this will write" preview renders against.

    The latest revision's, or ``example_occasion()`` when there is none. The
    picker (archiver#308) and the move 409 (archiver#333) both call this, so
    the two previews on one screen show one path for one bag and spec.
    """
    revision = await latest_revision_for_item(session, info_item_id)
    return occasion_for(revision) if revision is not None else example_occasion()


async def _active_binding(session: AsyncSession, info_item_id: ULID) -> InfoItemSource | None:
    return (
        await session.execute(
            select(InfoItemSource).where(
                InfoItemSource.info_item_id == info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalar_one_or_none()


async def latest_revision_for_source(
    session: AsyncSession, info_source_id: ULID
) -> SourceRevision | None:
    """A source's current revision: what a manual issue replicates for its binding.

    The one fetched last, not the one captured last (``revision_order``). Kept or
    not: a revision whose bytes are gone is refused and recorded, never passed over
    for an older one.

    Public for InfoItem detail's Destinations row warning (archiver#654, once
    #299's Persistence block), which says what *Replicate now* would read.
    """
    return (
        await session.execute(
            select(SourceRevision)
            .where(SourceRevision.info_source_id == info_source_id)
            .order_by(*newest_first(), SourceRevision.source_revision_id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


def _issue_targets(
    session: AsyncSession,
    revision: SourceRevision,
    targets: list[_Target],
    *,
    requested: set,
    origin: _Origin,
) -> list[ReplicationCommand]:
    """Run the issuance pipeline over *targets*, publishing only for *requested*.

    ``targets`` is the **collision domain** — every active assignment reachable
    from this revision — while ``requested`` is what the caller actually wants
    issued. They are the same set for the automatic path and differ only for a
    manual re-issue, which must still see a sibling's destination to know its own
    is ambiguous. Nothing outside ``requested`` is written, skips included: a
    sibling that cannot render is not this occasion's business.

    ``origin`` is stamped on every row written, published or skipped. Returns those
    rows, exactly one per requested target; ``state`` tells the two apart.
    """
    # Every caller guarantees a non-empty intersection: ``issue_for_revision``
    # passes every target's id, and ``issue_for_assignment`` raises
    # AssignmentUnreachableError first. A silent empty return here would be the
    # very ambiguity CR #31 removed one layer up, so there is none (CR #38).
    wanted = [t for t in targets if t.assignment.id in requested]

    blob_skip = blob_skip_reason(revision)
    if blob_skip is not None:
        rows = _record_skips(session, revision, wanted, blob_skip, origin=origin)
        logger.warning(
            "Revision cannot be replicated: %s",
            blob_skip,
            extra={
                "source_revision_id": str(revision.source_revision_id),
                "assignments": len(wanted),
            },
        )
        return rows

    occasion = occasion_for(revision)

    rows: list[ReplicationCommand] = []
    rendered: dict[str, str] = {}
    renderable: list[_Target] = []
    for target in targets:
        try:
            rendered[str(target.assignment.id)] = _render(target, occasion)
        except ReplicationRenderError as e:
            # Only a *requested* target gets a skip row, and only a requested
            # target gets a WARNING: a log line with no state behind it is the
            # thing the skip rows exist to eliminate, and on the manual path a
            # sibling's broken template would emit one on every click (CR #30).
            wanted_target = target.assignment.id in requested
            if wanted_target:
                rows += _record_skips(
                    session, revision, [target], SKIP_UNRENDERABLE, origin=origin, detail=str(e)
                )
            logger.log(
                logging.WARNING if wanted_target else logging.DEBUG,
                "Assignment cannot render a destination; skipping replication",
                extra={
                    "info_item_rep_spec_id": str(target.assignment.id),
                    "source_revision_id": str(revision.source_revision_id),
                    "error": str(e),
                },
            )
            continue
        renderable.append(target)

    # Publishing a colliding pair would return as destination_conflict, which
    # reports a conflict rather than the path-design error it is — and which of
    # two identical destinations is "the right one" is not a question this
    # service can answer. Only the colliding assignments are refused: they fail,
    # retry and complete independently, which is MUST-1's argument for one
    # command per assignment rather than one carrying a list (CR #11).
    collisions = find_collisions(rendered)
    colliding_keys = {key for keys in collisions.values() for key in keys}
    if collisions:
        rows += _record_skips(
            session,
            revision,
            [
                t
                for t in renderable
                if str(t.assignment.id) in colliding_keys and t.assignment.id in requested
            ],
            SKIP_DESTINATION_COLLISION,
            origin=origin,
            detail="; ".join(
                f"{destination!r} rendered by {', '.join(keys)}"
                for destination, keys in sorted(collisions.items())
            ),
        )
        logger.error(
            "Assignments render the same destination; skipping those assignments",
            extra={
                "source_revision_id": str(revision.source_revision_id),
                "collisions": {d: list(keys) for d, keys in collisions.items()},
            },
        )

    for target in renderable:
        if target.assignment.id not in requested or str(target.assignment.id) in colliding_keys:
            continue
        rows.append(
            _issue_one(
                session, revision, target, rendered[str(target.assignment.id)], origin=origin
            )
        )
    return rows


def _issue_one(
    session: AsyncSession,
    revision: SourceRevision,
    target: _Target,
    destination: str,
    *,
    origin: _Origin,
) -> ReplicationCommand:
    """Persist the mapping, then enqueue the emit. Returns the skip row on a refusal."""
    command_id = str(ULID())
    media_type = revision.source_media_type or DEFAULT_MEDIA_TYPE
    object_options = target.document.get("object_options") or None

    try:
        emit = ContentReplicateCommandEmit(
            occurred_at=datetime.now(UTC),
            command_id=command_id,
            blob_uri=_source_blob_uri(revision),
            media_type=media_type,
            provider=target.document.get("provider", ""),
            credentials_alias=target.document.get("credentials_alias", ""),
            destination=destination,
            object_options=object_options,
            info_item_rep_spec_id=str(target.assignment.id),
            source_revision_id=str(revision.source_revision_id),
            info_source_id=str(revision.info_source_id),
        )
    except ValidationError as e:
        # The Emit variant pins ``provider`` to a Literal and, since co-core 0.40
        # (cannobserv#495), refuses a ``credentials_alias`` off the
        # ``<provider>-<role>`` rule or naming another provider. Either fails here
        # rather than dead-lettering in the drain loop. Recorded as a skip: this
        # runs inside the content.revisions consumer's transaction, and one
        # unsupported RepSpec must not cost the revision.
        [skip] = _record_skips(
            session,
            revision,
            [target],
            SKIP_UNSUPPORTED_COMMAND,
            origin=origin,
            detail=str(e),
            destination=destination,
        )
        logger.error(
            "RepSpec does not produce a valid content.replicate command; skipping",
            extra={
                "info_item_rep_spec_id": str(target.assignment.id),
                "provider": target.document.get("provider"),
                "error": str(e),
            },
        )
        return skip

    command = ReplicationCommand(
        command_id=command_id,
        info_item_rep_spec_id=target.assignment.id,
        source_revision_id=revision.source_revision_id,
        info_source_id=revision.info_source_id,
        provider=emit.provider,
        credentials_alias=emit.credentials_alias,
        destination=destination,
        media_type=media_type,
        blob_uri=emit.blob_uri,
        object_options=object_options,
        state=STATE_REQUESTED,
        trigger=origin.trigger,
        requested_by=origin.requested_by,
        requested_by_key=origin.requested_by_key,
    )
    session.add(command)
    session.add(
        ChangesOutboxRow(topic=CONTENT_REPLICATE_TOPIC, payload=emit.model_dump(mode="json"))
    )
    return command


def is_persisted(revision: SourceRevision) -> bool:
    """Whether replication reads this revision from the permanent store (``_source_blob_uri``)."""
    return revision.persisted_at is not None and revision.blob_fingerprint is not None


def _source_blob_uri(revision: SourceRevision) -> str | None:
    """Where Replicator reads the bytes: the permanent store once persisted.

    A persisted revision's digest is frozen (decision 2), so the permanent URI
    names exactly the bytes that stand for it, even if ``content_cache_uri`` has
    since moved on (archiver#276 item 4).
    """
    if is_persisted(revision):
        return permanent_blob_uri(revision.blob_fingerprint)
    return revision.content_cache_uri


def blob_skip_reason(revision: SourceRevision, *, now: datetime | None = None) -> str | None:
    """Whether the bytes this command would copy are still there to copy.

    MUST-7 inverts for replication: the *issuer* schedules against the horizon,
    because the blob's TTL clock runs from last fetch reference rather than last
    read. Archiver cannot repair an expired blob — Watcher issues
    ``content.fetch`` and archiver#142 leaves no call to make — so an expired
    horizon is surfaced, not retried. A NULL horizon records that the expiry is
    unknown, which is not the same as knowing it has passed.

    A persisted revision is never skipped: the permanent store has no expiry, so
    Replicator accepts its URI with MUST-7 relaxed (replicate contract, step 5),
    and refuses ``blob_expired`` itself if the object were somehow absent.

    ``now`` defaults to the wall clock; the item page passes its own render
    instant (archiver#299).
    """
    if is_persisted(revision):
        return None
    if not revision.content_cache_uri:
        return SKIP_BLOB_ABSENT
    expires_at = revision.content_cache_expires_at
    if expires_at is not None and expires_at <= (now or datetime.now(UTC)):
        return SKIP_BLOB_EXPIRED
    return None


def _record_skips(
    session: AsyncSession,
    revision: SourceRevision,
    targets: Sequence[_Target],
    reason: str,
    *,
    origin: _Origin,
    detail: str | None = None,
    destination: str | None = None,
) -> list[ReplicationCommand]:
    """Write one terminal row per assignment that will not be published.

    A ``command_id`` is minted even though nothing goes on the wire: the id names
    the *occasion* the registry considered, which is what the dashboard renders
    and what a later manual re-issue is distinct from.
    """
    now = datetime.now(UTC)
    rows = [
        ReplicationCommand(
            command_id=str(ULID()),
            info_item_rep_spec_id=target.assignment.id,
            source_revision_id=revision.source_revision_id,
            info_source_id=revision.info_source_id,
            provider=target.document.get("provider", ""),
            credentials_alias=target.document.get("credentials_alias", ""),
            destination=destination,
            media_type=revision.source_media_type or DEFAULT_MEDIA_TYPE,
            blob_uri=_source_blob_uri(revision),
            object_options=target.document.get("object_options") or None,
            state=STATE_SKIPPED,
            trigger=origin.trigger,
            requested_by=origin.requested_by,
            requested_by_key=origin.requested_by_key,
            reason=reason,
            detail=detail,
            closed_at=now,
        )
        for target in targets
    ]
    session.add_all(rows)
    return rows


async def _active_targets(session: AsyncSession, revision: SourceRevision) -> list[_Target]:
    """Every active assignment reachable from this revision's InfoSource.

    Reachability is *active bindings only*: a previous primary is kept as
    succession history, and replicating through it would attribute new content
    to an item that no longer draws from this source.

    A media assignment is never a target (archiver#662): it files preserved
    media, so it neither replicates nor sits in the collision domain. Its stems
    end in ``-<sha256>.<ext>``, which no revision destination can equal.
    """
    result = await session.execute(
        select(InfoItemRepSpec, RepSpec, InfoItem, PmOrganization)
        .join(InfoItem, InfoItem.info_item_id == InfoItemRepSpec.info_item_id)
        .join(RepSpec, RepSpec.rep_spec_id == InfoItemRepSpec.rep_spec_id)
        .outerjoin(PmOrganization, PmOrganization.pm_org_id == InfoItem.pm_org_id)
        .join(InfoItemSource, InfoItemSource.info_item_id == InfoItemRepSpec.info_item_id)
        .where(
            InfoItemSource.info_source_id == revision.info_source_id,
            InfoItemSource.deactivated_at.is_(None),
            InfoItemRepSpec.deactivated_at.is_(None),
        )
        .order_by(InfoItemRepSpec.id)
    )
    return [
        _Target(
            assignment=assignment,
            document=spec.document or {},
            rep_fields=item.rep_fields or {},
            org=org_values(org),
        )
        for assignment, spec, item, org in result.all()
        if document_purpose(spec.document) != PURPOSE_MEDIA
    ]
