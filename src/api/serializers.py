"""ORM → Pydantic ``Out`` serialisers shared across route modules.

Lifted out of route files when more than one route module needs the same
mapping (e.g. ``tools.find-info-items`` reuses ``info-items``' serialiser).
"""

from collections.abc import Sequence

from src.api.schemas.identifier import IdentifierTypeOut, InfoItemIdentifierOut
from src.api.schemas.info_item import (
    InfoItemOrgOut,
    InfoItemOut,
    InfoItemRepSpecOut,
    InfoItemSourceOut,
    InfoItemWatchOut,
)
from src.api.schemas.info_source import FetchDiscontinuityOut, InfoSourceOut
from src.api.schemas.media_preservation import MediaOutputOut, MediaPreservationOut
from src.api.schemas.processing_request import (
    InlineReason,
    ProcessingOutputOut,
    ProcessingRequestOut,
    ProcessInputOut,
)
from src.api.schemas.rep_spec import RepSpecOut
from src.api.schemas.replication import ReplicationCommandOut
from src.api.schemas.retrieval import RetrievalOut
from src.api.schemas.source_revision import KeptFileOut, SourceRevisionOut, SourceVersionOut
from src.core.models import (
    FetchDiscontinuityRow,
    IdentifierType,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    MediaOutput,
    PmOrganization,
    RepSpec,
    SourceRevision,
)
from src.core.public_base_url import item_page_url
from src.core.services.info_item_identifiers import IdentifierRow
from src.core.services.item_status import ItemWatch
from src.core.services.media_preservation import PreservationView
from src.core.services.processing_requests import RequestView
from src.core.services.replication_status import CommandView
from src.core.services.retrievals import RetrievalView
from src.core.services.revision_file import RevisionFile


def identifier_type_to_out(t: IdentifierType) -> IdentifierTypeOut:
    """Serialise an identifier type (archiver#661)."""
    return IdentifierTypeOut(
        id=str(t.id),
        slug=t.slug,
        entity_type=t.entity_type,
        display_name=t.display_name,
        full_name=t.full_name,
        one_item_per_value=t.one_item_per_value,
        one_value_per_item=t.one_value_per_item,
        immutable=t.immutable,
        value_pattern=t.value_pattern,
    )


def info_item_identifier_to_out(r: IdentifierRow) -> InfoItemIdentifierOut:
    """Serialise an identifier with its type's slug (archiver#661)."""
    return InfoItemIdentifierOut(
        id=str(r.identifier.id),
        type_id=str(r.identifier.type_id),
        type_slug=r.type_slug,
        value=r.identifier.value,
        created_at=r.identifier.created_at,
    )


def media_preservation_to_out(v: PreservationView) -> MediaPreservationOut:
    """Serialise a media preservation, one entry per requested output (archiver#662)."""
    p = v.preservation
    return MediaPreservationOut(
        preservation_id=str(p.preservation_id),
        info_item_id=str(p.info_item_id),
        info_source_id=str(p.info_source_id),
        url=p.url,
        kind=p.kind,
        kind_mismatch=v.kind_mismatch,
        refresh=p.refresh,
        state=p.state,
        reason=p.reason,
        detail=p.detail,
        outputs=[_media_output_to_out(name, v.outputs.get(name)) for name in p.outputs],
        destination=p.destination,
        command_id=v.latest.command_id if v.latest else None,
        attempt=v.latest.attempt if v.latest else None,
        tools=p.tools,
        fetched=p.fetched,
        created_at=p.created_at,
        issued_at=p.issued_at,
        closed_at=p.closed_at,
    )


def retrieval_to_out(v: RetrievalView) -> RetrievalOut:
    """Serialise a retrieval and the file it kept, if any (archiver#714)."""
    r = v.retrieval
    return RetrievalOut(
        retrieval_id=str(r.retrieval_id),
        info_item_id=str(r.info_item_id),
        info_source_id=str(r.info_source_id),
        state=r.state,
        reason=r.reason,
        detail=r.detail,
        http_status=r.http_status,
        command_id=r.command_id,
        created_at=r.created_at,
        issued_at=r.issued_at,
        next_attempt_at=r.next_attempt_at,
        retrieved_at=r.retrieved_at,
        closed_at=r.closed_at,
        source_revision_id=str(r.source_revision_id) if r.source_revision_id else None,
        file=None if v.file is None else kept_file_to_out(v.file),
    )


def _media_output_to_out(name: str, row: MediaOutput | None) -> MediaOutputOut:
    if row is None:
        return MediaOutputOut(
            output=name,
            status=None,
            content_fingerprint=None,
            uri=None,
            public_url=None,
            media_type=None,
            size_bytes=None,
            source_sha256=None,
            method=None,
            reason=None,
            detail=None,
        )
    return MediaOutputOut(
        output=name,
        status=row.status,
        content_fingerprint=row.content_fingerprint,
        uri=row.uri,
        public_url=row.public_url,
        media_type=row.media_type,
        size_bytes=row.size_bytes,
        source_sha256=row.source_sha256,
        method=row.method,
        reason=row.reason,
        detail=row.detail,
        kept_uri=row.kept_uri,
    )


