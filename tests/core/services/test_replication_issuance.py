"""Issuing ``content.replicate`` on a new revision (archiver#169).

One command per active assignment, minted and persisted in the *same*
transaction as the revision insert — "revision recorded" and "replication
requested" cannot diverge, which is the whole reason issuance rides the existing
outbox rather than being published from the consumer's hot path.

The properties under test are the issuer contract's, not this repo's
conveniences: MUST-1 (a fresh ``command_id`` per occasion, never derived),
MUST-2 (the mapping persisted before the publish), R1 (a rendered destination,
never a template), and R2's determinism. The skip cases matter as much as the
happy path — a replication that silently does not happen is what #171 has to
render.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    ApiKey,
    AppUser,
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    PmOrganization,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.services.fetch_discontinuity import Actor
from src.core.services.replication_issuance import (
    ANSWERED_BY_OPEN,
    ANSWERED_BY_STORED_OR_OPEN,
    CONTENT_REPLICATE_TOPIC,
    MANUAL_ISSUANCE_REFUSALS,
    SKIP_BLOB_ABSENT,
    SKIP_BLOB_EXPIRED,
    SKIP_DESTINATION_COLLISION,
    SKIP_UNRENDERABLE,
    SKIP_UNSUPPORTED_COMMAND,
    STATE_COMPLETE,
    STATE_REQUESTED,
    STATE_SKIPPED,
    TRIGGER_MANUAL,
    TRIGGER_REVISION,
    AssignmentNotActiveError,
    AssignmentUnreachableError,
    MediaAssignmentError,
    NoActiveSourceError,
    NoRevisionError,
    issue_for_assignment,
    issue_for_revision,
    latest_revision_for_item,
    manual_issuance_refusal,
    occasion_for,
    preview_occasion,
    skip_refusal,
)
from src.core.services.source_revision import RevisionFacts, record_revision

FP_A = "sha256:" + "a" * 64
FP_B = "sha256:" + "b" * 64
CAPTURED_AT = datetime(2026, 8, 17, 12, 0, tzinfo=UTC)
CAPTURED_AT_LATER = datetime(2026, 8, 17, 18, 0, tzinfo=UTC)
NOBODY = Actor.dashboard(None)
BLOB_URI = "file:///var/lib/replicator/blobs/aa/bb/" + "a" * 64 + ".bin"


@pytest.fixture
async def info_source(session) -> InfoSource:
    src = InfoSource(
        url="https://example.com/replication-test",
        source_specs=[
            {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
        ],
    )
    session.add(src)
    await session.flush()
    return src


def _document(**overrides) -> dict:
    doc = {
        "provider": "gcs",
        "credentials_alias": "gcs-cannobserv-prod",
        "path_template": "archive/{info_item.slug}/{source_revision.fingerprint}.html",
        "required_fields": ["info_item.slug"],
        "object_options": {"storage_class": "STANDARD"},
    }
    doc.update(overrides)
    return doc


async def _assigned_item(
    session, info_source: InfoSource, *, slug: str = "wa-lcb-notices", document: dict | None = None
) -> InfoItemRepSpec:
    """An InfoItem bound to ``info_source`` with one active RepSpec assignment."""
    doc = document or _document()
    item = InfoItem(name=f"item-{slug}", rep_fields={"info_item": {"slug": slug}})
    spec = RepSpec(provider=doc["provider"], name=f"spec-{slug}", schema_version=1, document=doc)
    session.add_all([item, spec])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=info_source.info_source_id)
    )
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime.now(UTC),
    )
    session.add(assignment)
    await session.flush()
    return assignment


async def _revision(session, info_source: InfoSource, *, fingerprint: str = FP_A, **overrides):
    """Insert the row directly, *not* through record_revision.

    record_revision issues on insert, so going through it would have every test
    calling issue_for_revision on an already-issued revision. The wiring is
    covered on its own below; these tests are about the service.
    """
    row = SourceRevision(
        info_source_id=info_source.info_source_id,
        content_fingerprint=fingerprint,
        captured_at=overrides.pop("captured_at", CAPTURED_AT),
        content_cache_uri=overrides.pop("content_cache_uri", BLOB_URI),
        source_media_type=overrides.pop("source_media_type", "text/html"),
        **overrides,
    )
    session.add(row)
    await session.flush()
    return row


async def _commands(session) -> list[ReplicationCommand]:
    result = await session.execute(
        select(ReplicationCommand).order_by(ReplicationCommand.command_id)
    )
    return list(result.scalars().all())


async def _replicate_outbox(session) -> list[ChangesOutboxRow]:
    result = await session.execute(
        select(ChangesOutboxRow).where(ChangesOutboxRow.topic == CONTENT_REPLICATE_TOPIC)
    )
    return list(result.scalars().all())


# --- one command per active assignment ---


@pytest.mark.asyncio
async def test_one_command_per_active_assignment(session, info_source):
    first = await _assigned_item(session, info_source, slug="alpha")
    second = await _assigned_item(session, info_source, slug="beta")
    revision = await _revision(session, info_source)

    issued = await issue_for_revision(session, revision)

    assert len(issued) == 2
    targets = {str(c.info_item_rep_spec_id) for c in await _commands(session)}
    assert targets == {str(first.id), str(second.id)}


@pytest.mark.asyncio
async def test_command_row_and_outbox_row_are_written_together(session, info_source):
    """MUST-2: the mapping is durable before the publish, in one transaction."""
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    await issue_for_revision(session, revision)

    commands = await _commands(session)
    outbox = await _replicate_outbox(session)
    assert len(commands) == 1
    assert len(outbox) == 1
    assert outbox[0].payload["command_id"] == commands[0].command_id
    assert commands[0].state == STATE_REQUESTED


@pytest.mark.asyncio
async def test_an_existing_assignment_of_an_invalid_document_still_issues(session, info_source):
    """archiver#334 judges a document at *new* assignment only: once frozen it is
    never re-judged, so issuance does not consult ``validate_rep_spec``."""
    await _assigned_item(session, info_source, document=_document(bucket="b", version=1))
    revision = await _revision(session, info_source)

    issued = await issue_for_revision(session, revision)

    assert len(issued) == 1
    (command,) = await _commands(session)
    assert command.state == STATE_REQUESTED


@pytest.mark.asyncio
async def test_deactivated_assignment_is_not_issued(session, info_source):
    assignment = await _assigned_item(session, info_source)
    assignment.deactivated_at = datetime.now(UTC)
    await session.flush()
    revision = await _revision(session, info_source)

    issued = await issue_for_revision(session, revision)

    assert issued == []
    assert await _commands(session) == []


@pytest.mark.asyncio
async def test_no_assignments_issues_nothing(session, info_source):
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []
    assert await _replicate_outbox(session) == []


@pytest.mark.asyncio
async def test_deactivated_binding_excludes_the_item(session, info_source):
    """The revision reaches an InfoItem through an *active* binding only."""
    assignment = await _assigned_item(session, info_source)
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == assignment.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []


# --- MUST-1: a fresh command_id per occasion ---


@pytest.mark.asyncio
async def test_second_occasion_for_one_assignment_mints_a_new_command_id(session, info_source):
    """The re-replication case. A derived id would break exactly here, and the
    breakage is TTL-bounded and intermittent — the trap MUST-1 documents."""
    await _assigned_item(session, info_source)
    first = await issue_for_revision(session, await _revision(session, info_source))
    second = await issue_for_revision(
        session, await _revision(session, info_source, fingerprint=FP_B)
    )

    assert first[0].command_id != second[0].command_id


@pytest.mark.asyncio
async def test_reissuing_the_same_revision_mints_a_new_command_id(session, info_source):
    """Two occasions for one (revision, assignment) pair are still two occasions."""
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    first = await issue_for_revision(session, revision)
    second = await issue_for_revision(session, revision)

    assert first[0].command_id != second[0].command_id


# --- the emit payload ---


@pytest.mark.asyncio
async def test_emit_carries_the_rendered_destination_not_the_template(session, info_source):
    """R1: a command carrying an unrendered template is refused downstream."""
    await _assigned_item(session, info_source, slug="wa-lcb")
    revision = await _revision(session, info_source)

    await issue_for_revision(session, revision)

    payload = (await _replicate_outbox(session))[0].payload
    assert payload["destination"] == f"archive/wa-lcb/{'a' * 64}.html"
    assert "{" not in payload["destination"]


@pytest.mark.asyncio
async def test_emit_field_shape(session, info_source):
    assignment = await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    await issue_for_revision(session, revision)

    payload = (await _replicate_outbox(session))[0].payload
    assert payload["event_type"] == "content_replicate"
    assert payload["provider"] == "gcs"
    assert payload["credentials_alias"] == "gcs-cannobserv-prod"
    assert payload["blob_uri"] == BLOB_URI
    assert payload["media_type"] == "text/html"
    assert payload["object_options"] == {"storage_class": "STANDARD"}
    assert payload["info_item_rep_spec_id"] == str(assignment.id)
    assert payload["source_revision_id"] == str(revision.source_revision_id)
    assert payload["info_source_id"] == str(info_source.info_source_id)


@pytest.mark.asyncio
async def test_media_type_falls_back_to_octet_stream(session, info_source):
    """source_media_type is nullable; the consumer cannot recover it, and a
    permanent store would otherwise hold application/octet-stream forever
    without anyone having decided that."""
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source, source_media_type=None)

    await issue_for_revision(session, revision)

    assert (await _replicate_outbox(session))[0].payload["media_type"] == "application/octet-stream"


# --- skips are recorded, never silent ---


@pytest.mark.asyncio
async def test_revision_without_a_blob_is_skipped_and_recorded(session, info_source):
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source, content_cache_uri=None)

    assert await issue_for_revision(session, revision) == []
    commands = await _commands(session)
    assert len(commands) == 1
    assert commands[0].state == STATE_SKIPPED
    assert commands[0].reason == SKIP_BLOB_ABSENT
    assert await _replicate_outbox(session) == []


@pytest.mark.asyncio
async def test_expired_blob_is_skipped_and_recorded(session, info_source):
    """MUST-7 inverts: the issuer schedules against the horizon. Archiver cannot
    re-fetch (Watcher issues content.fetch, #142 forbids the call), so this is
    surfaced rather than repaired."""
    await _assigned_item(session, info_source)
    revision = await _revision(
        session,
        info_source,
        content_cache_expires_at=datetime.now(UTC) - timedelta(hours=1),
    )

    assert await issue_for_revision(session, revision) == []
    commands = await _commands(session)
    assert commands[0].reason == SKIP_BLOB_EXPIRED


@pytest.mark.asyncio
async def test_unknown_expiry_still_issues(session, info_source):
    """A NULL horizon records absence, not an expired blob."""
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source, content_cache_expires_at=None)

    assert len(await issue_for_revision(session, revision)) == 1


@pytest.mark.asyncio
async def test_unrenderable_bag_is_skipped_per_assignment(session, info_source):
    """rep_fields stays editable after assignment, so the pre-flight there is
    not a guarantee here."""
    assignment = await _assigned_item(session, info_source)
    item = await session.get(InfoItem, assignment.info_item_id)
    item.rep_fields = {"info_item": {"slug": "not a segment"}}
    await session.flush()
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []
    commands = await _commands(session)
    assert commands[0].state == STATE_SKIPPED
    assert commands[0].reason == SKIP_UNRENDERABLE


@pytest.mark.asyncio
async def test_unrenderable_skip_names_the_raw_field_that_slugged_to_nothing(session, info_source):
    """archiver#312: the skip detail carries the assign refusal's wording."""
    document = _document(
        path_template="archive/{org.title_slug}/{source_revision.fingerprint}.html",
        required_fields=["org.title_slug"],
    )
    assignment = await _assigned_item(session, info_source, document=document)
    item = await session.get(InfoItem, assignment.info_item_id)
    item.rep_fields = {"org": {"title": "!!!"}}
    await session.flush()
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []
    [command] = await _commands(session)
    assert command.reason == SKIP_UNRENDERABLE
    assert command.detail == 'org.title "!!!" slugs to nothing (org.title_slug)'


@pytest.mark.asyncio
async def test_colliding_destinations_are_skipped_not_published(session, info_source):
    """Two assignments rendering one path: publishing both would return as
    destination_conflict, reporting a conflict rather than the path-design
    error it is."""
    document = _document(path_template="archive/{source_revision.fingerprint}.html")
    await _assigned_item(session, info_source, slug="alpha", document=document)
    await _assigned_item(session, info_source, slug="beta", document=document)
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []
    commands = await _commands(session)
    assert len(commands) == 2
    assert {c.reason for c in commands} == {SKIP_DESTINATION_COLLISION}
    assert await _replicate_outbox(session) == []


@pytest.mark.asyncio
async def test_a_collision_does_not_silence_an_unrelated_assignment(session, info_source):
    """Only the colliding pair is skipped (CR #11).

    Assignments fail, retry and complete independently — that is MUST-1's
    argument for one command per assignment rather than one carrying a list.
    Refusing a third assignment whose destination is unique because two others
    share a path contradicts it.
    """
    shared = _document(path_template="archive/{source_revision.fingerprint}.html")
    await _assigned_item(session, info_source, slug="alpha", document=shared)
    await _assigned_item(session, info_source, slug="beta", document=shared)
    unique = await _assigned_item(session, info_source, slug="gamma")
    revision = await _revision(session, info_source)

    issued = await issue_for_revision(session, revision)

    assert [str(c.info_item_rep_spec_id) for c in issued] == [str(unique.id)]
    skipped = [c for c in await _commands(session) if c.state == STATE_SKIPPED]
    assert {c.reason for c in skipped} == {SKIP_DESTINATION_COLLISION}
    assert len(skipped) == 2
    assert len(await _replicate_outbox(session)) == 1


@pytest.mark.asyncio
async def test_unsupported_provider_is_skipped_not_raised(session, info_source):
    """The Emit variant pins provider to a Literal; an unknown one must not take
    down the consumer that is writing the revision."""
    await _assigned_item(session, info_source, document=_document(provider="s3"))
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []
    assert (await _commands(session))[0].state == STATE_SKIPPED


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "alias",
    ["primary", "default", "gdrive-publication"],
    ids=["legacy-primary", "off-rule", "names-another-provider"],
)
async def test_an_alias_the_emit_refuses_is_skipped_not_raised(session, info_source, alias):
    """co-core 0.40.0 (cannobserv#495): the Emit refuses an alias off
    ``<provider>-<role>`` or naming another provider. The save-time check keeps
    one out of a RepSpec; one that reaches issuance anyway is a skip row."""
    await _assigned_item(
        session, info_source, document=_document(provider="gcs", credentials_alias=alias)
    )
    revision = await _revision(session, info_source)

    assert await issue_for_revision(session, revision) == []
    [command] = await _commands(session)
    assert (command.state, command.reason) == (STATE_SKIPPED, SKIP_UNSUPPORTED_COMMAND)


