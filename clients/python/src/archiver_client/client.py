"""``ArchiverClient`` — public facade.

Wraps a single httpx.AsyncClient with X-API-Key auth and exposes ergonomic
methods that dispatch to the generated openapi-python-client output for
typed request/response handling.

The generated package's naming is verbose (FastAPI default operation IDs),
so callers should use this wrapper instead of importing from
``archiver_client.generated`` directly.

Async-only. No sync facade.
"""

from __future__ import annotations

import datetime
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any

import attrs
import httpx

from archiver_client import tools as _tools
from archiver_client.errors import error_from_response
from archiver_client.generated.api.domains import (
    archive_domain_api_v1_domains_name_archive_post as _archive_domain,
)
from archiver_client.generated.api.domains import (
    delete_domain_api_v1_domains_name_delete as _delete_domain,
)
from archiver_client.generated.api.domains import (
    get_domain_api_v1_domains_name_get as _get_domain,
)
from archiver_client.generated.api.domains import (
    list_domains_api_v1_domains_get as _list_domains,
)
from archiver_client.generated.api.domains import (
    restore_domain_api_v1_domains_name_restore_post as _restore_domain,
)
from archiver_client.generated.api.domains import (
    upsert_domain_api_v1_domains_name_patch as _upsert_domain,
)
from archiver_client.generated.api.identifier_types import (
    create_identifier_type_api_v1_identifier_types_post as _create_identifier_type,
)
from archiver_client.generated.api.identifier_types import (
    list_identifier_types_api_v1_identifier_types_get as _list_identifier_types,
)
from archiver_client.generated.api.info_items import (
    add_identifier_api_v1_info_items_info_item_id_identifiers_post as _add_identifier,
)
from archiver_client.generated.api.info_items import (
    add_info_source_api_v1_info_items_info_item_id_info_sources_post as _add_info_source,
)
from archiver_client.generated.api.info_items import (
    add_rep_spec_assignment_api_v1_info_items_info_item_id_rep_spec_assignments_post as _add_rep_spec,
)
from archiver_client.generated.api.info_items import (
    archive_info_item_api_v1_info_items_info_item_id_archive_post as _archive_info_item,
)
from archiver_client.generated.api.info_items import (
    create_info_item_api_v1_info_items_post as _create_info_item,
)
from archiver_client.generated.api.info_items import (
    deactivate_info_source_binding_api_v1_info_items_info_item_id_info_sources_info_source_id_delete as _deactivate_info_source_binding,
)
from archiver_client.generated.api.info_items import (
    deactivate_rep_spec_assignment_api_v1_info_items_info_item_id_rep_spec_assignments_assignment_id_delete as _deactivate_rep_spec,
)
from archiver_client.generated.api.info_items import (
    delete_info_item_api_v1_info_items_info_item_id_delete as _delete_info_item,
)
from archiver_client.generated.api.info_items import (
    delete_temporal_profile_api_v1_info_items_info_item_id_temporal_profile_delete as _delete_temporal_profile,
)
from archiver_client.generated.api.info_items import (
    get_info_item_api_v1_info_items_info_item_id_get as _get_info_item,
)
from archiver_client.generated.api.info_items import (
    get_temporal_profile_api_v1_info_items_info_item_id_temporal_profile_get as _get_temporal_profile,
)
from archiver_client.generated.api.info_items import (
    list_info_items_api_v1_info_items_get as _list_info_items,
)
from archiver_client.generated.api.info_items import (
    patch_rep_spec_assignment_public_url_api_v1_info_items_info_item_id_rep_spec_assignments_assignment_id_patch as _patch_rep_spec_url,
)
from archiver_client.generated.api.info_items import (
    put_org_api_v1_info_items_info_item_id_org_put as _put_org,
)
from archiver_client.generated.api.info_items import (
    put_primary_source_api_v1_info_items_info_item_id_primary_source_put as _put_primary_source,
)
from archiver_client.generated.api.info_items import (
    put_rep_fields_api_v1_info_items_info_item_id_rep_fields_put as _put_rep_fields,
)
from archiver_client.generated.api.info_items import (
    put_tags_api_v1_info_items_info_item_id_tags_put as _put_tags,
)
from archiver_client.generated.api.info_items import (
    put_temporal_profile_api_v1_info_items_info_item_id_temporal_profile_put as _put_temporal_profile,
)
from archiver_client.generated.api.info_items import (
    put_watch_spec_api_v1_info_items_info_item_id_watch_spec_put as _put_watch_spec,
)
from archiver_client.generated.api.info_items import (
    remove_identifier_api_v1_info_items_info_item_id_identifiers_identifier_id_delete as _remove_identifier,
)
from archiver_client.generated.api.info_items import (
    restore_info_item_api_v1_info_items_info_item_id_restore_post as _restore_info_item,
)
from archiver_client.generated.api.info_sources import (
    create_info_source_route_api_v1_info_sources_post as _create_info_source,
)
from archiver_client.generated.api.info_sources import (
    get_info_source_api_v1_info_sources_info_source_id_get as _get_info_source,
)
from archiver_client.generated.api.info_sources import (
    list_info_source_fetch_discontinuities_api_v1_info_sources_info_source_id_fetch_discontinuities_get as _list_fetch_discontinuities,
)
from archiver_client.generated.api.info_sources import (
    list_info_source_revisions_api_v1_info_sources_info_source_id_revisions_get as _list_source_revisions,
)
from archiver_client.generated.api.info_sources import (
    list_info_sources_api_v1_info_sources_get as _list_info_sources,
)
from archiver_client.generated.api.info_sources import (
    patch_info_source_capture_policy_api_v1_info_sources_info_source_id_capture_policy_patch as _patch_capture_policy,
)
from archiver_client.generated.api.info_sources import (
    patch_info_source_render_api_v1_info_sources_info_source_id_render_patch as _patch_render,
)
from archiver_client.generated.api.info_sources import (
    patch_info_source_specs_api_v1_info_sources_info_source_id_source_specs_patch as _patch_info_source_specs,
)
from archiver_client.generated.api.media_preservations import (
    get_media_preservation_api_v1_info_items_info_item_id_media_preservations_preservation_id_get as _get_media_preservation,
)
from archiver_client.generated.api.media_preservations import (
    request_media_preservation_api_v1_info_items_info_item_id_media_preservations_post as _request_media_preservation,
)
from archiver_client.generated.api.notification_subscriptions import (
    create_notification_subscription_api_v1_notification_subscriptions_post as _create_subscription,
)
from archiver_client.generated.api.notification_subscriptions import (
    delete_notification_subscription_api_v1_notification_subscriptions_subscription_id_delete as _delete_subscription,
)
from archiver_client.generated.api.notification_subscriptions import (
    get_notification_subscription_api_v1_notification_subscriptions_subscription_id_get as _get_subscription,
)
from archiver_client.generated.api.notification_subscriptions import (
    list_notification_subscriptions_api_v1_notification_subscriptions_get as _list_subscriptions,
)
from archiver_client.generated.api.notification_subscriptions import (
    update_notification_subscription_api_v1_notification_subscriptions_subscription_id_patch as _update_subscription,
)
from archiver_client.generated.api.processing_requests import (
    get_processing_request_api_v1_processing_requests_request_id_get as _get_processing_request,
)
from archiver_client.generated.api.processing_requests import (
    request_processing_api_v1_processing_requests_post as _request_processing,
)
from archiver_client.generated.api.rep_specs import (
    create_rep_spec_route_api_v1_rep_specs_post as _create_rep_spec,
)
from archiver_client.generated.api.rep_specs import (
    get_rep_spec_api_v1_rep_specs_rep_spec_id_get as _get_rep_spec,
)
from archiver_client.generated.api.rep_specs import (
    list_rep_specs_api_v1_rep_specs_get as _list_rep_specs,
)
from archiver_client.generated.api.rep_specs import (
    patch_rep_spec_api_v1_rep_specs_rep_spec_id_patch as _patch_rep_spec,
)
from archiver_client.generated.api.replication import (
    get_rep_spec_assignment_api_v1_info_items_info_item_id_rep_spec_assignments_assignment_id_get as _get_rep_spec_assignment,
)
from archiver_client.generated.api.replication import (
    replicate_assignment_api_v1_info_items_info_item_id_rep_spec_assignments_assignment_id_replicate_post as _replicate_assignment,
)
from archiver_client.generated.api.retrievals import (
    get_retrieval_api_v1_info_items_info_item_id_retrievals_retrieval_id_get as _get_retrieval,
)
from archiver_client.generated.api.retrievals import (
    list_retrievals_api_v1_info_items_info_item_id_retrievals_get as _list_retrievals,
)
from archiver_client.generated.api.retrievals import (
    request_retrieval_api_v1_info_items_info_item_id_retrievals_post as _request_retrieval,
)
from archiver_client.generated.api.source_revisions import (
    create_source_revision_api_v1_source_revisions_post as _create_source_revision,
)
from archiver_client.generated.api.source_revisions import (
    get_source_revision_api_v1_source_revisions_source_revision_id_get as _get_source_revision,
)
from archiver_client.generated.api.source_revisions import (
    patch_source_revision_api_v1_source_revisions_source_revision_id_patch as _patch_source_revision,
)
from archiver_client.generated.client import AuthenticatedClient
from archiver_client.generated.models.capture_policy import CapturePolicy
from archiver_client.generated.models.capture_wait_policy import CaptureWaitPolicy
from archiver_client.generated.models.domain_out import DomainOut
from archiver_client.generated.models.domain_patch import DomainPatch
from archiver_client.generated.models.domain_patch_default_watch_spec_type_0 import (
    DomainPatchDefaultWatchSpecType0,
)
from archiver_client.generated.models.identifier_type_create import IdentifierTypeCreate
from archiver_client.generated.models.identifier_type_out import IdentifierTypeOut
from archiver_client.generated.models.info_item_create import InfoItemCreate
from archiver_client.generated.models.info_item_create_initial_source_specs_type_0_item import (
    InfoItemCreateInitialSourceSpecsType0Item,
)
from archiver_client.generated.models.info_item_create_rep_fields import InfoItemCreateRepFields
from archiver_client.generated.models.info_item_identifier_in import InfoItemIdentifierIn
from archiver_client.generated.models.info_item_identifier_out import InfoItemIdentifierOut
from archiver_client.generated.models.info_item_org_put import InfoItemOrgPut
from archiver_client.generated.models.info_item_out import InfoItemOut
from archiver_client.generated.models.info_item_primary_source_put import (
    InfoItemPrimarySourcePut,
)
from archiver_client.generated.models.info_item_rep_fields_put import InfoItemRepFieldsPut
from archiver_client.generated.models.info_item_rep_fields_put_rep_fields import (
    InfoItemRepFieldsPutRepFields,
)
from archiver_client.generated.models.info_item_rep_spec_assigned_out import (
    InfoItemRepSpecAssignedOut,
)
from archiver_client.generated.models.info_item_rep_spec_create import InfoItemRepSpecCreate
from archiver_client.generated.models.info_item_rep_spec_detail_out import (
    InfoItemRepSpecDetailOut,
)
from archiver_client.generated.models.info_item_rep_spec_out import InfoItemRepSpecOut
from archiver_client.generated.models.info_item_rep_spec_public_url_patch import (
    InfoItemRepSpecPublicUrlPatch,
)
from archiver_client.generated.models.info_item_source_create import InfoItemSourceCreate
from archiver_client.generated.models.info_item_source_out import InfoItemSourceOut
from archiver_client.generated.models.info_item_tags_put import InfoItemTagsPut
from archiver_client.generated.models.info_item_watch_spec_put import InfoItemWatchSpecPut
from archiver_client.generated.models.info_item_watch_spec_put_document import (
    InfoItemWatchSpecPutDocument,
)
from archiver_client.generated.models.info_source_capture_policy_patch import (
    InfoSourceCapturePolicyPatch,
)
from archiver_client.generated.models.info_source_create import InfoSourceCreate
from archiver_client.generated.models.info_source_create_source_specs_item import (
    InfoSourceCreateSourceSpecsItem,
)
from archiver_client.generated.models.info_source_out import InfoSourceOut
from archiver_client.generated.models.info_source_patch import InfoSourcePatch
from archiver_client.generated.models.info_source_patch_source_specs_item import (
    InfoSourcePatchSourceSpecsItem,
)
from archiver_client.generated.models.info_source_render_patch import InfoSourceRenderPatch
from archiver_client.generated.models.info_source_render_patch_render import (
    InfoSourceRenderPatchRender,
)
from archiver_client.generated.models.list_notification_subscriptions_api_v1_notification_subscriptions_get_scope_type_0 import (
    ListNotificationSubscriptionsApiV1NotificationSubscriptionsGetScopeType0 as _SubscriptionScope,
)
from archiver_client.generated.models.media_preservation_create import MediaPreservationCreate
from archiver_client.generated.models.media_preservation_create_kind_type_0 import (
    MediaPreservationCreateKindType0,
)
from archiver_client.generated.models.media_preservation_create_outputs_item import (
    MediaPreservationCreateOutputsItem,
)
from archiver_client.generated.models.media_preservation_out import MediaPreservationOut
from archiver_client.generated.models.notification_subscription_create import (
    NotificationSubscriptionCreate,
)
from archiver_client.generated.models.notification_subscription_out import (
    NotificationSubscriptionOut,
)
from archiver_client.generated.models.notification_subscription_patch import (
    NotificationSubscriptionPatch,
)
from archiver_client.generated.models.page_domain_out import PageDomainOut
from archiver_client.generated.models.page_fetch_discontinuity_out import (
    PageFetchDiscontinuityOut,
)
from archiver_client.generated.models.page_identifier_type_out import PageIdentifierTypeOut
from archiver_client.generated.models.page_info_item_out import PageInfoItemOut
from archiver_client.generated.models.page_info_source_out import PageInfoSourceOut
from archiver_client.generated.models.page_notification_subscription_out import (
    PageNotificationSubscriptionOut,
)
from archiver_client.generated.models.page_rep_spec_out import PageRepSpecOut
from archiver_client.generated.models.page_retrieval_out import PageRetrievalOut
from archiver_client.generated.models.page_source_version_out import PageSourceVersionOut
from archiver_client.generated.models.processing_request_create import ProcessingRequestCreate
from archiver_client.generated.models.processing_request_create_processor import (
    ProcessingRequestCreateProcessor,
)
from archiver_client.generated.models.processing_request_create_spec_type_0 import (
    ProcessingRequestCreateSpecType0,
)
from archiver_client.generated.models.processing_request_out import ProcessingRequestOut
from archiver_client.generated.models.rep_spec_assignment_create import RepSpecAssignmentCreate
from archiver_client.generated.models.rep_spec_create import RepSpecCreate
from archiver_client.generated.models.rep_spec_create_document import RepSpecCreateDocument
from archiver_client.generated.models.rep_spec_out import RepSpecOut
from archiver_client.generated.models.rep_spec_patch import RepSpecPatch
from archiver_client.generated.models.rep_spec_patch_document_type_0 import (
    RepSpecPatchDocumentType0,
)
from archiver_client.generated.models.replicate_request import ReplicateRequest
from archiver_client.generated.models.replication_command_out import ReplicationCommandOut
from archiver_client.generated.models.retrieval_create import RetrievalCreate
from archiver_client.generated.models.retrieval_out import RetrievalOut
from archiver_client.generated.models.source_revision_cache_patch import SourceRevisionCachePatch
from archiver_client.generated.models.source_revision_create import SourceRevisionCreate
from archiver_client.generated.models.source_revision_out import SourceRevisionOut
from archiver_client.generated.models.temporal_profile_out import TemporalProfileOut
from archiver_client.generated.models.temporal_profile_put import TemporalProfilePut
from archiver_client.generated.types import UNSET, Unset