def info_item_source_to_out(src: InfoItemSource, url: str) -> InfoItemSourceOut:
    """Serialise an InfoItemSource ORM row; ``url`` is its InfoSource's."""
    return InfoItemSourceOut(
        id=str(src.id),
        info_source_id=str(src.info_source_id),
        url=url,
        is_active=src.deactivated_at is None,
        created_at=src.created_at,
        deactivated_at=src.deactivated_at,
    )


def info_item_rep_spec_to_out(airs: InfoItemRepSpec) -> InfoItemRepSpecOut:
    """Serialise an InfoItemRepSpec ORM row."""
    return InfoItemRepSpecOut(
        id=str(airs.id),
        rep_spec_id=str(airs.rep_spec_id),
        activated_at=airs.activated_at,
        deactivated_at=airs.deactivated_at,
        public_url=airs.public_url,
    )


def replication_command_to_out(v: CommandView) -> ReplicationCommandOut:
    """Serialise a replication command (archiver#748). Who asked is not in the API."""
    c = v.command
    return ReplicationCommandOut(
        command_id=c.command_id,
        state=c.state,
        reason=c.reason,
        detail=c.detail,
        source_revision_id=str(c.source_revision_id),
        captured_at=v.captured_at,
        destination=c.destination,
        public_url=c.public_url,
        issued_at=c.issued_at,
        closed_at=c.closed_at,
    )


def info_source_to_out(src: InfoSource) -> InfoSourceOut:
    """Serialise an InfoSource ORM row."""
    return InfoSourceOut(
        info_source_id=str(src.info_source_id),
        url=src.url,
        source_specs=src.source_specs,
        domain_name=src.domain_name,
        created_at=src.created_at,
        capture_policy=src.capture_policy,
        render=src.render,
        wait=src.wait,
    )


def fetch_discontinuity_to_out(row: FetchDiscontinuityRow) -> FetchDiscontinuityOut:
    """Serialise a fetch_discontinuities row (archiver#567): ids as strings, never an email."""

    def _id(value) -> str | None:
        return None if value is None else str(value)

    return FetchDiscontinuityOut(
        fetch_discontinuity_id=str(row.fetch_discontinuity_id),
        info_source_id=str(row.info_source_id),
        field=row.field,
        before_value=row.before_value,
        after_value=row.after_value,
        domain_name=row.domain_name,
        changed_at=row.changed_at,
        surface=row.surface,
        changed_by=_id(row.changed_by),
        changed_by_key=_id(row.changed_by_key),
    )


def kept_file_to_out(file: RevisionFile) -> KeptFileOut:
    """Serialise the raw file kept for a revision (archiver#714)."""
    return KeptFileOut(
        content_fingerprint=file.content_fingerprint,
        uri=file.uri,
        size_bytes=file.size_bytes,
        media_type=file.media_type,
        media_type_mismatch=file.media_type_mismatch,
    )


def source_revision_to_out(rev: SourceRevision, file: RevisionFile | None) -> SourceRevisionOut:
    """Serialise a SourceRevision ORM row and its kept file, if any."""
    return SourceRevisionOut(
        source_revision_id=str(rev.source_revision_id),
        info_source_id=str(rev.info_source_id),
        content_fingerprint=rev.content_fingerprint,
        captured_at=rev.captured_at,
        content_size_bytes=rev.content_size_bytes,
        content_media_type=rev.content_media_type,
        content_cache_uri=rev.content_cache_uri,
        content_cache_expires_at=rev.content_cache_expires_at,
        source_media_type=rev.source_media_type,
        spec_fingerprint=rev.spec_fingerprint,
        spec_match=rev.spec_match,
        spec_position=rev.spec_position,
        command_id=rev.command_id,
        file=None if file is None else kept_file_to_out(file),
    )


def source_version_to_out(
    rev: SourceRevision, *, current: bool, file: RevisionFile | None, public_urls: list[str]
) -> SourceVersionOut:
    """Serialise a SourceRevision as one of its source's versions (archiver#745)."""
    return SourceVersionOut(
        source_revision_id=str(rev.source_revision_id),
        info_source_id=str(rev.info_source_id),
        captured_at=rev.captured_at,
        current=current,
        content_fingerprint=rev.content_fingerprint,
        content_size_bytes=rev.content_size_bytes,
        content_media_type=rev.content_media_type,
        source_media_type=rev.source_media_type,
        file=None if file is None else kept_file_to_out(file),
        public_urls=public_urls,
    )