# --- the write path calls it ---


@pytest.mark.asyncio
async def test_record_revision_issues_on_insert(session, info_source):
    await _assigned_item(session, info_source)

    await record_revision(
        session,
        RevisionFacts(
            info_source_id=info_source.info_source_id,
            content_fingerprint=FP_A,
            captured_at=CAPTURED_AT,
            content_cache_uri=BLOB_URI,
            source_media_type="text/html",
        ),
    )

    assert len(await _commands(session)) == 1


@pytest.mark.asyncio
async def test_record_revision_does_not_reissue_on_the_idempotent_no_op(session, info_source):
    """A redelivery is the same occasion — it must not mint a second command."""
    await _assigned_item(session, info_source)
    facts = RevisionFacts(
        info_source_id=info_source.info_source_id,
        content_fingerprint=FP_A,
        captured_at=CAPTURED_AT,
        content_cache_uri=BLOB_URI,
        source_media_type="text/html",
    )
    await record_revision(session, facts)
    _row, inserted = await record_revision(session, facts)

    assert inserted is False
    assert len(await _commands(session)) == 1


@pytest.mark.asyncio
async def test_service_does_not_commit(session, info_source):
    """The caller owns the transaction boundary — the point of the outbox."""
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    await issue_for_revision(session, revision)
    await session.rollback()

    result = await session.execute(select(func.count()).select_from(ReplicationCommand))
    assert result.scalar_one() == 0