_API_KEY_HEADER = "X-API-Key"
# Keyword arguments the generated client passes to httpx.AsyncClient itself: one
# more in ``httpx_args`` would be a TypeError on the first request, not here.
_RESERVED_HTTPX_ARGS = frozenset(
    {"base_url", "cookies", "headers", "timeout", "verify", "follow_redirects"}
)


def _extra_headers(headers: Mapping[str, str] | None) -> dict[str, str]:
    """Copy a caller's headers, refusing any that would displace ``X-API-Key``."""
    extra = dict(headers or {})
    if any(name.lower() == _API_KEY_HEADER.lower() for name in extra):
        raise ValueError(f"headers must not set {_API_KEY_HEADER}; pass api_key instead")
    return extra


def _extra_httpx_args(httpx_args: Mapping[str, Any] | None) -> dict[str, Any]:
    """Copy a caller's ``httpx.AsyncClient`` arguments, refusing ones the client sets."""
    extra = dict(httpx_args or {})
    clashes = sorted(_RESERVED_HTTPX_ARGS.intersection(extra))
    if clashes:
        raise ValueError(
            f"httpx_args must not set {', '.join(clashes)}; ArchiverClient sets them itself"
        )
    return extra


class ArchiverClient:
    """Async client for the Archiver service.

    ``headers`` and ``httpx_args`` (5.25.0, archiver#665) serve an off-VM caller:
    ``headers`` rides every request (the exe.dev proxy's
    ``X-Exedev-Authorization``), and ``httpx_args`` reaches the
    ``httpx.AsyncClient`` constructor (``transport=`` an
    ``httpx.AsyncBaseTransport`` for the caller's own retry policy). Both are
    copied. Neither may displace what the client sets itself: a header named
    ``X-API-Key`` in any case, or an ``httpx_args`` key among ``base_url``,
    ``cookies``, ``headers``, ``timeout``, ``verify`` and ``follow_redirects``,
    raises ``ValueError``. ``repr`` shows no header value.
    """

    def __init__(
        self,
        *,
        base_url: str,
        api_key: str,
        timeout: float = 10.0,
        cache_ttl_seconds: float = 60.0,
        headers: Mapping[str, str] | None = None,
        httpx_args: Mapping[str, Any] | None = None,
    ) -> None:
        extra_headers = _extra_headers(headers)
        extra_httpx_args = _extra_httpx_args(httpx_args)
        self._base_url = base_url.rstrip("/")
        self._api_key = api_key
        self._mask = (api_key[:3] + "***") if api_key else "***"
        self._cache_ttl_seconds = cache_ttl_seconds
        self._gen_client = AuthenticatedClient(
            base_url=self._base_url,
            token=api_key,
            auth_header_name=_API_KEY_HEADER,
            prefix="",
            headers=extra_headers,
            timeout=httpx.Timeout(timeout),
            httpx_args=extra_httpx_args,
            raise_on_unexpected_status=False,
        )

    def __repr__(self) -> str:
        return f"ArchiverClient(base_url={self._base_url!r}, api_key={self._mask!r})"

    async def __aenter__(self) -> ArchiverClient:
        await self._gen_client.__aenter__()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self._gen_client.__aexit__(exc_type, exc, tb)

    async def aclose(self) -> None:
        """Close the underlying generated client (mirrors ``async with`` exit)."""
        await self._gen_client.__aexit__(None, None, None)

    # --- InfoItem endpoints ---

    async def create_info_item(
        self,
        *,
        name: str,
        description: str | None = None,
        owner: str | None = None,
        rep_fields: dict | None = None,
        initial_url: str | None = None,
        initial_source_specs: list[dict] | None = None,
        initial_rep_spec_assignments: list[dict] | None = None,
        pm_org_id: str | None = None,
        identifiers: list[dict] | None = None,
        watch_active: bool | None = None,
    ) -> InfoItemOut:
        """Create a new InfoItem.

        ``identifiers`` (5.24.0, archiver#661) attaches ``{"type_slug", "value"}``
        pairs at create; a key the server would not read raises ``ValueError``
        before sending. A value a one-item type's other holder has raises
        ``Conflict`` (409 ``identifier_taken``, ``data["holder_info_item_id"]``);
        an unknown slug or a value off the type's pattern raises
        ``ValidationError``. Look up first with
        :meth:`find_info_item_by_identifier` to make a re-run harmless.
        ``watch_active=False`` creates the item not watched, so Watcher never
        schedules it; omitted keeps the server's "no opinion yet".

        ``initial_url`` and ``initial_source_specs`` atomically create a primary
        InfoSource alongside the InfoItem; ``initial_source_specs=[]`` makes it a
        not-extracted, never-announced source, for a URL-only media item
        (archiver#696). Omitting it with ``initial_url`` is a 422. ``initial_rep_spec_assignments``
        atomically creates RepSpec assignment rows. ``pm_org_id`` links a Power
        Map org, fetched at create; ``rep_fields`` may then not carry
        ``org.title``/``org.acronym``, and Power Map unreachable raises
        ``ServerError`` (503). A listed RepSpec whose document fails validation
        raises ``ValidationError`` (422, ``code="rep_spec_invalid"``). On
        validation failure, no rows are persisted.
        """
        body = InfoItemCreate(name=name, description=description, owner=owner)
        if rep_fields is not None:
            body.rep_fields = InfoItemCreateRepFields.from_dict(rep_fields)
        if pm_org_id is not None:
            body.pm_org_id = pm_org_id
        if initial_url is not None:
            body.initial_url = initial_url
        if initial_source_specs is not None:
            body.initial_source_specs = [
                InfoItemCreateInitialSourceSpecsType0Item.from_dict(s) for s in initial_source_specs
            ]
        if initial_rep_spec_assignments is not None:
            body.initial_rep_spec_assignments = [
                RepSpecAssignmentCreate.from_dict(a) for a in initial_rep_spec_assignments
            ]
        if identifiers is not None:
            for ident in identifiers:
                _refuse_unsendable(InfoItemIdentifierIn, ident, "send an identifier")
            body.identifiers = [InfoItemIdentifierIn.from_dict(i) for i in identifiers]
        if watch_active is not None:
            body.watch_active = watch_active
        response = await _create_info_item.asyncio_detailed(client=self._gen_client, body=body)
        return _unwrap(response)

    async def list_info_items(
        self,
        *,
        limit: int | None = None,
        offset: int | None = None,
        archived: bool | None = None,
        identifier_type: str | None = None,
        identifier_value: str | None = None,
        url: str | None = None,
        domain_name: str | None = None,
        watch_active: bool | None = None,
        status: str | None = None,
    ) -> PageInfoItemOut:
        """List InfoItems as a paginated envelope.

        Four filters (5.33.0, archiver#745) combine with the rest: ``url`` and
        ``domain_name`` match each item's current source; ``watch_active=False``
        keeps items switched off, ``True`` all the others; ``status`` is a
        ``watch.status`` key, such as ``"unhealthy"``. An unknown ``status``, or a
        ``url`` with no scheme or host, raises ``ValidationError``.

        ``identifier_type`` + ``identifier_value`` (5.24.0, archiver#661), both
        or neither, narrow it to the items holding that identifier; an unknown
        slug raises ``ValidationError``.

        ``limit`` and ``offset`` are forwarded to the server when set; omit to
        accept server defaults (limit=100, offset=0). Server caps ``limit`` at
        500. ``archived`` filters on the watch's archived state (archiver#361);
        omitted returns both. The returned ``PageInfoItemOut`` carries
        ``items``, ``has_more``, ``limit``, and ``offset``.
        """
        response = await _list_info_items.asyncio_detailed(
            client=self._gen_client,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
            archived=UNSET if archived is None else archived,
            identifier_type=UNSET if identifier_type is None else identifier_type,
            identifier_value=UNSET if identifier_value is None else identifier_value,
            url_query=UNSET if url is None else url,
            domain_name=UNSET if domain_name is None else domain_name,
            watch_active=UNSET if watch_active is None else watch_active,
            # The plain string: the server refuses an unknown key, and a newer
            # server's key still works from this SDK.
            status=UNSET if status is None else status,
        )
        return _unwrap(response)

    async def find_info_item_by_identifier(
        self, identifier_type: str, identifier_value: str
    ) -> InfoItemOut | None:
        """The one InfoItem holding (``identifier_type``, ``identifier_value``), or None.

        For a one-item type such as ``co_ulid``, the register-once idiom: look
        up, and create only on None (archiver#661, 5.24.0). Raises ``ValueError``
        when several items hold it, which only a repeatable type allows: use
        :meth:`list_info_items` for those. An archived holder counts: it still
        holds the value, so a create would be refused ``identifier_taken``.
        """
        page = await self.list_info_items(
            limit=2, identifier_type=identifier_type, identifier_value=identifier_value
        )
        if len(page.items) > 1:
            raise ValueError(
                f"several InfoItems hold {identifier_type}={identifier_value!r}; "
                "use list_info_items for a repeatable identifier type"
            )
        return page.items[0] if page.items else None

    async def add_identifier(
        self, info_item_id: str, *, type_slug: str, value: str
    ) -> InfoItemIdentifierOut:
        """Attach one identifier to an InfoItem (archiver#661, 5.24.0).

        Idempotent: a pair the item already holds answers with that row. Raises
        ``Conflict`` for a value another item holds (``identifier_taken``,
        ``data["holder_info_item_id"]``) or a second value of a one-value type
        (``identifier_conflict``, ``data["existing_value"]``), ``ValidationError``
        for an unknown slug or a value off the pattern, ``NotFound`` for no item.
        """
        response = await _add_identifier.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            body=InfoItemIdentifierIn(type_slug=type_slug, value=value),
        )
        return _unwrap(response)

    async def remove_identifier(self, info_item_id: str, identifier_id: str) -> None:
        """Remove one of an InfoItem's identifiers by its row id (archiver#661, 5.24.0).

        An immutable type's (``co_ulid``'s) raises ``Conflict``
        (``identifier_locked``): only deleting the item frees it.
        """
        response = await _remove_identifier.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, identifier_id=identifier_id
        )
        _unwrap_no_content(response)

    async def request_retrieval(self, info_item_id: str, *, refresh: bool = False) -> RetrievalOut:
        """Ask for an InfoItem's active source to be fetched and its file kept (archiver#714, 5.31.0).

        Watched or not. Registering an item asks already, so this is for asking
        again. Returns a ``kept`` retrieval with the source's newest kept file,
        whoever fetched it; with none kept yet, the unfinished retrieval or a new one.
        ``refresh`` fetches again, unless one is already open. Poll :meth:`get_retrieval` for the outcome. Raises ``ValidationError`` for a
        refusal (``errors[0]["code"]``: ``no_source``, ``not_extracted``,
        ``item_archived``, ``domain_suspended``), ``NotFound`` for no item.
        """
        response = await _request_retrieval.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            body=RetrievalCreate(refresh=refresh),
        )
        return _unwrap(response)

    async def get_retrieval(self, info_item_id: str, retrieval_id: str) -> RetrievalOut:
        """Read one of an InfoItem's retrievals (archiver#714, 5.31.0).

        ``state`` runs ``queued``, ``requested``, ``retrieved``, ``kept``, or ends at
        ``failed`` (``reason`` and ``http_status`` say why), ``abandoned`` or
        ``superseded``. ``file`` is the raw file, null until ``kept``. ``NotFound``
        when absent.
        """
        response = await _get_retrieval.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, retrieval_id=retrieval_id
        )
        return _unwrap(response)

    async def list_retrievals(
        self, info_item_id: str, *, limit: int | None = None, offset: int | None = None
    ) -> PageRetrievalOut:
        """List an InfoItem's retrievals, newest first (archiver#714, 5.31.0).

        Every source it has had. ``limit`` and ``offset`` default to the server's
        (100, 0; at most 500). ``NotFound`` for no item.
        """
        response = await _list_retrievals.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    async def request_media_preservation(
        self,
        info_item_id: str,
        *,
        outputs: Sequence[str],
        kind: str | None = None,
        info_source_id: str | None = None,
        refresh: bool = False,
    ) -> MediaPreservationOut:
        """Ask Archiver to preserve an InfoItem's media (archiver#662, 5.26.0).

        ``outputs`` names any of ``full``, ``audio_track``, ``audio_rendition``,
        ``analysis-audio/1``; ``kind`` (``video``/``audio``) is required with
        ``full``. Returns the new preservation, or an existing one that already
        answers (an open one, or a stored one unless ``refresh``). Poll
        :meth:`get_media_preservation` for the outcome. Raises ``ValueError`` for
        an unknown output or kind before sending, ``ValidationError`` for a
        refusal (``errors[0].code``: ``kind_required``, ``no_source``,
        ``no_media_assignment``, ...), ``NotFound`` for no item.
        """
        body = MediaPreservationCreate(
            outputs=[MediaPreservationCreateOutputsItem(o) for o in outputs],
            kind=UNSET if kind is None else MediaPreservationCreateKindType0(kind),
            info_source_id=UNSET if info_source_id is None else info_source_id,
            refresh=refresh,
        )
        response = await _request_media_preservation.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    async def get_media_preservation(
        self, info_item_id: str, preservation_id: str
    ) -> MediaPreservationOut:
        """Read one of an InfoItem's media preservations (archiver#662, 5.26.0).

        ``state`` is ``queued``, ``requested``, ``stored``, ``failed`` or
        ``abandoned``; ``outputs`` holds one entry per requested output, its
        ``status`` null until Replicator reports it. ``kind_mismatch`` (5.28.0,
        archiver#699) names how the stored outputs contradict the requested
        ``kind``, else null; unset from a server before it. Each output's
        ``kept_uri`` (5.29.0, archiver#700) is its copy in Replicator's permanent
        store, null when none was kept. ``NotFound`` when absent.
        """
        response = await _get_media_preservation.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, preservation_id=preservation_id
        )
        return _unwrap(response)

    async def request_processing(
        self,
        processor: str,
        *,
        inputs: Sequence[str],
        spec: Mapping[str, Any] | None = None,
    ) -> ProcessingRequestOut:
        """Ask Archiver to run a media processor over recorded inputs (archiver#662, 5.27.0).

        ``processor`` is ``audio_features`` (one input: the digest of a stored
        ``analysis-audio/1`` copy) or ``align`` (two, reference then target: each the
        ``output.digest`` of a stored ``audio_features`` request). ``spec`` is the
        processor's co-core spec, integers only; omitted fields take their defaults.
        Returns the new request, or one that already answers (the cache). Poll
        :meth:`get_processing_request` for the outcome. Raises ``ValueError`` for an
        unknown processor before sending, ``ValidationError`` for a refusal
        (``errors[0].code``: ``unknown_input``, ``invalid_inputs``, ``invalid_spec``).
        """
        body = ProcessingRequestCreate(
            processor=ProcessingRequestCreateProcessor(processor),
            inputs=list(inputs),
            spec=UNSET if spec is None else ProcessingRequestCreateSpecType0.from_dict(dict(spec)),
        )
        response = await _request_processing.asyncio_detailed(client=self._gen_client, body=body)
        return _unwrap(response)

    async def get_processing_request(self, request_id: str) -> ProcessingRequestOut:
        """Read a processing request (archiver#662, 5.27.0).

        ``state`` is ``queued``, ``requested``, ``stored``, ``failed`` or
        ``abandoned``; ``output`` is set once stored. A stored JSON output (an
        alignment) of at most 1 MiB comes back parsed in ``output_inline``; otherwise
        ``output_inline_reason`` says why not. ``NotFound`` when absent.
        """
        response = await _get_processing_request.asyncio_detailed(
            client=self._gen_client, request_id=request_id
        )
        return _unwrap(response)

    async def list_identifier_types(
        self, *, limit: int | None = None, offset: int | None = None
    ) -> PageIdentifierTypeOut:
        """The identifier-type catalog by slug (archiver#661, 5.24.0): ``co_ulid`` is seeded."""
        response = await _list_identifier_types.asyncio_detailed(
            client=self._gen_client,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    async def create_identifier_type(
        self,
        *,
        slug: str,
        display_name: str,
        full_name: str,
        one_item_per_value: bool = False,
        one_value_per_item: bool = False,
        immutable: bool = False,
        value_pattern: str | None = None,
    ) -> IdentifierTypeOut:
        """Add an identifier type; needs an ``admin`` key (archiver#661, 5.24.0).

        A taken slug raises ``Conflict``; a malformed slug or a pattern that does
        not compile raises ``ValidationError``.
        """
        body = IdentifierTypeCreate(
            slug=slug,
            display_name=display_name,
            full_name=full_name,
            one_item_per_value=one_item_per_value,
            one_value_per_item=one_value_per_item,
            immutable=immutable,
        )
        if value_pattern is not None:
            body.value_pattern = value_pattern
        response = await _create_identifier_type.asyncio_detailed(
            client=self._gen_client, body=body
        )
        return _unwrap(response)

    async def get_info_item(
        self, info_item_id: str, *, include_deactivated: bool = False
    ) -> InfoItemOut:
        """Fetch a single InfoItem by ID.

        Pass ``include_deactivated=True`` to also include previous primaries and
        other deactivated source bindings in ``info_item_sources``.
        """
        response = await _get_info_item.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            include_deactivated=include_deactivated,
        )
        return _unwrap(response)

    async def delete_info_item(self, info_item_id: str) -> None:
        """Delete an InfoItem, cascading its bindings and RepSpec assignments.

        The registry's only exit for an InfoItem (archiver#141) — it exists so
        that leaving the registry has a transactional home, since the announced
        form of "gone" is a ``revoked`` tombstone that must be written in the
        deletion's own transaction. The InfoSource and its SourceRevisions are
        untouched: the physical layer is shared.

        404 on an already-deleted item rather than a silent success.
        """
        response = await _delete_info_item.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id
        )
        _unwrap_no_content(response)

    async def set_rep_fields(
        self,
        info_item_id: str,
        rep_fields: dict[str, Any],
        *,
        allow_destination_change: bool = False,
    ) -> InfoItemOut:
        """Replace an InfoItem's whole ``rep_fields`` bag (not a merge).

        Checked against every active RepSpec assignment before it is stored;
        any refusal leaves the stored bag unchanged. Raises ``NotFound``,
        ``ValidationError`` (422: not Rep Fields v1, ``code="rep_fields_invalid"``;
        or it would break an assignment, ``rep_fields_incomplete`` /
        ``rep_fields_unrenderable``, every one named in ``data.refusals``), or
        ``Conflict`` (409, ``rep_fields_moves_destination``: valid, but an
        assignment would render to a new path from now on; ``data.moves`` holds
        each path before and after - pass ``allow_destination_change=True`` to
        store it anyway).
        """
        body = InfoItemRepFieldsPut(
            rep_fields=InfoItemRepFieldsPutRepFields.from_dict(rep_fields),
            allow_destination_change=allow_destination_change,
        )
        response = await _put_rep_fields.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    async def set_watch_spec(self, info_item_id: str, document: dict[str, Any]) -> InfoItemOut:
        """Replace an InfoItem's own cadence document, a WatchSpec v1 (not a merge).

        Omitting ``interval`` makes the item inherit: its host's default cadence,
        else Watcher's. The announcement carries the resolved interval, so the
        returned ``watch_spec`` is the item's own document, not what was
        announced. Raises ``NotFound`` or ``ValidationError`` (422, the stored
        document unchanged).
        """
        body = InfoItemWatchSpecPut(document=InfoItemWatchSpecPutDocument.from_dict(document))
        response = await _put_watch_spec.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    async def set_tags(self, info_item_id: str, tags: list[str]) -> InfoItemOut:
        """Replace an InfoItem's whole tag set (archiver#362); ``[]`` clears it.

        Stored stripped, exactly de-duplicated and sorted, so the returned
        ``tags`` may differ from what was sent. Raises ``NotFound``, or
        ``ValidationError`` (422: an empty tag, one over 255 characters or
        holding a comma or control character, or over 32 tags; nothing stored).
        """
        response = await _put_tags.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            body=InfoItemTagsPut(tags=list(tags)),
        )
        return _unwrap(response)

    async def archive_info_item(self, info_item_id: str) -> InfoItemOut:
        """Archive an InfoItem's watch; it is announced inactive (archiver#361).

        The item keeps its own ``watch_active``, which ``restore_info_item``
        returns it to. Idempotent: an archived item keeps its first
        ``archived_at``. Raises ``NotFound``.
        """
        response = await _archive_info_item.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id
        )
        return _unwrap(response)

    async def restore_info_item(self, info_item_id: str) -> InfoItemOut:
        """Clear an InfoItem's archive; it is announced with its own ``watch_active``.

        An unwatched item stays unwatched. A no-op on an item that is not archived.
        Raises ``NotFound``.
        """
        response = await _restore_info_item.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id
        )
        return _unwrap(response)

    async def get_temporal_profile(self, info_item_id: str) -> TemporalProfileOut:
        """An InfoItem's temporal profile (archiver#365). Raises ``NotFound`` when the
        item or its profile is missing."""
        response = await _get_temporal_profile.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id
        )
        return _unwrap(response)

    async def set_temporal_profile(
        self, info_item_id: str, profile: dict[str, Any]
    ) -> TemporalProfileOut:
        """Create or replace an InfoItem's temporal profile (the whole document).

        ``profile`` is the ``TemporalProfilePut`` body: ``profile_type``,
        ``reference_date`` or ``date_range_start``/``date_range_end`` (ISO
        dates, UTC days), ``rules``, ``post_action``, optional ``is_active``.
        Evaluated for today on write: ``resolved_interval`` is what the item now
        announces at the top of its cadence. Every write re-arms the
        post-action, so a window that has already ended is refused. Raises
        ``NotFound`` or ``ValidationError`` (422, nothing stored).
        """
        response = await _put_temporal_profile.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            body=TemporalProfilePut.from_dict(profile),
        )
        return _unwrap(response)

    async def delete_temporal_profile(self, info_item_id: str) -> None:
        """Delete an InfoItem's temporal profile; the item's own or its host's
        cadence takes over. Raises ``NotFound``."""
        response = await _delete_temporal_profile.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id
        )
        _unwrap_no_content(response)

    async def set_org(
        self,
        info_item_id: str,
        pm_org_id: str | None,
        *,
        allow_destination_change: bool = False,
    ) -> InfoItemOut:
        """Link an InfoItem to a Power Map org, or unlink it with ``None``.

        Linking fetches the org from Power Map and snapshots it; the item's
        ``org.title``/``org.acronym`` then come from the org (stored copies are
        dropped). Unlinking writes the org's values back into ``rep_fields`` so
        no path moves. Raises ``NotFound``, ``ServerError`` (503: Power Map not
        configured or unreachable; ``data.reason``), ``ValidationError`` (422:
        ``pm_org_not_found`` / ``pm_org_unnamed``, or an assignment would break,
        ``data.refusals``), or ``Conflict`` (409, ``rep_fields_moves_destination``;
        ``data.moves`` - pass ``allow_destination_change=True`` to store it).
        """
        body = InfoItemOrgPut(
            pm_org_id=pm_org_id, allow_destination_change=allow_destination_change
        )
        response = await _put_org.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    # --- RepSpec assignment endpoints ---

    async def assign_rep_spec(
        self,
        info_item_id: str,
        rep_spec_id: str,
        *,
        activated_at: datetime.datetime | None = None,
        replicate_now: bool = False,
    ) -> InfoItemRepSpecAssignedOut:
        """Assign a RepSpec to an InfoItem.

        **Assigning alone copies nothing until the item's next version.**
        ``replicate_now`` also copies the current one (archiver#748, 5.32.0), a
        permanent public write. A refused copy raises nothing, because the assignment
        stands: read ``.replicate_now`` on the result (``outcome``, ``code``,
        ``command``).

        ``activated_at`` defaults to now() when omitted. Raises ``NotFound``
        (unknown item or spec), ``Conflict`` (409: the spec is already actively
        assigned to this item; ``data.existing_assignment_id`` names it -
        deactivate it first), or ``ValidationError`` (422: the spec's document
        fails validation, ``code="rep_spec_invalid"``, paths under ``/document``;
        ``rep_fields`` lacks a required field, ``code="rep_fields_incomplete"``;
        or cannot render the spec's ``path_template``,
        ``code="rep_fields_unrenderable"``).
        """
        body = InfoItemRepSpecCreate(
            rep_spec_id=rep_spec_id,
            activated_at=activated_at if activated_at is not None else UNSET,
            replicate_now=True if replicate_now else UNSET,
        )
        response = await _add_rep_spec.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    async def replicate_assignment(
        self, info_item_id: str, assignment_id: str, *, refresh: bool = False
    ) -> ReplicationCommandOut:
        """Copy an item's current version to an assignment's destination now (archiver#748, 5.32.0).

        **The copy is permanent and public.** Safe to repeat: a version already stored
        there, or whose command is still open, returns that command and issues nothing.
        ``refresh`` sends a stored version again: it puts back a missing file and never
        replaces one (different bytes there end in ``failed`` with
        ``destination_conflict``). Poll :meth:`get_rep_spec_assignment`
        with the command's id for the outcome. Raises ``ValidationError`` for a refusal
        (``errors[0]["code"]``: ``no_revision``, ``media_assignment``,
        ``blob_expired_locally``, ``destination_collision``, ...), ``NotFound`` when the
        item has no such assignment.
        """
        response = await _replicate_assignment.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            assignment_id=assignment_id,
            body=ReplicateRequest(refresh=refresh),
        )
        return _unwrap(response)

    async def get_rep_spec_assignment(
        self, info_item_id: str, assignment_id: str, *, command_id: str | None = None
    ) -> InfoItemRepSpecDetailOut:
        """Read one RepSpec assignment with its latest command (archiver#748, 5.32.0).

        ``command.state`` runs from ``requested`` to ``complete`` (stored at
        ``command.public_url``), ``failed``, ``abandoned`` or ``skipped``. A
        ``requested`` one with a ``reason`` is being retried. A new version issues its
        own command, which is then the latest: pass ``command_id`` to keep following
        yours. ``NotFound`` when either is absent.
        """
        response = await _get_rep_spec_assignment.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            assignment_id=assignment_id,
            command_id=UNSET if command_id is None else command_id,
        )
        return _unwrap(response)

    async def deactivate_rep_spec_assignment(self, info_item_id: str, assignment_id: str) -> None:
        """Deactivate (soft-delete) a RepSpec assignment."""
        response = await _deactivate_rep_spec.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            assignment_id=assignment_id,
        )
        _unwrap_no_content(response)

    async def set_public_url(
        self, info_item_id: str, assignment_id: str, public_url: str
    ) -> InfoItemRepSpecOut:
        """Write the provider-native public URL back to a RepSpec assignment."""
        body = InfoItemRepSpecPublicUrlPatch(public_url=public_url)
        response = await _patch_rep_spec_url.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            assignment_id=assignment_id,
            body=body,
        )
        return _unwrap(response)

    # --- RepSpec endpoints ---

    async def create_rep_spec(
        self,
        *,
        provider: str,
        name: str,
        document: dict,
    ) -> RepSpecOut:
        """Author a new RepSpec.

        Validates against the v1 envelope + per-provider sub-schema server-side.
        Raises ``ValidationError`` if either fails. Returns the persisted row.
        """
        body = RepSpecCreate(
            provider=provider,
            name=name,
            document=RepSpecCreateDocument.from_dict(document),
        )
        response = await _create_rep_spec.asyncio_detailed(client=self._gen_client, body=body)
        return _unwrap(response)

    async def update_rep_spec(
        self,
        rep_spec_id: str,
        *,
        name: str | None = None,
        document: dict | None = None,
    ) -> RepSpecOut:
        """Update a RepSpec's name and/or document under the tiered contract.

        ``name`` is accepted regardless of assignment state. ``document`` is a
        whole-document *replacement* accepted only while the RepSpec is a draft
        — zero assignment rows, active or deactivated. ``provider`` cannot be
        changed; supplying a document with a different provider is a
        ``ValidationError``.

        Omitted arguments are left untouched; omitting both is a server-side
        no-op that does not stamp ``updated_at``.

        Raises ``NotFound`` (unknown ID), ``Conflict`` (document edit on an
        assigned RepSpec — ``data["assignment_count"]`` carries the number of
        assignment rows blocking it), or ``ValidationError`` (schema failure or
        attempted provider change).
        """
        body = RepSpecPatch(
            name=UNSET if name is None else name,
            document=(UNSET if document is None else RepSpecPatchDocumentType0.from_dict(document)),
        )
        response = await _patch_rep_spec.asyncio_detailed(
            client=self._gen_client, rep_spec_id=rep_spec_id, body=body
        )
        return _unwrap(response)

    async def get_rep_spec(self, rep_spec_id: str) -> RepSpecOut:
        """Fetch a single RepSpec by ID."""
        response = await _get_rep_spec.asyncio_detailed(
            client=self._gen_client, rep_spec_id=rep_spec_id
        )
        return _unwrap(response)

    async def list_rep_specs(
        self,
        *,
        provider: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> PageRepSpecOut:
        """List RepSpecs as a paginated envelope.

        ``provider`` restricts to a single provider key. ``limit``/``offset`` are
        forwarded when set; omit to accept server defaults (limit=100, offset=0).
        Server caps ``limit`` at 500.
        """
        response = await _list_rep_specs.asyncio_detailed(
            client=self._gen_client,
            provider=provider if provider is not None else UNSET,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    # --- InfoSource binding ---

    async def add_info_source(
        self,
        info_item_id: str,
        info_source_id: str,
    ) -> InfoItemSourceOut:
        """Bind an InfoSource to an InfoItem that has no active primary.

        At most one active binding per InfoItem. Raises ``Conflict`` if an active
        binding already exists. To replace a primary, use
        ``replace_primary_source``: deactivating then re-adding is not a swap
        (archiver#45).
        """
        body = InfoItemSourceCreate(info_source_id=info_source_id)
        response = await _add_info_source.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    async def deactivate_info_source_binding(
        self,
        info_item_id: str,
        info_source_id: str,
    ) -> InfoItemSourceOut:
        """Deactivate an InfoItemSource binding (sets ``deactivated_at``).

        Retires the primary and leaves the item with none. To replace a primary,
        use ``replace_primary_source`` instead (archiver#45).
        Returns the deactivated binding row. Raises on 404.
        """
        response = await _deactivate_info_source_binding.asyncio_detailed(
            client=self._gen_client,
            info_item_id=info_item_id,
            info_source_id=info_source_id,
        )
        return _unwrap(response)

    async def replace_primary_source(
        self,
        info_item_id: str,
        info_source_id: str,
    ) -> InfoItemSourceOut:
        """Make ``info_source_id`` the item's primary, retiring the current one.

        One request, one transaction, one ``info.registry`` announcement
        (archiver#45). Deactivating and then re-adding announces revoked and
        then live, and the consumer destroys and recreates its row in between.
        Already-primary is a no-op; an earlier primary of this item starts a
        new tenure, a binding with a new ``id``. Raises ``NotFound`` for an
        unknown item or source.
        """
        body = InfoItemPrimarySourcePut(info_source_id=info_source_id)
        response = await _put_primary_source.asyncio_detailed(
            client=self._gen_client, info_item_id=info_item_id, body=body
        )
        return _unwrap(response)

    # --- Top-level InfoSource endpoints ---

    async def create_info_source(
        self,
        url: str,
        source_specs: list[dict],
    ) -> InfoSourceOut:
        """Author a new InfoSource.

        ``url`` is the URL to fetch (immutable after creation). ``source_specs``
        is the ordered list of extraction specs; first element is primary,
        subsequent elements are fallbacks, tried in order; the first spec whose
        extraction is non-empty wins. ``[]`` means not extracted: the source is
        never announced, so Watcher never fetches it (archiver#696).
        """
        body = InfoSourceCreate(
            url=url,
            source_specs=[InfoSourceCreateSourceSpecsItem.from_dict(s) for s in source_specs],
        )
        response = await _create_info_source.asyncio_detailed(client=self._gen_client, body=body)
        return _unwrap(response)

    async def update_info_source_specs(
        self,
        info_source_id: str,
        source_specs: list[dict],
    ) -> InfoSourceOut:
        """Replace the source_specs list on an existing InfoSource.

        URL is immutable; only source_specs may be updated. ``[]`` clears it to
        not extracted, revoking any item it backed live (archiver#696).
        """
        body = InfoSourcePatch(
            source_specs=[InfoSourcePatchSourceSpecsItem.from_dict(s) for s in source_specs],
        )
        response = await _patch_info_source_specs.asyncio_detailed(
            client=self._gen_client, info_source_id=info_source_id, body=body
        )
        return _unwrap(response)

    async def set_capture_policy(
        self, info_source_id: str, policy: dict[str, Any] | None
    ) -> InfoSourceOut:
        """Set or clear an InfoSource's viewport-capture policy (archiver#380).

        ``policy`` is replaced whole: ``viewport`` (``width``/``height``),
        ``full_page``, ``wait`` (``networkidle``, ``selector`` or ``delay``) and
        ``on_revision`` (capture each new revision); omitted keys take their
        defaults, which the returned ``capture_policy`` shows. ``None`` clears it.
        Raises ``NotFound`` or ``ValidationError`` (422, nothing stored).
        """
        body = InfoSourceCapturePolicyPatch(
            capture_policy=None if policy is None else CapturePolicy.from_dict(policy)
        )
        response = await _patch_capture_policy.asyncio_detailed(
            client=self._gen_client, info_source_id=info_source_id, body=body
        )
        return _unwrap(response)

    async def set_render(
        self,
        info_source_id: str,
        render: str,
        *,
        wait: dict[str, Any] | None | Unset = UNSET,
        acknowledge_discontinuity: bool = False,
    ) -> InfoSourceOut:
        """Set an InfoSource's fetch render mode, ``"http"`` or ``"browser"`` (archiver#379),
        and its browser wait condition (archiver#615).

        ``browser`` has Replicator render the page and store its DOM at the
        ``load`` event; use it only for a source that serves HTML. ``wait`` makes a
        browser fetch wait past ``load`` first: ``{"kind": "networkidle"}``,
        ``{"kind": "selector", "selector": "<css>"}`` or ``{"kind": "delay",
        "seconds": <0 < s <= 30>}``. Omit it to keep the stored condition; ``None``
        clears it; a change to ``http`` clears it, and one beside ``http`` raises
        ``ValidationError`` (422 ``wait_needs_browser``).

        A change of mode or wait is a fingerprint discontinuity (the first
        revision after it reads as a content change), so it raises ``Conflict``
        (409, ``render_discontinuity``; nothing stored, ``data`` names the items,
        the wait before and after, and any non-HTML latest media type) unless
        ``acknowledge_discontinuity=True``. Saving the current mode and wait
        changes nothing. Raises ``NotFound``; a mode outside the two raises
        ``ValueError`` here, before anything is sent.
        """
        body = InfoSourceRenderPatch(
            render=InfoSourceRenderPatchRender(render),
            wait=(
                wait
                if wait is None or isinstance(wait, Unset)
                else CaptureWaitPolicy.from_dict(wait)
            ),
            acknowledge_discontinuity=acknowledge_discontinuity,
        )
        response = await _patch_render.asyncio_detailed(
            client=self._gen_client, info_source_id=info_source_id, body=body
        )
        return _unwrap(response)

    async def list_fetch_discontinuities(
        self,
        info_source_id: str,
        *,
        limit: int | None = None,
        offset: int | None = None,
    ) -> PageFetchDiscontinuityOut:
        """List an InfoSource's fetch discontinuities, newest first (archiver#567).

        Each is an acknowledged change to how the source is fetched (a render
        flip, or later a user-agent change): ``field``, ``before_value`` →
        ``after_value``, ``changed_at``, and who saved it, as ids. A revision
        whose fetch was issued at or after ``changed_at``, and whose predecessor's
        before it, may differ because of the change rather than the page.
        ``limit``/``offset`` are forwarded when set. Raises ``NotFound``.
        """
        response = await _list_fetch_discontinuities.asyncio_detailed(
            client=self._gen_client,
            info_source_id=info_source_id,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    async def list_source_revisions(
        self, info_source_id: str, *, limit: int | None = None, offset: int | None = None
    ) -> PageSourceVersionOut:
        """List an InfoSource's saved versions, newest first (archiver#745, 5.33.0).

        Each has its capture date, its kept ``file`` and the ``public_urls`` it was
        copied to. The first isn't always what the page serves now, because a page
        can change back: read ``current``. ``limit`` and ``offset`` default to the
        server's (100, 0; at most 500). ``NotFound`` for no source.
        """
        response = await _list_source_revisions.asyncio_detailed(
            client=self._gen_client,
            info_source_id=info_source_id,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    async def get_info_source(self, info_source_id: str) -> InfoSourceOut:
        """Fetch a single InfoSource by ID."""
        response = await _get_info_source.asyncio_detailed(
            client=self._gen_client, info_source_id=info_source_id
        )
        return _unwrap(response)

    async def list_info_sources(
        self,
        *,
        url: str | None = None,
        domain_name: str | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> PageInfoSourceOut:
        """List InfoSources as a paginated envelope.

        ``url`` filters to exact URL matches; ``domain_name`` filters to a
        single hostname. ``limit``/``offset`` are forwarded when set; omit to
        accept server defaults (limit=100, offset=0). Server caps ``limit``
        at 500.
        """
        response = await _list_info_sources.asyncio_detailed(
            client=self._gen_client,
            url_query=url if url is not None else UNSET,
            domain_name=domain_name if domain_name is not None else UNSET,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    # --- SourceRevision endpoints ---

    async def post_source_revision(
        self,
        info_source_id: str,
        content_fingerprint: str,
        captured_at: datetime.datetime,
        *,
        source_revision_id: str | None = None,
        content_cache_uri: str | None = None,
        content_cache_expires_at: datetime.datetime | None = None,
        content_media_type: str | None = None,
        content_size_bytes: int | None = None,
    ) -> SourceRevisionOut:
        """Record a new SourceRevision (Watcher write path).

        ``source_revision_id`` may be pre-allocated by the caller so the
        scratch file at ``content_cache_uri`` can be written under its
        final filename before the POST round-trips. Idempotency on
        ``(info_source_id, content_fingerprint)`` still wins on re-POST —
        the server returns the existing row's id, which may differ from
        the client-supplied value. A supplied ULID that's already bound
        to a different (source, fingerprint) pair raises ``Conflict``.
        """
        body = SourceRevisionCreate(
            info_source_id=info_source_id,
            content_fingerprint=content_fingerprint,
            captured_at=captured_at,
            source_revision_id=(source_revision_id if source_revision_id is not None else UNSET),
            content_cache_uri=(content_cache_uri if content_cache_uri is not None else UNSET),
            content_cache_expires_at=(
                content_cache_expires_at if content_cache_expires_at is not None else UNSET
            ),
            content_media_type=(content_media_type if content_media_type is not None else UNSET),
            content_size_bytes=(content_size_bytes if content_size_bytes is not None else UNSET),
        )
        response = await _create_source_revision.asyncio_detailed(
            client=self._gen_client, body=body
        )
        return _unwrap(response)

    async def get_source_revision(self, source_revision_id: str) -> SourceRevisionOut:
        """Read one SourceRevision, with its kept ``file`` (archiver#714, 5.31.0).

        ``NotFound`` when absent.
        """
        response = await _get_source_revision.asyncio_detailed(
            client=self._gen_client, source_revision_id=source_revision_id
        )
        return _unwrap(response)

    async def patch_source_revision_cache(
        self,
        source_revision_id: str,
        *,
        content_cache_uri: str | None = UNSET,
        content_cache_expires_at: datetime.datetime | None = UNSET,
    ) -> SourceRevisionOut:
        """Patch a SourceRevision's cache fields (an operator or external caller).

        Pass ``None`` to explicitly clear a field. Omit to leave untouched (UNSET).
        """
        body = SourceRevisionCachePatch(
            content_cache_uri=content_cache_uri,
            content_cache_expires_at=content_cache_expires_at,
        )
        response = await _patch_source_revision.asyncio_detailed(
            client=self._gen_client, source_revision_id=source_revision_id, body=body
        )
        return _unwrap(response)

    # --- Authoring tools (/api/v1/tools/*) ---

    async def validate_source_spec(self, document: dict) -> _tools.ValidationResult:
        """Validate a SourceSpec document against the v1 JSON Schema."""
        return await _tools.validate_source_spec(self, document)

    async def validate_rep_spec(self, document: dict) -> _tools.ValidationResult:
        """Validate a RepSpec document against the v1 JSON Schema."""
        return await _tools.validate_rep_spec(self, document)

    async def validate_rep_fields(
        self, bag: dict, *, required_fields: list[str] | None = None
    ) -> _tools.ValidationResult:
        """Validate a rep_fields bag; optionally check required 'ns.key' paths."""
        return await _tools.validate_rep_fields(self, bag, required_fields=required_fields)

    async def resolve_rep_fields(self, bag: dict) -> dict[str, Any]:
        """Enrich a raw rep_fields bag with slug companions."""
        return await _tools.resolve_rep_fields(self, bag)

    async def find_info_item(self, query: str, *, limit: int = 20) -> list[InfoItemOut]:
        """Search Information Items by name + description (case-insensitive).

        Returns up to ``limit`` matches, newest first. Use before
        ``create_info_item`` to avoid duplicating an existing item.
        """
        return await _tools.find_info_item(self, query, limit=limit)

    async def fetch_and_render(
        self, url: str, *, render: bool = False
    ) -> _tools.FetchAndRenderResult:
        """Fetch a URL and return its body + headers.

        Over HTTP only: Archiver has no browser, so ``render=True`` raises (501),
        and a ``browser``-mode source can show its empty shell here (archiver#379).
        Body bytes are truncated at 5 MiB; ``truncated`` flags the case. A
        non-2xx is returned with its ``status_code``; an unreachable target
        raises (422).
        """
        return await _tools.fetch_and_render(self, url, render=render)

    async def preview_extraction(
        self, url: str, source_spec: dict
    ) -> _tools.PreviewExtractionResult:
        """Validate, fetch, extract, and fingerprint with a candidate SourceSpec.

        ``url`` is the URL to fetch. ``source_spec`` is the extraction spec
        (schema_version, extraction, fingerprint — no target section).
        """
        return await _tools.preview_extraction(self, url, source_spec)

    async def propose_selectors(
        self, url: str, description: str, *, top_k: int = 5
    ) -> list[_tools.SelectorCandidate]:
        """Suggest ranked CSS selector candidates for matching content.

        Empty match set returns ``[]``. Always pair with ``preview_extraction``
        to verify the chosen selector before persisting via ``create_info_item``.
        """
        return await _tools.propose_selectors(self, url, description, top_k=top_k)

    # --- Domain endpoints (v4.1+; typed returns since v4.2.0) ---

    async def list_domains(
        self,
        *,
        is_active: bool | None = None,
        archived: bool | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> PageDomainOut:
        """List Domains as a paginated envelope.

        Pass ``is_active=True/False`` to filter by active status.
        Pass ``archived=True`` to restrict to archived domains.
        ``limit``/``offset`` are forwarded when set; omit to accept server
        defaults (limit=100, offset=0). Server caps ``limit`` at 500.
        """
        response = await _list_domains.asyncio_detailed(
            client=self._gen_client,
            is_active=is_active if is_active is not None else UNSET,
            archived=archived if archived is not None else UNSET,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    async def get_domain(self, name: str) -> DomainOut:
        """Fetch a single Domain by hostname."""
        response = await _get_domain.asyncio_detailed(client=self._gen_client, name=name)
        return _unwrap(response)

    async def upsert_domain(
        self,
        name: str,
        *,
        notes: str | None = None,
        is_active: bool | None = None,
        min_interval_seconds: float | None = None,
        default_watch_spec: dict | None = UNSET,
    ) -> DomainOut:
        """Create or update a Domain (upsert by hostname).

        ``None`` for ``notes``, ``is_active`` or ``min_interval_seconds`` omits
        the field (left untouched server-side), matching the pre-v4.2.0
        behavior. ``default_watch_spec`` is the exception, since it can be
        cleared: omit it to leave it untouched, pass ``None`` to clear it.

        ``is_active=False`` suspends the host: its items are announced
        ``active=false``. ``min_interval_seconds`` is the host's
        ``content.fetch-policy`` frame (#366); ``default_watch_spec`` is the
        domain tier of the announced cadence for items with no interval of
        their own (#364).
        """
        body = DomainPatch(
            notes=notes if notes is not None else UNSET,
            is_active=is_active if is_active is not None else UNSET,
            min_interval_seconds=(
                min_interval_seconds if min_interval_seconds is not None else UNSET
            ),
            default_watch_spec=(
                DomainPatchDefaultWatchSpecType0.from_dict(default_watch_spec)
                if isinstance(default_watch_spec, dict)
                else default_watch_spec
            ),
        )
        response = await _upsert_domain.asyncio_detailed(
            client=self._gen_client, name=name, body=body
        )
        return _unwrap(response)

    async def delete_domain(self, name: str) -> None:
        """Delete a Domain. Raises ``Conflict`` (409) while InfoSources or
        notification subscriptions reference it."""
        response = await _delete_domain.asyncio_detailed(client=self._gen_client, name=name)
        _unwrap_no_content(response)

    async def archive_domain(self, name: str) -> DomainOut:
        """Set archived_at on a Domain; suspends the host."""
        response = await _archive_domain.asyncio_detailed(client=self._gen_client, name=name)
        return _unwrap(response)

    async def restore_domain(self, name: str) -> DomainOut:
        """Clear archived_at on a Domain; resumes the host unless it is inactive."""
        response = await _restore_domain.asyncio_detailed(client=self._gen_client, name=name)
        return _unwrap(response)

    # --- Notification subscriptions (archiver#363; v5.16.0+) ---

    async def list_notification_subscriptions(
        self,
        *,
        scope: str | None = None,
        domain: str | None = None,
        info_item_id: str | None = None,
        is_active: bool | None = None,
        limit: int | None = None,
        offset: int | None = None,
    ) -> PageNotificationSubscriptionOut:
        """List subscriptions, oldest first, as a paginated envelope.

        ``scope`` is ``global``, ``domain`` or ``item``. ``domain`` (a hostname)
        and ``info_item_id`` select that host's or item's own scoped rows, not
        everything that would match. Server caps ``limit`` at 500.
        """
        response = await _list_subscriptions.asyncio_detailed(
            client=self._gen_client,
            scope=UNSET if scope is None else _SubscriptionScope(scope),
            domain=UNSET if domain is None else domain,
            info_item_id=UNSET if info_item_id is None else info_item_id,
            is_active=UNSET if is_active is None else is_active,
            limit=UNSET if limit is None else limit,
            offset=UNSET if offset is None else offset,
        )
        return _unwrap(response)

    async def get_notification_subscription(
        self, subscription_id: str
    ) -> NotificationSubscriptionOut:
        """One subscription. Raises ``NotFound``."""
        response = await _get_subscription.asyncio_detailed(
            client=self._gen_client, subscription_id=subscription_id
        )
        return _unwrap(response)

    async def create_notification_subscription(
        self, subscription: dict[str, Any]
    ) -> NotificationSubscriptionOut:
        """Create a subscription from a ``NotificationSubscriptionCreate`` body.

        ``title``, ``scope`` with exactly its ref (``domain``: a hostname with a
        Domain row; ``item``: ``info_item_id``), ``events``, ``remote_channel_id``,
        optional ``is_active``, ``content_config`` and ``imported_watcher_id``.
        The scope and ref are fixed after create. Raises ``ValidationError``
        (422, nothing stored) or ``Conflict`` (a duplicate ``imported_watcher_id``),
        and ``ValueError`` before any call on a key the body does not have. Nothing
        sends.
        """
        _refuse_unsendable(
            NotificationSubscriptionCreate, subscription, "create a notification subscription"
        )
        response = await _create_subscription.asyncio_detailed(
            client=self._gen_client, body=NotificationSubscriptionCreate.from_dict(subscription)
        )
        return _unwrap(response)

    async def update_notification_subscription(
        self, subscription_id: str, changes: dict[str, Any]
    ) -> NotificationSubscriptionOut:
        """Change ``title``, ``events``, ``remote_channel_id``, ``is_active`` or
        ``content_config`` - only the keys in ``changes``. ``content_config`` is
        replaced whole; ``None`` returns it to all defaults. Raises ``NotFound``
        or ``ValidationError``. A key it cannot send - ``scope`` or its ref, say:
        re-scope by deleting and creating - raises ``ValueError`` before any call."""
        _refuse_unsendable(
            NotificationSubscriptionPatch, changes, "update a notification subscription"
        )
        response = await _update_subscription.asyncio_detailed(
            client=self._gen_client,
            subscription_id=subscription_id,
            body=NotificationSubscriptionPatch.from_dict(changes),
        )
        return _unwrap(response)

    async def delete_notification_subscription(self, subscription_id: str) -> None:
        """Delete a subscription. Raises ``NotFound``."""
        response = await _delete_subscription.asyncio_detailed(
            client=self._gen_client, subscription_id=subscription_id
        )
        _unwrap_no_content(response)


def _refuse_unsendable(model: type, body: dict[str, Any], what: str) -> None:
    """Raise ``ValueError`` on a key ``model`` would drop.

    The generated ``from_dict`` ignores keys its model does not declare, so a
    re-scope or a misspelt field would go out as a request that changes
    nothing, and answer 200.
    """
    known = {field.name for field in attrs.fields(model)} - {"additional_properties"}
    unknown = sorted(set(body) - known)
    if unknown:
        raise ValueError(
            f"cannot {what} with {', '.join(unknown)}; accepted: {', '.join(sorted(known))}"
        )


def _unwrap(response: Any) -> Any:
    """Return parsed body on 2xx; raise typed error otherwise.

    ``response`` is a generated ``Response[T]``; ``response.parsed`` is the
    typed body produced by the openapi-python-client output.
    """
    if 200 <= response.status_code < 300:
        return response.parsed
    raise error_from_response(int(response.status_code), response.content)


def _unwrap_no_content(response: Any) -> None:
    """Raise typed error on non-2xx; return None on 204."""
    if 200 <= response.status_code < 300:
        return None
    raise error_from_response(int(response.status_code), response.content)