def rep_spec_to_out(spec: RepSpec) -> RepSpecOut:
    """Serialise a RepSpec ORM row."""
    return RepSpecOut(
        rep_spec_id=str(spec.rep_spec_id),
        provider=spec.provider,
        name=spec.name,
        schema_version=spec.schema_version,
        document=spec.document,
        created_at=spec.created_at,
        updated_at=spec.updated_at,
    )


def pm_organization_to_out(org: PmOrganization) -> InfoItemOrgOut:
    """Serialise a ``pm_organizations`` snapshot row."""
    return InfoItemOrgOut(
        pm_org_id=org.pm_org_id,
        name=org.name,
        acronym=org.acronym,
        active=org.active,
        archived_at=org.archived_at,
        succeeded_by=org.succeeded_by,
        merged_into=org.merged_into,
        renamed_from=org.renamed_from,
        renamed_at=org.renamed_at,
        missing_since=org.missing_since,
        checked_at=org.checked_at,
    )


def item_watch_to_out(watch: ItemWatch) -> InfoItemWatchOut:
    """Serialise an item's Status and what it is read from (archiver#745)."""
    reported = watch.reported
    return InfoItemWatchOut(
        status=watch.status,
        applied_active=reported.applied_active if reported else None,
        interval=watch.interval.interval,
        interval_source=watch.interval.tier,
        applied_interval=reported.applied_interval if reported else None,
        last_attempt_at=reported.last_attempt_at if reported else None,
        last_observed_at=reported.last_observed_at if reported else None,
        last_full_fetch_at=reported.last_full_fetch_at if reported else None,
        last_changed_at=watch.last_changed_at,
        health=reported.health if reported else None,
        health_reason=reported.health_reason if reported else None,
        health_status_code=reported.health_status_code if reported else None,
        reported_at=reported.occurred_at if reported else None,
    )


def info_item_to_out(
    item: InfoItem,
    sources: Sequence[tuple[InfoItemSource, str]] = (),
    rep_specs: list[InfoItemRepSpec] | None = None,
    base_url: str | None = None,
    org: PmOrganization | None = None,
    *,
    identifiers: list[IdentifierRow],
    watch: ItemWatch,
) -> InfoItemOut:
    """Serialise an InfoItem ORM row with optional related rows.

    ``base_url`` is :func:`~src.core.public_base_url.public_base_url`'s origin.

    ``sources`` pairs each binding with its InfoSource's ``url``.

    ``org`` is the item's ``pm_organizations`` row; the caller loads it.

    ``identifiers`` is required, so no route can answer with an item and
    silently drop them (archiver#661): ``identifiers_for`` loads a page's at once.
    So is ``watch`` (archiver#745), from ``item_status``.
    """
    item_id = str(item.info_item_id)
    dashboard_url = item_page_url(base_url, item_id) if base_url else None
    return InfoItemOut(
        info_item_id=item_id,
        name=item.name,
        description=item.description,
        owner=item.owner,
        rep_fields=item.rep_fields or {},
        pm_org_id=item.pm_org_id,
        org=pm_organization_to_out(org) if org is not None else None,
        watch_spec=item.watch_spec,
        watch_active=item.watch_active,
        watch=item_watch_to_out(watch),
        archived_at=item.archived_at,
        tags=list(item.tags or []),
        identifiers=[info_item_identifier_to_out(r) for r in identifiers],
        created_at=item.created_at,
        updated_at=item.updated_at,
        info_item_sources=[info_item_source_to_out(s, url) for s, url in sources],
        info_item_rep_specs=[info_item_rep_spec_to_out(r) for r in (rep_specs or [])],
        dashboard_url=dashboard_url,
    )


def processing_request_to_out(
    v: RequestView, *, inline: object = None, inline_reason: InlineReason | None = None
) -> ProcessingRequestOut:
    """Serialise a processing request, with its output inline when the route read it."""
    r = v.request
    output = None
    if r.state == "stored" and r.empty is not None:
        output = ProcessingOutputOut(
            empty=r.empty,
            digest=r.output_digest,
            uri=r.output_uri,
            size_bytes=r.output_size_bytes or 0,
            media_type=r.output_media_type or "",
            processor_version=r.processor_version,
            spec_fingerprint=r.fact_spec_fingerprint,
            spec_schema_version=r.spec_schema_version,
        )
    return ProcessingRequestOut(
        request_id=str(r.request_id),
        processor=r.processor,
        info_source_id=str(r.info_source_id),
        inputs=[ProcessInputOut(uri=i["uri"], digest=i["digest"]) for i in r.inputs],
        spec=r.spec,
        spec_fingerprint=r.spec_fingerprint,
        media_type=r.media_type,
        state=r.state,
        reason=r.reason,
        detail=r.detail,
        output=output,
        output_inline=inline,
        output_inline_reason=inline_reason,
        command_id=v.latest.command_id if v.latest else None,
        attempt=v.latest.attempt if v.latest else None,
        created_at=r.created_at,
        issued_at=r.issued_at,
        closed_at=r.closed_at,
    )