@pytest.mark.asyncio
async def test_command_ids_are_ulid_shaped(session, info_source):
    """Text on the wire, ULID-shaped so issuance order is readable from the id."""
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    issued = await issue_for_revision(session, revision)

    assert ULID.from_str(issued[0].command_id)


# ---------------------------------------------------------------------------
# Manual re-issue — archiver#171
# ---------------------------------------------------------------------------
#
# A new assignment on *stable* content never replicates: nothing triggers
# issuance until the next revision, which for a stable InfoItem may be never.
# `issue_for_assignment` is the operator's way out, and it is deliberately the
# same pipeline — blob guard, render, collision domain — rather than a second
# path that could drift from the automatic one.


@pytest.mark.asyncio
async def test_manual_issue_uses_the_latest_revision_of_the_active_binding(session, info_source):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source, fingerprint=FP_A)
    newest = await _revision(session, info_source, fingerprint=FP_B, captured_at=CAPTURED_AT_LATER)

    command = (await issue_for_assignment(session, assignment, actor=NOBODY)).issued

    assert command is not None
    assert command.source_revision_id == newest.source_revision_id
    assert command.state == STATE_REQUESTED
    assert command.destination.endswith(FP_B.removeprefix("sha256:") + ".html")


@pytest.mark.asyncio
async def test_manual_issue_enqueues_the_outbox_row_in_the_caller_transaction(session, info_source):
    """MUST-2 is not relaxed for the manual path — same mapping-before-publish."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)

    command = (await issue_for_assignment(session, assignment, actor=NOBODY)).issued
    await session.flush()

    rows = (
        (
            await session.execute(
                select(ChangesOutboxRow).where(ChangesOutboxRow.topic == CONTENT_REPLICATE_TOPIC)
            )
        )
        .scalars()
        .all()
    )
    assert [row.payload["command_id"] for row in rows] == [command.command_id]


@pytest.mark.asyncio
async def test_manual_issue_touches_only_the_requested_assignment(session, info_source):
    """Two active assignments on one item; re-issuing one must not re-issue the
    other, which may be mid-flight against the same revision."""
    first = await _assigned_item(session, info_source, slug="alpha")
    second = await _assigned_item(session, info_source, slug="beta")
    await _revision(session, info_source)

    command = (await issue_for_assignment(session, first, actor=NOBODY)).issued

    assert command.info_item_rep_spec_id == first.id
    commands = await _commands(session)
    assert [c.info_item_rep_spec_id for c in commands] == [first.id]
    assert second.id not in {c.info_item_rep_spec_id for c in commands}


@pytest.mark.asyncio
async def test_manual_issue_refuses_a_deactivated_assignment(session, info_source):
    assignment = await _assigned_item(session, info_source)
    assignment.deactivated_at = datetime.now(UTC)
    await session.flush()
    await _revision(session, info_source)

    with pytest.raises(AssignmentNotActiveError):
        await issue_for_assignment(session, assignment, actor=NOBODY)

    assert await _commands(session) == []


@pytest.mark.asyncio
async def test_manual_issue_refuses_when_the_item_has_no_active_binding(session, info_source):
    """A bare InfoItem has no source to replicate *from*. Distinct from "no
    revision yet": one is a wiring gap, the other is patience."""
    assignment = await _assigned_item(session, info_source)
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == assignment.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    await _revision(session, info_source)

    with pytest.raises(NoActiveSourceError):
        await issue_for_assignment(session, assignment, actor=NOBODY)


@pytest.mark.asyncio
async def test_manual_issue_refuses_when_the_source_has_no_revision_yet(session, info_source):
    assignment = await _assigned_item(session, info_source)

    with pytest.raises(NoRevisionError):
        await issue_for_assignment(session, assignment, actor=NOBODY)

    assert await _commands(session) == []


@pytest.mark.asyncio
async def test_latest_revision_for_item_is_the_one_a_manual_issue_replicates(session, info_source):
    """The picker previews its path against this revision (archiver#308), so it
    has to be the revision Replicate now would use, not merely a recent one."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source, fingerprint=FP_A)
    newest = await _revision(session, info_source, fingerprint=FP_B, captured_at=CAPTURED_AT_LATER)

    revision = await latest_revision_for_item(session, assignment.info_item_id)

    assert revision is not None
    assert revision.source_revision_id == newest.source_revision_id
    command = (await issue_for_assignment(session, assignment, actor=NOBODY)).issued
    assert command.source_revision_id == revision.source_revision_id


@pytest.mark.asyncio
async def test_a_file_that_changed_back_is_what_replicate_now_sends(session, info_source):
    """A, then B, then A again: the source holds A, though B was captured last (archiver#725)."""

    def seen(fingerprint: str, *, day: int) -> RevisionFacts:
        at = CAPTURED_AT + timedelta(days=day)
        return RevisionFacts(
            info_source_id=info_source.info_source_id,
            content_fingerprint=fingerprint,
            captured_at=at,
            content_cache_uri=f"gs://co-gcs-blobs/blobs/{fingerprint[-64:]}.bin",
            content_cache_expires_at=at + timedelta(days=3650),
            source_media_type="text/html",
        )

    current, _ = await record_revision(session, seen(FP_A, day=0))
    await record_revision(session, seen(FP_B, day=1))
    await record_revision(session, seen(FP_A, day=2))
    assignment = await _assigned_item(session, info_source)

    command = (await issue_for_assignment(session, assignment, actor=NOBODY)).issued

    assert command.source_revision_id == current.source_revision_id
    assert await preview_occasion(session, assignment.info_item_id) == occasion_for(current)


@pytest.mark.asyncio
async def test_latest_revision_for_item_is_none_with_no_capture(session, info_source):
    assignment = await _assigned_item(session, info_source)

    assert await latest_revision_for_item(session, assignment.info_item_id) is None


@pytest.mark.asyncio
async def test_latest_revision_for_item_ignores_a_deactivated_binding(session, info_source):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == assignment.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()

    assert await latest_revision_for_item(session, assignment.info_item_id) is None


@pytest.mark.asyncio
async def test_preview_occasion_is_the_latest_revisions(session, info_source):
    """Every "where this will write" preview - the picker, the move 409 - renders
    against this one occasion, so they agree on one screen (archiver#333)."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source, fingerprint=FP_A)
    newest = await _revision(session, info_source, fingerprint=FP_B, captured_at=CAPTURED_AT_LATER)

    occasion = await preview_occasion(session, assignment.info_item_id)

    assert occasion == occasion_for(newest)
    assert not occasion.is_example


@pytest.mark.asyncio
async def test_preview_occasion_is_the_example_with_no_capture(session, info_source):
    assignment = await _assigned_item(session, info_source)

    occasion = await preview_occasion(session, assignment.info_item_id)

    assert occasion.is_example


@pytest.mark.asyncio
async def test_manual_issue_records_a_skip_when_the_blob_is_gone(session, info_source):
    """Returns None rather than raising: the refusal is *recorded*, which is the
    thing #171 has to render. An exception would leave nothing behind."""
    assignment = await _assigned_item(session, info_source)
    await _revision(
        session,
        info_source,
        content_cache_uri=None,
    )

    assert (await issue_for_assignment(session, assignment, actor=NOBODY)).issued is None

    commands = await _commands(session)
    assert [(c.state, c.reason) for c in commands] == [(STATE_SKIPPED, SKIP_BLOB_ABSENT)]


@pytest.mark.asyncio
async def test_manual_issue_keeps_the_full_collision_domain(session, info_source):
    """The colliding sibling is not the one being re-issued, and the destination
    is still ambiguous. Rendering the collision domain as "just this assignment"
    would let the manual path publish what the automatic path refuses."""
    fixed = _document(path_template="archive/{source_revision.id}.html", required_fields=[])
    first = await _assigned_item(session, info_source, slug="one", document=fixed)
    await _assigned_item(session, info_source, slug="two", document=fixed)
    await _revision(session, info_source)

    assert (await issue_for_assignment(session, first, actor=NOBODY)).issued is None

    commands = await _commands(session)
    assert [(c.info_item_rep_spec_id, c.state, c.reason) for c in commands] == [
        (first.id, STATE_SKIPPED, SKIP_DESTINATION_COLLISION)
    ]


async def _no_active_targets(*_args, **_kwargs) -> list:
    """Stand-in for ``_active_targets``; async because the real one is awaited."""
    return []


@pytest.mark.asyncio
async def test_manual_issue_refuses_when_the_assignment_is_not_in_its_own_domain(
    session, info_source, monkeypatch
):
    """A defensive guard, not a reachable path today.

    An empty issuance result and a *recorded skip* both used to come back as
    None, and they mean opposite things: a skip says "considered and declined,
    here is the row", while an unreachable target says nothing happened and
    nothing was written. The route renders the row either way, so the second
    case would show an older `complete` occasion and read as success (CR #31).
    """
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    monkeypatch.setattr(
        "src.core.services.replication_issuance._active_targets", _no_active_targets
    )

    with pytest.raises(AssignmentUnreachableError):
        await issue_for_assignment(session, assignment, actor=NOBODY)

    assert await _commands(session) == []


@pytest.mark.asyncio
async def test_a_sibling_that_cannot_render_does_not_warn_on_the_manual_path(
    session, info_source, caplog
):
    """The sibling is in the collision domain but not the caller's business, and
    it gets no skip row — so a WARNING about it is a log line with no state
    behind it, the exact thing #169's skip rows exist to eliminate (CR #30)."""
    healthy = await _assigned_item(session, info_source, slug="healthy")
    await _assigned_item(
        session,
        info_source,
        slug="broken",
        document=_document(
            path_template="archive/{info_item.missing}/{source_revision.id}.html",
            required_fields=["info_item.missing"],
        ),
    )
    await _revision(session, info_source)

    with caplog.at_level("WARNING"):
        assert (await issue_for_assignment(session, healthy, actor=NOBODY)).issued is not None

    assert "cannot render a destination" not in caplog.text


# --- publishing from the permanent store (archiver#276 item 4, decision 5) ---

RAW_DIGEST = "c" * 64
PERMANENT_URI = f"gs://co-gcs-replicator/blobs/{RAW_DIGEST}.bin"


@pytest.mark.asyncio
async def test_a_persisted_revision_publishes_from_the_permanent_store(session, info_source):
    """The persisted bytes have no expiry, so the temp horizon no longer binds."""
    await _assigned_item(session, info_source)
    revision = await _revision(
        session,
        info_source,
        blob_fingerprint=RAW_DIGEST,
        persisted_at=datetime.now(UTC) - timedelta(days=9),
        content_cache_expires_at=datetime.now(UTC) - timedelta(days=2),
    )

    [command] = await issue_for_revision(session, revision)

    assert command.blob_uri == PERMANENT_URI
    [row] = await _replicate_outbox(session)
    assert row.payload["blob_uri"] == PERMANENT_URI


@pytest.mark.asyncio
async def test_manual_issue_on_stable_content_uses_the_permanent_store(session, info_source):
    """Decision 5's payoff: a new assignment on unchanged content, long after the
    temp blob expired, publishes instead of skipping blob_expired_locally."""
    assignment = await _assigned_item(session, info_source)
    await _revision(
        session,
        info_source,
        blob_fingerprint=RAW_DIGEST,
        persisted_at=datetime.now(UTC) - timedelta(days=30),
        content_cache_uri=None,
        content_cache_expires_at=datetime.now(UTC) - timedelta(days=23),
    )

    command = (await issue_for_assignment(session, assignment, actor=NOBODY)).issued

    assert command is not None
    assert command.blob_uri == PERMANENT_URI


@pytest.mark.asyncio
async def test_an_unpersisted_revision_still_publishes_from_the_temp_store(session, info_source):
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source, blob_fingerprint=RAW_DIGEST)

    [command] = await issue_for_revision(session, revision)

    assert command.blob_uri == BLOB_URI


@pytest.mark.asyncio
async def test_a_new_revision_of_kept_bytes_replicates_from_the_permanent_store(
    session, info_source
):
    """record_revision adopts the digest's persisted_at before issuing replication,
    so the insert's replicate reads the permanent URI, not the temp one (CR 11)."""
    await _assigned_item(session, info_source)
    other = InfoSource(url="https://example.com/kept-elsewhere", source_specs=[])
    session.add(other)
    await session.flush()
    await _revision(
        session,
        other,
        fingerprint=FP_B,
        blob_fingerprint=RAW_DIGEST,
        persisted_at=datetime.now(UTC) - timedelta(days=1),
    )

    await record_revision(
        session,
        RevisionFacts(
            info_source_id=info_source.info_source_id,
            content_fingerprint=FP_A,
            captured_at=CAPTURED_AT,
            content_cache_uri=BLOB_URI,
            blob_fingerprint=RAW_DIGEST,
            source_media_type="text/html",
        ),
    )

    [command] = await _commands(session)
    assert command.blob_uri == PERMANENT_URI


# --- the linked Power Map org (archiver#304) ---

_ORG_DOC = {
    "path_template": "organizations/{org.title_slug}/{source_revision.fingerprint}.html",
    "required_fields": ["org.title_slug"],
}


async def _link_snapshot(session, assignment: InfoItemRepSpec, name: str) -> PmOrganization:
    """Link the assignment's item to a snapshot directly: issuance reads only the row."""
    org = PmOrganization(
        pm_org_id="01JPM00000000000000000000A",
        name=name,
        acronym=None,
        active=True,
        pm_updated_at=CAPTURED_AT,
        checked_at=CAPTURED_AT,
    )
    session.add(org)
    await session.flush()
    item = await session.get(InfoItem, assignment.info_item_id)
    item.pm_org_id = org.pm_org_id
    item.rep_fields = {}
    await session.flush()
    return org


@pytest.mark.asyncio
async def test_issuance_renders_org_values_from_the_snapshot(session, info_source):
    assignment = await _assigned_item(session, info_source, document=_document(**_ORG_DOC))
    await _link_snapshot(session, assignment, "Washington State Liquor and Cannabis Board")
    revision = await _revision(session, info_source)

    (command,) = await issue_for_revision(session, revision)

    assert command.destination.startswith(
        "organizations/washington_state_liquor_and_cannabis_board/"
    )


@pytest.mark.asyncio
async def test_an_occasion_after_a_rename_renders_the_new_path(session, info_source):
    assignment = await _assigned_item(session, info_source, document=_document(**_ORG_DOC))
    org = await _link_snapshot(session, assignment, "WA LCB")
    first = await _revision(session, info_source)
    (before,) = await issue_for_revision(session, first)

    org.name = "WA Cannabis Board"
    await session.flush()
    second = await _revision(session, info_source, fingerprint=FP_B, captured_at=CAPTURED_AT_LATER)
    (after,) = await issue_for_revision(session, second)

    assert before.destination.startswith("organizations/wa_lcb/")
    assert after.destination.startswith("organizations/wa_cannabis_board/")


# ---------------------------------------------------------------------------
# What started the occasion — archiver#653
# ---------------------------------------------------------------------------
#
# Every row an occasion writes carries its trigger, skip rows included: a manual
# click that is refused is still a manual occasion. ``requested_by`` alone could
# not say this - it is NULL on automatic rows and on rows from before #653 alike.


@pytest.fixture
async def operator(session) -> AppUser:
    user = AppUser(external_id="ext-653-op", email="op653@example.com")
    session.add(user)
    await session.flush()
    return user


@pytest.mark.asyncio
async def test_an_automatic_occasion_is_marked_revision_with_no_operator(session, info_source):
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    await issue_for_revision(session, revision)

    assert [(c.state, c.trigger, c.requested_by) for c in await _commands(session)] == [
        (STATE_REQUESTED, TRIGGER_REVISION, None)
    ]


@pytest.mark.asyncio
async def test_an_automatic_skip_is_marked_revision_too(session, info_source):
    await _assigned_item(session, info_source)
    revision = await _revision(session, info_source, content_cache_uri=None)

    await issue_for_revision(session, revision)

    assert [(c.state, c.trigger, c.requested_by) for c in await _commands(session)] == [
        (STATE_SKIPPED, TRIGGER_REVISION, None)
    ]


@pytest.mark.asyncio
async def test_a_manual_occasion_is_marked_manual_with_the_operator(session, info_source, operator):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)

    command = (
        await issue_for_assignment(session, assignment, actor=Actor.dashboard(operator.id))
    ).issued

    assert (command.state, command.trigger, command.requested_by) == (
        STATE_REQUESTED,
        TRIGGER_MANUAL,
        operator.id,
    )


@pytest.mark.asyncio
async def test_a_manual_occasion_without_an_operator_is_still_manual(session, info_source):
    """``requested_by`` is optional; the trigger is not. A caller with no user in
    hand still records that nothing automatic started this."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)

    command = (await issue_for_assignment(session, assignment, actor=NOBODY)).issued

    assert (command.trigger, command.requested_by) == (TRIGGER_MANUAL, None)


async def _blob_absent(session, info_source):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source, content_cache_uri=None)
    return assignment


async def _unrenderable(session, info_source):
    assignment = await _assigned_item(session, info_source)
    item = await session.get(InfoItem, assignment.info_item_id)
    item.rep_fields = {"info_item": {"slug": "not a segment"}}
    await session.flush()
    await _revision(session, info_source)
    return assignment


async def _colliding(session, info_source):
    fixed = _document(path_template="archive/{source_revision.id}.html", required_fields=[])
    assignment = await _assigned_item(session, info_source, slug="one", document=fixed)
    await _assigned_item(session, info_source, slug="two", document=fixed)
    await _revision(session, info_source)
    return assignment


async def _unsupported(session, info_source):
    assignment = await _assigned_item(session, info_source, document=_document(provider="s3"))
    await _revision(session, info_source)
    return assignment


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (_blob_absent, SKIP_BLOB_ABSENT),
        (_unrenderable, SKIP_UNRENDERABLE),
        (_colliding, SKIP_DESTINATION_COLLISION),
        (_unsupported, SKIP_UNSUPPORTED_COMMAND),
    ],
    ids=["blob-absent", "unrenderable", "collision", "unsupported-command"],
)
async def test_a_refused_manual_occasion_still_records_both(
    session, info_source, operator, setup, reason
):
    """Every ``_record_skips`` call site, including ``_issue_one``'s own."""
    assignment = await setup(session, info_source)

    assert (
        await issue_for_assignment(session, assignment, actor=Actor.dashboard(operator.id))
    ).issued is None

    assert [(c.state, c.reason, c.trigger, c.requested_by) for c in await _commands(session)] == [
        (STATE_SKIPPED, reason, TRIGGER_MANUAL, operator.id)
    ]


@pytest.mark.asyncio
async def test_the_operator_outlives_their_rows_as_null(session, info_source, operator):
    """``ON DELETE SET NULL``: deleting the user keeps the occasion, and its
    trigger still says manual."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    command = (
        await issue_for_assignment(session, assignment, actor=Actor.dashboard(operator.id))
    ).issued
    await session.flush()

    await session.delete(operator)
    await session.flush()
    await session.refresh(command)

    assert (command.trigger, command.requested_by) == (TRIGGER_MANUAL, None)


# --- a media assignment is preserved, never replicated (archiver#662) ---

MEDIA_DOCUMENT = _document(
    purpose="media",
    credentials_alias="gcs-publication",
    path_template="media/{info_item.slug}/{media.kind}-{media.label}",
)


async def test_a_revision_never_replicates_through_a_media_assignment(session, info_source):
    """No command and no skip row: replication doesn't consider a media assignment."""
    media = await _assigned_item(session, info_source, slug="media-item", document=MEDIA_DOCUMENT)
    sibling = InfoItemRepSpec(
        info_item_id=media.info_item_id,
        rep_spec_id=(await _assigned_item(session, info_source, slug="other")).rep_spec_id,
        activated_at=datetime.now(UTC),
    )
    session.add(sibling)
    await session.flush()
    revision = await _revision(session, info_source)

    await issue_for_revision(session, revision)

    assigned = {c.info_item_rep_spec_id for c in await _commands(session)}
    assert media.id not in assigned
    assert sibling.id in assigned


async def test_replicate_now_refuses_a_media_assignment(session, info_source):
    media = await _assigned_item(session, info_source, slug="media-now", document=MEDIA_DOCUMENT)
    await _revision(session, info_source)

    with pytest.raises(MediaAssignmentError) as exc:
        await issue_for_assignment(session, media, actor=NOBODY)

    assert manual_issuance_refusal(exc.value)[0] == "media_assignment"
    assert await _commands(session) == []


# --- an existing command may answer a repeated request (archiver#748) ---
#
# Only a caller that asks for it: Replicate now on the dashboard passes no
# states, so a click always issues.


async def _ask(session, assignment, *, answered_by=ANSWERED_BY_STORED_OR_OPEN):
    outcome = await issue_for_assignment(session, assignment, actor=NOBODY, answered_by=answered_by)
    await session.flush()
    return outcome


async def test_the_dashboards_call_issues_every_time(session, info_source):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)

    first = await issue_for_assignment(session, assignment, actor=NOBODY)
    await session.flush()
    first.command.state = STATE_COMPLETE
    second = await issue_for_assignment(session, assignment, actor=NOBODY)

    assert first.new and second.new
    assert first.command.command_id != second.command.command_id


@pytest.mark.parametrize("state", [STATE_REQUESTED, STATE_COMPLETE])
async def test_an_open_or_stored_copy_answers_a_repeat(session, info_source, state):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    first = await _ask(session, assignment)
    first.command.state = state

    again = await _ask(session, assignment)

    assert (again.new, again.command) == (False, first.command)
    assert again.issued is None and again.skipped is None
    assert first.refusal is None and again.refusal is None
    assert len(await _commands(session)) == 1
    assert len(await _replicate_outbox(session)) == 1


async def test_a_stored_copy_answers_before_an_open_one(session, info_source):
    """After a ``refresh``: the copy is there to read, whatever the re-copy is doing."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    stored = (await _ask(session, assignment)).command
    stored.state = STATE_COMPLETE
    refreshed = await _ask(session, assignment, answered_by=ANSWERED_BY_OPEN)
    assert refreshed.new

    assert (await _ask(session, assignment)).command is stored


async def test_a_refresh_is_answered_by_an_open_command_only(session, info_source):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    open_one = (await _ask(session, assignment)).command

    again = await _ask(session, assignment, answered_by=ANSWERED_BY_OPEN)

    assert (again.new, again.command) == (False, open_one)


@pytest.mark.parametrize("state", ["failed", "abandoned", STATE_SKIPPED])
async def test_an_ended_command_with_no_copy_never_answers(session, info_source, state):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    first = await _ask(session, assignment)
    first.command.state = state

    assert (await _ask(session, assignment)).new


async def test_a_copy_of_an_earlier_version_does_not_answer(session, info_source):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source, fingerprint=FP_A)
    (await _ask(session, assignment)).command.state = STATE_COMPLETE
    newer = await _revision(session, info_source, fingerprint=FP_B, captured_at=CAPTURED_AT_LATER)

    again = await _ask(session, assignment)

    assert again.new
    assert again.command.source_revision_id == newer.source_revision_id


async def test_a_copy_at_a_path_that_has_moved_does_not_answer(session, info_source):
    """A rep_fields edit moves the destination, so the copy wanted is a new one."""
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    first = (await _ask(session, assignment)).command
    first.state = STATE_COMPLETE
    item = await session.get(InfoItem, assignment.info_item_id)
    item.rep_fields = {"info_item": {"slug": "renamed"}}
    await session.flush()

    again = await _ask(session, assignment)

    assert again.new
    assert again.command.destination != first.destination


async def test_another_assignments_copy_does_not_answer(session, info_source):
    first = await _assigned_item(session, info_source, slug="alpha")
    second = await _assigned_item(session, info_source, slug="beta")
    await _revision(session, info_source)
    (await _ask(session, first)).command.state = STATE_COMPLETE

    assert (await _ask(session, second)).new


async def test_a_stored_copy_answers_after_its_bytes_expired(session, info_source):
    """Nothing needs reading, so an expired blob is no reason to refuse."""
    assignment = await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)
    first = (await _ask(session, assignment)).command
    first.state = STATE_COMPLETE
    revision.content_cache_expires_at = datetime.now(UTC) - timedelta(days=1)
    await session.flush()

    again = await _ask(session, assignment)

    assert (again.new, again.command) == (False, first)


async def test_a_stored_copy_answers_though_a_sibling_now_collides(session, info_source):
    fixed = _document(path_template="archive/{source_revision.id}.html", required_fields=[])
    assignment = await _assigned_item(session, info_source, slug="one", document=fixed)
    await _revision(session, info_source)
    first = (await _ask(session, assignment)).command
    first.state = STATE_COMPLETE
    await _assigned_item(session, info_source, slug="two", document=fixed)

    assert (await _ask(session, assignment)).command is first
    refused = await _ask(session, assignment, answered_by=ANSWERED_BY_OPEN)
    assert refused.skipped.reason == SKIP_DESTINATION_COLLISION


@pytest.mark.parametrize(
    ("setup", "reason"),
    [
        (_blob_absent, SKIP_BLOB_ABSENT),
        (_unrenderable, SKIP_UNRENDERABLE),
        (_colliding, SKIP_DESTINATION_COLLISION),
        (_unsupported, SKIP_UNSUPPORTED_COMMAND),
    ],
    ids=["blob-absent", "unrenderable", "collision", "unsupported-command"],
)
async def test_a_skip_comes_back_with_its_row(session, info_source, setup, reason):
    assignment = await setup(session, info_source)

    outcome = await _ask(session, assignment)

    assert (outcome.new, outcome.issued) == (True, None)
    assert outcome.skipped is outcome.command
    assert outcome.skipped.reason == reason
    assert outcome.refusal == skip_refusal(reason)
    assert [c.command_id for c in await _commands(session)] == [outcome.command.command_id]


async def test_every_refusal_has_its_own_code_and_words(session):
    """The API answers with these codes, so no two conditions may share one."""
    skips = [
        SKIP_BLOB_ABSENT,
        SKIP_BLOB_EXPIRED,
        SKIP_UNRENDERABLE,
        SKIP_DESTINATION_COLLISION,
        SKIP_UNSUPPORTED_COMMAND,
    ]
    said = [skip_refusal(reason) for reason in skips] + list(MANUAL_ISSUANCE_REFUSALS.values())
    codes, messages = zip(*said, strict=True)
    assert codes[: len(skips)] == tuple(skips)
    assert len(set(codes)) == len(codes) and len(set(messages)) == len(messages)


async def test_an_unknown_skip_reason_is_still_a_refusal():
    code, message = skip_refusal("something_new")
    assert code == "something_new"
    assert message


# --- who asked: an API key and its owner (archiver#748) ---


@pytest.fixture
async def api_key(session, operator) -> ApiKey:
    key = ApiKey(user_id=operator.id, label="cli", key_prefix="co_12345", key_hash="h" * 64)
    session.add(key)
    await session.flush()
    return key


async def test_an_api_request_records_the_key_and_its_owner(
    session, info_source, operator, api_key
):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)

    outcome = await issue_for_assignment(
        session, assignment, actor=Actor.api(operator.id, api_key.id)
    )

    command = outcome.issued
    assert (command.trigger, command.requested_by, command.requested_by_key) == (
        TRIGGER_MANUAL,
        operator.id,
        api_key.id,
    )


async def test_a_skipped_api_request_records_the_key_too(session, info_source, operator, api_key):
    assignment = await _blob_absent(session, info_source)

    outcome = await issue_for_assignment(
        session, assignment, actor=Actor.api(operator.id, api_key.id)
    )

    assert outcome.skipped.requested_by_key == api_key.id


async def test_a_dashboard_click_and_a_new_revision_record_no_key(session, info_source, operator):
    assignment = await _assigned_item(session, info_source)
    revision = await _revision(session, info_source)

    await issue_for_assignment(session, assignment, actor=Actor.dashboard(operator.id))
    await issue_for_revision(session, revision)

    assert [c.requested_by_key for c in await _commands(session)] == [None, None]


async def test_the_command_outlives_its_key(session, info_source, operator, api_key):
    assignment = await _assigned_item(session, info_source)
    await _revision(session, info_source)
    command = (
        await issue_for_assignment(session, assignment, actor=Actor.api(operator.id, api_key.id))
    ).command
    await session.flush()

    await session.delete(api_key)
    await session.flush()
    await session.refresh(command)

    assert (command.requested_by, command.requested_by_key) == (operator.id, None)
