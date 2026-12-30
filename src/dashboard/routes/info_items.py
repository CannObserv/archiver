"""Dashboard — Information Items (list, detail, create, sub-resource mutations)."""

import functools
import json
import os
import re
from datetime import UTC, datetime, timedelta
from html import escape as html_escape
from typing import NamedTuple
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import get_db_session, get_power_map
from src.api.errors import raise_envelope
from src.core.changes.replication_reaper import resolve_media_horizon
from src.core.logging import get_logger
from src.core.models import (
    Domain,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    PmOrganization,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
    TemporalProfile,
    WatchStatus,
)
from src.core.models.identifier import VALUE_MAX as IDENTIFIER_VALUE_MAX
from src.core.power_map import PowerMapClient, PowerMapUnavailableError
from src.core.power_map.snapshots import OrgUnnamedError, load_org_values
from src.core.rep_fields_schema.validator import validate_rep_fields
from src.core.replication.providers import UNWRITABLE_PROVIDERS
from src.core.services import (
    info_item_identifiers,
    info_item_lifecycle,
    info_item_tags,
    item_status,
    media_preservation,
    notification_subscriptions,
    processing_requests,
    retrievals,
)
from src.core.services import temporal_profiles as profiles
from src.core.services.capture import capture_enabled
from src.core.services.fetch_discontinuity import Actor
from src.core.services.info_item_name import (
    MAX_NAME_LENGTH,
    InfoItemNameError,
    rename_info_item,
)
from src.core.services.info_item_name import (
    InfoItemNotFoundError as RenameItemNotFoundError,
)
from src.core.services.persist_issuance import (
    is_persistable,
    revision_store_commands_by_digest,
)
from src.core.services.registry_announcement import (
    announce_info_item,
    announce_policy_change,
    announceable_specs_clause,
    domain_suspended,
    is_announceable,
    source_is_announceable,
)
from src.core.services.replication_issuance import (
    ManualIssuanceError,
    is_persisted,
    issue_for_assignment,
    latest_revision_for_source,
    preview_occasion,
)
from src.core.services.replication_status import commands_before, recent_commands_by_assignment
from src.core.services.temporal_evaluation import utc_today
from src.core.services.watch_check import (
    CheckAlreadyOpen,
    CheckNowDisabled,
    CheckStopped,
    check_enabled,
    check_timeout,
    current_state,
    request_check,
)
from src.core.tools.assign_rep_spec import (
    DuplicateAssignmentError,
    RepFieldsIncompleteError,
    RepFieldsUnrenderableError,
    RepSpecInvalidError,
    RepSpecNotFoundError,
    assign_rep_spec,
)
from src.core.tools.assign_rep_spec import (
    InfoItemNotFoundError as AssignItemNotFoundError,
)
from src.core.tools.audit_stored_documents import info_item_findings
from src.core.tools.bind_info_source import (
    ActiveBindingAlreadyExistsError,
    bind_info_source,
)
from src.core.tools.bind_info_source import (
    InfoItemNotFoundError as BindItemNotFoundError,
)
from src.core.tools.bind_info_source import (
    InfoSourceNotFoundError as BindSourceNotFoundError,
)
from src.core.tools.create_info_source import (
    CreateInfoSourceError,
    InvalidSourceSpecError,
    InvalidUrlError,
    MixedAlgorithmFamilyError,
    create_info_source,
)
from src.core.tools.deactivate_info_item_source_binding import (
    BindingNotFoundError,
    deactivate_info_item_source_binding,
)
from src.core.tools.link_org import (
    OrgNotFoundError,
    PowerMapNotConfiguredError,
    link_org,
)
from src.core.tools.set_rep_fields import (
    RepFieldsInvalidError,
    RepFieldsMoveError,
    RepFieldsRefusedError,
    set_rep_fields,
)
from src.core.tools.swap_primary_source import (
    swap_primary_source as swap_primary_binding,
)
from src.core.url_canonicalization import canonicalize_url
from src.core.watch_spec_schema.validator import validate_watch_spec
from src.dashboard import item_list
from src.dashboard.cadence import CADENCE_LABELS, CadenceRefused, resolve_cadence
from src.dashboard.deps import get_dashboard_user
from src.dashboard.destinations import build_destinations, build_field_groups
from src.dashboard.exceptions import DashboardNotFound
from src.dashboard.media_view import Throttle, preservation_row, request_row
from src.dashboard.notification_form import event_labels
from src.dashboard.org_row import ORG_LINK_NOTICES, build_org_row, local_org_options
from src.dashboard.org_row import RECENT_DAYS as ORG_RECENT_DAYS
from src.dashboard.pagination import Pagination, pagination
from src.dashboard.persist_view import persist_view, replicate_read_warning
from src.dashboard.rep_fields_block import (
    FieldsFormError,
    build_fields,
    merge_scoped,
    parse_fields_form,
)
from src.dashboard.rep_spec_picker import PickerEntry, build_picker, first_document_error
from src.dashboard.replication_actions import (
    POLL_INTERVAL_SECONDS,
    live_poll,
    outcome_flash_header,
)
from src.dashboard.retrieval_view import retrieval_row
from src.dashboard.routes.info_sources import capture_read_context
from src.dashboard.specs_field import SpecsFieldError, parse_specs_field
from src.dashboard.stored_documents import finding_views
from src.dashboard.templating import dashboard_templates
from src.dashboard.temporal_profile_form import fields_from_form, profile_view
from src.dashboard.text_filter import free_text
from src.dashboard.watch_check_view import REQUESTED_FLASH, check_view, poll_answer
from src.dashboard.watch_panel import (
    TOGGLE_POLL_SECONDS,
    WatchPanelContext,
    build_watch_context,
    check_block_reason,
)

router = APIRouter(prefix="/dashboard/info-items")

_templates = dashboard_templates()
_LIST_PATH = "/dashboard/info-items/"
# The name input's maxlength (archiver#474): the column's, read in one place.
_templates.env.globals["max_item_name_length"] = MAX_NAME_LENGTH

logger = get_logger(__name__)


async def _resolve_item(item_id: str, session: AsyncSession) -> InfoItem:
    """Fetch InfoItem by ULID string or raise 404."""
    try:
        uid = ULID.from_str(item_id)
    except Exception as e:
        raise DashboardNotFound("Information Item not found") from e
    item = await session.get(InfoItem, uid)
    if item is None:
        raise DashboardNotFound("Information Item not found")
    return item


# ---------------------------------------------------------------------------
# GET /dashboard/info-items/
# ---------------------------------------------------------------------------


@router.get("/", response_class=HTMLResponse)
async def list_info_items(
    request: Request,
    q: str | None = None,
    name_contains: str | None = None,
    status: str | None = None,
    sort: str | None = None,
    direction: str | None = Query(default=None, alias="dir"),
    page: Pagination = Depends(pagination),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Items, filtered live by title or source URL (``q``) and Status, sorted by any column.

    One query (``item_list.list_select``): search, filter, sort and page are SQL,
    so each holds across pages (archiver#649). ``name_contains`` is the pre-#649
    search, read when ``q`` is absent.
    """
    filters = {
        "q": item_list.search_text(q, name_contains),
        "status": item_list.status_filter(status),
    }
    filters = {k: v for k, v in filters.items() if v}
    sort_key, direction = item_list.parse_sort(sort, direction)

    where = []
    if "q" in filters:
        where.append(item_list.search_where(filters["q"]))
    if "status" in filters:
        where.append(item_status.status_expr() == filters["status"])
    listed = item_list.list_select().where(*where)
    rows = list(
        (
            await session.execute(
                listed.order_by(item_list.sort_clause(sort_key, direction), InfoItem.info_item_id)
                .offset(page.offset)
                .limit(page.limit + 1)
            )
        ).all()
    )
    has_more = len(rows) > page.limit
    rows = rows[: page.limit]
    total = await session.scalar(select(func.count()).select_from(listed.subquery()))

    sort_params = item_list.sort_params(sort_key, direction)
    columns = []
    for key, (label, opens) in item_list.SORT_COLUMNS.items():
        active = key == sort_key
        link_dir = ("asc" if direction == "desc" else "desc") if active else opens
        query = urlencode({**filters, **item_list.sort_params(key, link_dir)})
        columns.append(
            {
                "label": label,
                "href": _LIST_PATH + (f"?{query}" if query else ""),
                "aria_sort": ("descending" if direction == "desc" else "ascending")
                if active
                else None,
            }
        )
    return _templates.TemplateResponse(
        request,
        "info_items/list.html",
        {
            "user": user,
            "items": rows,
            "total": total,
            "columns": columns,
            "has_more": has_more,
            "limit": page.limit,
            "offset": page.offset,
            "filters": filters,
            "search": filters.get("q", ""),
            "statuses": [(k, item_list.STATUS_LABELS[k]) for k in item_status.STATUS_KEYS],
            "status_labels": item_list.STATUS_LABELS,
            "status_badges": item_list.STATUS_BADGES,
            "sort_params": sort_params,
            "query": urlencode({**filters, **sort_params}),
            "sort_query": urlencode(sort_params),
        },
    )


# ---------------------------------------------------------------------------
# GET /dashboard/info-items/new  (must precede /{item_id})
# ---------------------------------------------------------------------------


@router.get("/new")
async def new_info_item_form(
    request: Request,
    user=Depends(get_dashboard_user),
) -> RedirectResponse:
    """301 redirect to the new /dashboard/register flow."""
    return RedirectResponse(url="/dashboard/register", status_code=301)


# ---------------------------------------------------------------------------
# POST /dashboard/info-items/new
# ---------------------------------------------------------------------------


@router.post("/new")
async def create_info_item(
    request: Request,
    name: str = Form(...),
    description: str | None = Form(default=None),
    owner: str | None = Form(default=None),
    rep_fields: str = Form(default="{}"),
    initial_url: str | None = Form(default=None),
    initial_source_specs: str | None = Form(default=None),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Create an InfoItem, optionally with an initial InfoSource binding."""
    name = name.strip()
    description = description.strip() if description else None
    owner = owner.strip() if owner else None
    errors: dict[str, str] = {}

    if not name:
        errors["name"] = "Name is required."

    rep_fields_dict: dict = {}
    try:
        rep_fields_dict = json.loads(rep_fields or "{}")
        if not isinstance(rep_fields_dict, dict):
            errors["rep_fields"] = "Must be a JSON object."
    except json.JSONDecodeError:
        errors["rep_fields"] = "Invalid JSON."
    if "rep_fields" not in errors:
        # The shape PUT /rep-fields and the API create refuse (archiver#302).
        ok, shape_errors = validate_rep_fields(rep_fields_dict)
        if not ok:
            errors["rep_fields"] = "Not Rep Fields v1: " + "; ".join(
                f"{e['path']}: {e['message']}" for e in shape_errors
            )

    # With a URL the specs are required, blank refused: ``[]`` is typed, never
    # implied (archiver#696). Without one a blank box is simply unused.
    source_specs_list: list | None = None
    url_val = initial_url.strip() if initial_url else None
    if url_val or (initial_source_specs and initial_source_specs.strip()):
        try:
            source_specs_list = parse_specs_field(initial_source_specs or "")
        except SpecsFieldError as e:
            errors["initial_source_specs"] = str(e)

    if errors:
        return _templates.TemplateResponse(
            request,
            "info_items/new.html",
            {"user": user, "errors": errors},
            status_code=422,
        )

    info_source = None
    if url_val:
        try:
            info_source = await create_info_source(
                session, url=url_val, source_specs=source_specs_list or []
            )
        except (InvalidUrlError, InvalidSourceSpecError, MixedAlgorithmFamilyError) as e:
            msg = (
                getattr(e, "errors", [{}])[0].get("message", str(e))
                if hasattr(e, "errors")
                else str(e)
            )
            errors["initial_url"] = f"Could not create InfoSource: {msg}"
            return _templates.TemplateResponse(
                request,
                "info_items/new.html",
                {"user": user, "errors": errors},
                status_code=422,
            )
        except CreateInfoSourceError as e:
            errors["initial_url"] = str(e)
            return _templates.TemplateResponse(
                request,
                "info_items/new.html",
                {"user": user, "errors": errors},
                status_code=422,
            )

    item = InfoItem(
        name=name,
        description=description or None,
        owner=owner or None,
        rep_fields=rep_fields_dict,
    )
    session.add(item)
    await session.flush()

    if info_source is not None:
        # Both rows were flushed above, so the tool's refusals cannot fire here.
        await bind_info_source(
            session, info_item_id=item.info_item_id, info_source_id=info_source.info_source_id
        )

    # Same transaction as the create: live if bound, skipped if bare.
    await announce_info_item(session, item.info_item_id)
    await session.commit()

    return RedirectResponse(
        url=f"/dashboard/info-items/{item.info_item_id}",
        status_code=303,
    )


# The Destinations table's history (archiver#654): earlier occasions shown
# inline per row, and how many more each *Show more* fetches.
HISTORY_CAP = 10
HISTORY_PAGE = 25


async def _load_active_rep_spec_assignments(
    item_id: ULID, session: AsyncSession
) -> tuple[list[InfoItemRepSpec], dict[ULID, RepSpec], dict[ULID, list[ReplicationCommand]]]:
    """Active RepSpec assignments for *item_id*, oldest first, their RepSpecs, and their occasions.

    The third element is what makes ``public_url`` honest (archiver#171): the
    column has an automated writer since #170, so the table has to say which
    occasion wrote it — or, for the assignments with no URL, whether that is
    because none has been attempted, one is in flight, or one was refused.
    Each list is newest first: the latest, ``HISTORY_CAP`` earlier ones, and
    one more to know whether *Show more* has anything (archiver#654).
    """
    irs_rows = list(
        (
            await session.execute(
                select(InfoItemRepSpec)
                .where(
                    InfoItemRepSpec.info_item_id == item_id,
                    InfoItemRepSpec.deactivated_at.is_(None),
                )
                .order_by(InfoItemRepSpec.activated_at, InfoItemRepSpec.id)
            )
        )
        .scalars()
        .all()
    )
    rs_ids = [a.rep_spec_id for a in irs_rows]
    rep_specs_by_id: dict[ULID, RepSpec] = {}
    if rs_ids:
        for rs in (
            await session.execute(select(RepSpec).where(RepSpec.rep_spec_id.in_(rs_ids)))
        ).scalars():
            rep_specs_by_id[rs.rep_spec_id] = rs
    recent = await recent_commands_by_assignment(
        session, [a.id for a in irs_rows], limit=HISTORY_CAP + 2
    )
    return irs_rows, rep_specs_by_id, recent


async def _item_capture_context(source: InfoSource | None, session: AsyncSession) -> dict:
    """Everything ``info_items/_capture_summary.html`` reads (archiver#502).

    The block's one builder. ``source`` is the item's active binding's source,
    or ``None`` without one - then no block, and no read. Previous primaries'
    captures stay on their own source pages.
    """
    if source is None:
        return {"capture_source": None, "capture_enabled": capture_enabled(), "capture": None}
    return {
        "capture_source": source,
        **await capture_read_context(source.info_source_id, session),
    }


async def _item_retrieval_context(
    item: InfoItem, source: InfoSource | None, session: AsyncSession
) -> dict:
    """Everything ``info_items/_retrieval_summary.html`` reads (archiver#714).

    The block's one builder. ``source`` is the item's active binding's source, or
    ``None`` without one - then no block, and no read. A previous primary's
    retrievals are the API's to list.
    """
    context = {
        "retrieval_source": source,
        "retrieval_fetchable": source_is_announceable(source),
        "retrieval": None,
        "retrieval_total": 0,
    }
    if source is None:
        return context
    latest, context["retrieval_total"] = await retrievals.latest_for_source(
        session, item.info_item_id, source.info_source_id
    )
    if latest is None:
        return context
    [view] = await retrievals.views(session, [latest])
    host = await session.scalar(select(Domain).where(Domain.name == source.domain_name))
    context["retrieval"] = retrieval_row(
        view,
        issuance_on=retrievals.issuance_enabled(),
        archived=item.archived_at is not None,
        suspended_by=host.name if domain_suspended(host) else None,
        fetchable=context["retrieval_fetchable"],
        horizon=retrievals.reap_horizon(),
        now=datetime.now(UTC),
    )
    return context


# Rows per Media block (archiver#687): a backfill puts hundreds of processing
# requests on the services, and an item's few should never be a wall.
MEDIA_CAP = 20


@functools.lru_cache(maxsize=8)
def _media_horizon(raw: str | None) -> timedelta:
    """The reaper's media horizon, resolved once per distinct env value (archiver#687).

    ``resolve_media_horizon`` warns on a malformed or below-floor value; the
    app's startup does that once, and a page render must not repeat it.
    """
    return resolve_media_horizon(raw)


async def _item_media_context(item_id: ULID, source_ids: list[ULID], session: AsyncSession) -> dict:
    """Everything ``info_items/_media_section.html`` reads (archiver#687).

    The section's one builder. Preservations are the item's own; processing
    requests are those on any source the item has ever bound
    (``info_source_id``, reporting only, is the one link). Each family's
    ``Throttle`` is its service's numbers: its switch, its
    ``open_command_count`` against its ``max_in_flight``, and the horizon its
    reaper runs with: media's resolved from ``ARCHIVER_MEDIA_REAP_HORIZON`` as
    the app's startup resolves it, processing's fixed (its sweep passes none).
    """
    now = datetime.now(UTC)
    media_throttle = Throttle(
        issuance_on=media_preservation.issuance_enabled(),
        open_commands=await media_preservation.open_command_count(session),
        max_in_flight=media_preservation.max_in_flight(),
        horizon=_media_horizon(os.environ.get("ARCHIVER_MEDIA_REAP_HORIZON")),
    )
    processing_throttle = Throttle(
        issuance_on=processing_requests.issuance_enabled(),
        open_commands=await processing_requests.open_command_count(session),
        max_in_flight=processing_requests.max_in_flight(),
        horizon=processing_requests.DEFAULT_REAP_HORIZON,
    )
    preservations, media_total = await media_preservation.item_views(
        session, item_id, limit=MEDIA_CAP
    )
    requests, processing_total = await processing_requests.source_views(
        session, source_ids, limit=MEDIA_CAP
    )
    return {
        "media_rows": [preservation_row(v, media_throttle, now=now) for v in preservations],
        "media_total": media_total,
        "processing_rows": [request_row(v, processing_throttle, now=now) for v in requests],
        "processing_total": processing_total,
        "media_cap": MEDIA_CAP,
    }


async def _revision_persist_context(revisions: list[SourceRevision], session: AsyncSession) -> dict:
    """Everything Revision History's Persisted column reads (archiver#652).

    The column's one builder: ``rev_persist``, each listed revision's
    ``PersistView`` by ``source_revision_id``. One ledger read for the whole table, keyed on the
    digests that need it - unpersisted with bytes to keep - and none when no
    row does; ``persist_view`` then decides each row.
    """
    ledger = await revision_store_commands_by_digest(
        session,
        (r.blob_fingerprint for r in revisions if not is_persisted(r) and is_persistable(r)),
    )
    now = datetime.now(UTC)
    return {
        "rev_persist": {
            r.source_revision_id: persist_view(r, ledger.get(r.blob_fingerprint, []), now=now)
            for r in revisions
        }
    }


# ---------------------------------------------------------------------------
# GET /dashboard/info-items/{item_id}
# ---------------------------------------------------------------------------


@router.get("/{item_id}", response_class=HTMLResponse)
async def detail_info_item(
    request: Request,
    item_id: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
    power_map: PowerMapClient | None = Depends(get_power_map),
    org_link: str = Query(default=""),
) -> HTMLResponse:
    """InfoItem hub page — 5-section vertical scroll.

    ``org_link`` is the register wizard's word for why it left the item unlinked
    (archiver#471): a known one becomes a warning toast, raised after the
    boosted swap settles, and the address bar drops it.
    """
    item = await _resolve_item(item_id, session)

    # Active source bindings + InfoSource rows for display
    iis_rows = list(
        (
            await session.execute(
                select(InfoItemSource).where(
                    InfoItemSource.info_item_id == item.info_item_id,
                    InfoItemSource.deactivated_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    source_ids = [b.info_source_id for b in iis_rows]
    sources_by_id: dict[ULID, InfoSource] = {}
    spec_summary_by_source_id: dict[ULID, str] = {}
    if source_ids:
        for src in (
            await session.execute(
                select(InfoSource).where(InfoSource.info_source_id.in_(source_ids))
            )
        ).scalars():
            sources_by_id[src.info_source_id] = src
            spec_summary_by_source_id[src.info_source_id] = _format_spec_summary(
                list(src.source_specs) if src.source_specs else []
            )

    # Active rep_spec assignments + RepSpec rows, plus whether the section
    # should keep re-reading itself (CR 12).
    assignments_ctx = await _rep_spec_assignments_context(item.info_item_id, session)
    org_ctx = await _org_row_context(item, power_map, session)
    identifiers_ctx = await _identifiers_row_context(item, session)
    active_source = sources_by_id.get(iis_rows[0].info_source_id) if iis_rows else None
    retrieval_ctx = await _item_retrieval_context(item, active_source, session)
    capture_ctx = await _item_capture_context(active_source, session)
    fields_ctx = await _rep_fields_context(item, session)
    picker_ctx = await _rep_spec_picker_context(item, session)

    # Revision history (last 50). Sourced from source_revisions captured across
    # ALL of the item's InfoSource bindings — active primary plus previous
    # primaries (deactivated info_item_sources rows, preserved as succession
    # history) — newest first. The item's content timeline is a query over its
    # bindings, not the info_item_source_revisions pin table (which nothing
    # auto-populates; see archiver#101).
    #
    # One join yields the distinct bound InfoSources; it doubles as the
    # Source/URL lookup (covering deactivated previous primaries, absent from the
    # active-only sources_by_id) and the id set for the revisions query.
    rev_sources_by_id: dict[ULID, InfoSource] = {
        src.info_source_id: src
        for src in (
            await session.execute(
                select(InfoSource)
                .join(InfoItemSource, InfoItemSource.info_source_id == InfoSource.info_source_id)
                .where(InfoItemSource.info_item_id == item.info_item_id)
                .distinct()
            )
        ).scalars()
    }
    revisions: list[SourceRevision] = []
    if rev_sources_by_id:
        revisions = list(
            (
                await session.execute(
                    select(SourceRevision)
                    .where(SourceRevision.info_source_id.in_(list(rev_sources_by_id)))
                    .order_by(
                        SourceRevision.captured_at.desc(),
                        SourceRevision.source_revision_id.desc(),
                    )
                    .limit(50)
                )
            )
            .scalars()
            .all()
        )

    rev_persist_ctx = await _revision_persist_context(revisions, session)
    media_ctx = await _item_media_context(item.info_item_id, list(rev_sources_by_id), session)

    # The per-item Watcher deeplink retired with archiver#142. It was keyed on
    # `watcher_item_id` — Watcher's primary key, which announcements never hand
    # back — so there is no per-item URL left to build. Watcher exposes no lookup
    # by `info_item_id`; if it grows one, the header link can return.
    response = _templates.TemplateResponse(
        request,
        "info_items/detail.html",
        {
            "user": user,
            "item": item,
            "iis_rows": iis_rows,
            "sources_by_id": sources_by_id,
            "spec_summary_by_source_id": spec_summary_by_source_id,
            **org_ctx,
            **identifiers_ctx,
            **retrieval_ctx,
            **capture_ctx,
            **assignments_ctx,
            **fields_ctx,
            **picker_ctx,
            "revisions": revisions,
            "rev_sources_by_id": rev_sources_by_id,
            **rev_persist_ctx,
            **media_ctx,
            "stored_findings": finding_views(info_item_findings(item)),
            "notified_by": [
                (sub, event_labels(events))
                for sub, events in await notification_subscriptions.notified_by(
                    session, item.info_item_id
                )
            ],
            "now": datetime.now(UTC),
        },
    )
    notice = ORG_LINK_NOTICES.get(org_link)
    if notice is not None:
        # After the settle: HX-Trigger fires before the boosted body swap, which
        # would wipe the toast it raised.
        response.headers["HX-Trigger-After-Settle"] = json.dumps(
            {"showFlash": {"level": "warning", "body": notice}}
        )
        response.headers["HX-Push-Url"] = f"/dashboard/info-items/{item.info_item_id}"
    return response


# ---------------------------------------------------------------------------
# The Overview's Organization row  (archiver#306)
# ---------------------------------------------------------------------------
#
# The linked Power Map org, its notices, and a type-ahead to link or unlink one
# through `link_org` - the write `PUT /info-items/{id}/org` shares. Its own
# swap target, `#ii-org`. Rendering reads the local snapshot only; the
# type-ahead's search is GET /dashboard/power-map/orgs (routes/power_map.py).

_ORG_SOURCE = "org"


def _move_flash(request: Request, status_code: int, **context) -> HTMLResponse:
    """A write that did not store: a move to confirm, or a refusal (``_move_flash.html``)."""
    return _templates.TemplateResponse(
        request,
        "info_items/_move_flash.html",
        {
            "moves": [],
            "occasion": None,
            "lead": "",
            "confirm": {},
            "message": "",
            "problems": [],
            **context,
        },
        status_code=status_code,
    )


async def _org_row_context(
    item: InfoItem, power_map: PowerMapClient | None, session: AsyncSession
) -> dict:
    """The Organization row's context: one builder for the page and the link's swap.

    ``power_map`` only says whether linking is possible: the row itself reads
    the ``pm_organizations`` snapshot, never Power Map. The successor's name
    and the merges come from local rows too; a successor archiver holds no
    snapshot of is named by its id.
    """
    org = await session.get(PmOrganization, item.pm_org_id) if item.pm_org_id else None
    successor_name = None
    merged_from: list[str] = []
    if org is not None:
        if org.succeeded_by:
            successor = await session.get(PmOrganization, org.succeeded_by)
            successor_name = successor.name if successor is not None else None
        recent = datetime.now(UTC) - timedelta(days=ORG_RECENT_DAYS)
        merged_from = list(
            (
                await session.execute(
                    select(PmOrganization.name)
                    .where(
                        PmOrganization.merged_into == org.pm_org_id,
                        PmOrganization.checked_at >= recent,
                    )
                    .order_by(PmOrganization.name)
                )
            ).scalars()
        )
    return {
        "item_id": item.info_item_id,
        "org_row": build_org_row(
            org,
            bag=item.rep_fields or {},
            now=datetime.now(UTC),
            successor_name=successor_name,
            merged_from=merged_from,
        ),
        # What the type-ahead opens on: the shape GET /dashboard/power-map/orgs
        # answers with, so the row includes the same options partial. Prefixed
        # because the hub page spreads this whole dict (CR 2).
        "org_options": await local_org_options(session, item),
        "org_status": None,
        "power_map_configured": power_map is not None,
    }


@router.put("/{item_id}/org", response_class=HTMLResponse)
async def put_org(
    item_id: str,
    request: Request,
    pm_org_id: str = Form(default=""),
    allow_destination_change: str = Form(default=""),
    q: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
    power_map: PowerMapClient | None = Depends(get_power_map),
) -> HTMLResponse:
    """HTMX: link the item to a Power Map org, or unlink it with a blank ``pm_org_id``.

    ``q`` is the combobox input, which holds the chosen org's label while
    ``pm_org_id`` is set; a 409 names the org with it, so a confirmation reads
    as being about that org.

    Through ``link_org``, so the API's refusals hold here: Power Map dormant or
    down is a 503 and links nothing; an org Power Map lacks, or one that would
    break an active assignment, is a 422; one that moves an assignment's path
    is a 409 showing before → after, whose **Link and move** re-sends this org
    with ``allow_destination_change``. All land in ``#ii-org-flash``. Unlink
    never calls Power Map and moves nothing: the org's values become stored.

    Success re-renders the row (``HX-Retarget``: the form targets the flash)
    and fires ``replicationChanged`` from ``org``.
    """
    item = await _resolve_item(item_id, session)
    # End the read before Power Map (#405). link_org's own existence check then
    # finds `item` in the identity map without SQL, so nothing reopens a
    # transaction until it locks the row after the wait. Pinned by
    # test_linking_an_org_waits_on_power_map_with_no_transaction.
    await session.commit()
    chosen = pm_org_id.strip() or None
    label = q.strip() or chosen

    def flash(status_code: int, message: str, problems: list[str] | None = None) -> HTMLResponse:
        return _move_flash(request, status_code, message=message, problems=problems or [])

    try:
        await link_org(
            session,
            info_item_id=item.info_item_id,
            pm_org_id=chosen,
            power_map=power_map,
            # A str parsed by hand: FastAPI's bool coercion fails as JSON (#86).
            allow_destination_change=allow_destination_change.strip().lower() == "true",
        )
    except AssignItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except PowerMapNotConfiguredError:
        return flash(503, "Not linked: Power Map not configured.")
    except PowerMapUnavailableError as e:
        return flash(503, f"Not linked: Power Map unavailable: {e.reason}.")
    except OrgNotFoundError:
        return flash(422, "Not linked: Power Map has no such organization.")
    except OrgUnnamedError:
        return flash(422, "Not linked: that Power Map organization has no name to use.")
    except RepFieldsRefusedError as e:
        return flash(
            422,
            "Not linked: this would break assigned RepSpecs.",
            [
                f"RepSpec '{r.rep_spec_name}': {err['message']}"
                for r in e.refusals
                for err in r.errors
            ],
        )
    except RepFieldsMoveError as e:
        return _move_flash(
            request,
            409,
            moves=e.moves,
            occasion=e.occasion,
            lead=(f"Not linked yet: linking {label} changes where assigned RepSpecs replicate to."),
            confirm={
                "verb": "put",
                "url": f"/dashboard/info-items/{item.info_item_id}/org",
                "vals": {"pm_org_id": chosen, "allow_destination_change": "true", "q": label},
                "target": "#ii-org-flash",
                "label": "Link and move",
            },
        )

    await session.commit()
    context = await _org_row_context(item, power_map, session)
    row = context["org_row"]
    response = _templates.TemplateResponse(
        request,
        "info_items/_org_row.html",
        {"user": user, **context, "swapped": True},
    )
    response.headers["HX-Retarget"] = "#ii-org"
    response.headers["HX-Reswap"] = "outerHTML"
    response.headers["HX-Trigger"] = _replication_changed(
        _ORG_SOURCE,
        (
            "success",
            f"Linked to {row.label}."
            if row.linked
            else "Unlinked. Paths are unchanged; the organization's values are now stored.",
        ),
    )
    return response


# ---------------------------------------------------------------------------
# The Overview's Tags row  (archiver#362)
# ---------------------------------------------------------------------------
#
# Chips with ×, and a comma-separated add, through the tag service's locked
# read-modify-write (D4) - D2's rule is the API's. Its own swap target,
# `#ii-tags`; a refusal is a 422 into `#ii-tags-error`. Nothing announces.


def _tags_row(request: Request, item: InfoItem, swapped: str) -> HTMLResponse:
    return _templates.TemplateResponse(
        request, "info_items/_tags_row.html", {"item": item, "swapped": swapped}
    )


def _tags_refused(request: Request, message: str) -> HTMLResponse:
    return _templates.TemplateResponse(
        request, "info_items/_tags_error.html", {"message": message}, status_code=422
    )


@router.post("/{item_id}/tags", response_class=HTMLResponse)
async def add_tags(
    item_id: str,
    request: Request,
    tags: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: add the comma-separated ``tags`` to the item's set (archiver#362).

    Blank pieces are dropped, as Watcher's editor did; nothing left is a 422.
    A tag breaking the rule, or a set past 32, is a 422 naming it by position,
    and nothing is stored. Success re-renders the row, focus back in the input.
    """
    item = await _resolve_item(item_id, session)
    wanted = info_item_tags.split_tags(tags)
    if not wanted:
        return _tags_refused(request, "No tags given: separate tags with commas.")
    try:
        item = await info_item_tags.add_tags(session, item.info_item_id, wanted)
    except info_item_tags.TagError as e:
        await session.rollback()
        return _tags_refused(request, f"Not added: {e}.")
    await session.commit()
    return _tags_row(request, item, "add")


@router.post("/{item_id}/tags/remove", response_class=HTMLResponse)
async def remove_tag(
    item_id: str,
    request: Request,
    tag: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: remove exactly ``tag`` from the item's set (archiver#362).

    One the item lacks (a stale tab) changes nothing. Success re-renders the
    row, focus on its label: the × that was clicked is gone.
    """
    item = await _resolve_item(item_id, session)
    item = await info_item_tags.remove_tag(session, item.info_item_id, tag)
    await session.commit()
    return _tags_row(request, item, "remove")


# ---------------------------------------------------------------------------
# The Overview's Identifiers row  (archiver#664)
# ---------------------------------------------------------------------------
#
# The item's identifiers, an Add (a catalog type and a value) and × on a mutable
# type's value, through info_item_identifiers - the API's service, so its rules
# are the API's. Its own swap target, `#ii-identifiers`; a refusal is a 422 into
# `#ii-identifiers-error`. Nothing announces: identifiers ride no stream.


async def _identifiers_row_context(item: InfoItem, session: AsyncSession) -> dict:
    """The Identifiers row's context: one builder for the page and both swaps.

    ``identifiers`` pairs each held row with its type, by slug then value;
    ``identifier_types`` is the whole catalog, the Add form's choices.

    The held rows are read first: a type is never deleted, so the later catalog
    read covers every type they name, even one created and attached in between
    (each statement sees what committed before it, CR 4).
    """
    held = await info_item_identifiers.identifiers_for(session, [item.info_item_id])
    types = await info_item_identifiers.all_types(session)
    by_id = {t.id: t for t in types}
    return {
        "item": item,
        "identifiers": [
            (row.identifier, by_id[row.identifier.type_id])
            for row in held.get(item.info_item_id, [])
        ],
        "identifier_types": types,
    }


async def _identifiers_row(
    request: Request,
    item: InfoItem,
    session: AsyncSession,
    swapped: str,
    chosen_type: str | None = None,
) -> HTMLResponse:
    """The row after a swap; ``chosen_type`` keeps an add's type selected (CR 3)."""
    context = await _identifiers_row_context(item, session)
    return _templates.TemplateResponse(
        request,
        "info_items/_identifiers_row.html",
        {**context, "swapped": swapped, "chosen_type": chosen_type},
    )


def _identifier_refused(
    request: Request, message: str, holder: InfoItem | None = None
) -> HTMLResponse:
    return _templates.TemplateResponse(
        request,
        "info_items/_identifiers_error.html",
        {"message": message, "holder": holder},
        status_code=422,
    )


async def _identifier_refusal(
    request: Request, session: AsyncSession, e: info_item_identifiers.IdentifierError, value: str
) -> HTMLResponse:
    """A refusal in the operator's words: the type by its display name (archiver#664)."""
    if isinstance(e, info_item_identifiers.UnknownIdentifierTypeError):
        return _identifier_refused(request, f"Not added: {e}.")
    name = (await info_item_identifiers.type_by_slug(session, e.slug)).display_name
    if isinstance(e, info_item_identifiers.IdentifierValueInvalidError):
        return _identifier_refused(
            request, f"Not added: that is not a valid {name}. It must match {e.pattern}."
        )
    if isinstance(e, info_item_identifiers.IdentifierTakenError):
        holder = await session.get(InfoItem, e.holder)
        return _identifier_refused(
            request, f"Not added: {name} {value} is held by another item.", holder
        )
    if isinstance(e, info_item_identifiers.IdentifierConflictError):
        return _identifier_refused(
            request,
            f"Not added: this item already holds {name} {e.existing_value}, "
            f"and a {name} takes one value per item.",
        )
    if isinstance(e, info_item_identifiers.IdentifierLockedError):
        return _identifier_refused(
            request,
            f"Not removed: a {name} is never removed once set. "
            "Deleting the item is the only way to free it.",
        )
    # A refusal added to the service later: its own words, not a wrong reason (CR 6).
    return _identifier_refused(request, f"Not changed: {e}.")


@router.post("/{item_id}/identifiers", response_class=HTMLResponse)
async def add_identifier(
    item_id: str,
    request: Request,
    type_slug: str = Form(default=""),
    value: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: attach (``type_slug``, ``value``) to the item (archiver#664).

    The value is trimmed (a paste carries whitespace) and NUL-free, as every
    dashboard text input; nothing left is a 422. The slug loses any NUL too,
    which Postgres refuses, so a forged one reads as an unknown type, inline.
    A pair the item already holds changes nothing. Success re-renders the row,
    the type just used still selected, focus back in the value input.
    """
    item = await _resolve_item(item_id, session)
    type_slug = type_slug.replace("\x00", "")
    wanted = free_text(value)
    if wanted is None:
        return _identifier_refused(request, "No value given.")
    if len(wanted) > IDENTIFIER_VALUE_MAX:
        return _identifier_refused(
            request, f"Not added: longer than {IDENTIFIER_VALUE_MAX} characters."
        )
    try:
        await info_item_identifiers.add_identifier(session, item.info_item_id, type_slug, wanted)
    except info_item_identifiers.InfoItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except info_item_identifiers.IdentifierError as e:
        await session.rollback()
        return await _identifier_refusal(request, session, e, wanted)
    await session.commit()
    return await _identifiers_row(request, item, session, "add", type_slug)


@router.post("/{item_id}/identifiers/{identifier_id}/remove", response_class=HTMLResponse)
async def remove_identifier(
    item_id: str,
    identifier_id: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: remove one of the item's identifiers (archiver#664).

    One already gone (a stale tab) changes nothing. An immutable type's value
    (``co_ulid``'s) is a 422: the row offers no ×, so only a forged or stale
    post reaches it. Success re-renders the row, focus on its label.
    """
    item = await _resolve_item(item_id, session)
    try:
        wanted = ULID.from_str(identifier_id)
    except ValueError:
        return await _identifiers_row(request, item, session, "remove")
    try:
        await info_item_identifiers.remove_identifier(session, item.info_item_id, wanted)
    except info_item_identifiers.InfoItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except info_item_identifiers.IdentifierNotFoundError:
        pass
    except info_item_identifiers.IdentifierLockedError as e:
        await session.rollback()
        return await _identifier_refusal(request, session, e, "")
    await session.commit()
    return await _identifiers_row(request, item, session, "remove")


# ---------------------------------------------------------------------------
# The Overview's name  (archiver#474)
# ---------------------------------------------------------------------------
#
# Dashboard only (operator, 2026-12-01): no API route. Its own swap target,
# `#ii-name`; a refusal is a 422 into `#ii-name-error`. Nothing announces.


@router.put("/{item_id}/name", response_class=HTMLResponse)
async def put_name(
    item_id: str,
    request: Request,
    name: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: rename the item through ``rename_info_item`` (archiver#474).

    Stores the trimmed name and answers with the row plus a top-level
    ``<title>`` (htmx sets ``document.title`` from it), focus on the heading. A
    blank name or one over the column's 200 characters is a 422 into the row's
    inline error, storing nothing. Saving the stored name writes and logs
    nothing. A rename logs one INFO line - old and new name, and the actor by
    ``app_users.id``, never an email (#567's rule). Two tabs: last write wins.
    """
    item = await _resolve_item(item_id, session)
    try:
        rename = await rename_info_item(session, item.info_item_id, name)
    except InfoItemNameError as e:
        await session.rollback()  # end _resolve_item's read before the render (#405)
        return _templates.TemplateResponse(
            request,
            "info_items/_name_error.html",
            {"message": f"Not renamed: {e}."},
            status_code=422,
        )
    except RenameItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    await session.commit()
    if rename is not None:
        item = rename.item
        logger.info(
            "info item renamed",
            extra={
                "info_item_id": str(item.info_item_id),
                "old_name": rename.old_name,
                "new_name": rename.new_name,
                "surface": "dashboard",
                "changed_by": str(user.id),
            },
        )
    return _templates.TemplateResponse(
        request, "info_items/_name_row.html", {"item": item, "swapped": True}
    )


# ---------------------------------------------------------------------------
# The Replication section's Path fields block  (archiver#307, #654)
# ---------------------------------------------------------------------------
#
# Its own swap target, `#ii-rep-fields`, beside the assignments table rather
# than inside it: the table polls every two seconds while a command is open,
# and a poll must never clobber a half-edited form. It re-fetches itself on a
# sibling's `replicationChanged` instead (docs/HTMX.md § Blocks that share a
# section).

_FIELDS_SOURCE = "fields"


# A group's flash: `rf-flash-<assignment ULID>`; anything else is the block's own.
_FLASH_ID = re.compile(r"rf-flash-[0-9A-HJKMNP-TV-Z]{26}")
_BLOCK_FLASH = "rep-fields-flash"


async def _active_assigned(
    item_id: ULID, session: AsyncSession
) -> list[tuple[InfoItemRepSpec, RepSpec]]:
    """Each active assignment with its RepSpec, in the Destinations table's order."""
    rows = await session.execute(
        select(InfoItemRepSpec, RepSpec)
        .join(RepSpec, InfoItemRepSpec.rep_spec_id == RepSpec.rep_spec_id)
        .where(
            InfoItemRepSpec.info_item_id == item_id,
            InfoItemRepSpec.deactivated_at.is_(None),
        )
        .order_by(InfoItemRepSpec.activated_at, InfoItemRepSpec.id)
    )
    return [(assignment, spec) for assignment, spec in rows]


async def _rep_fields_context(item: InfoItem, session: AsyncSession) -> dict:
    """The Path fields block's context: one builder for the page, the re-fetch and the save.

    A group per destination whose spec requires fields (archiver#654), in the
    Destinations table's order, each with the path the stored bag renders. Other
    fields are the stored keys no destination claims. Values read through
    ``effective_rep_fields`` over the item's linked Power Map org (archiver#304),
    from the local snapshot: no Power Map call, so nothing outbound on this path
    (#405). ``has_fields`` is false with no group and no stored key, and then
    the block renders only its root, so a later re-fetch can still fill it.
    """
    bag = dict(item.rep_fields or {})
    assigned = await _active_assigned(item.info_item_id, session)
    org = await load_org_values(session, item)
    groups = build_field_groups(
        bag,
        assigned,
        occasion=await preview_occasion(session, item.info_item_id),
        org=org,
        item_name=item.name,
    )
    other = build_fields(
        bag,
        [(spec.name, spec.document or {}) for _, spec in assigned],
        org=org,
        item_name=item.name,
    ).other_fields
    return {
        "item_id": item.info_item_id,
        "groups": groups,
        "other_fields": other,
        "bag_json": json.dumps(bag, indent=2),
        "has_fields": bool(groups or bag),
    }


def _replication_changed(source: str, flash: tuple[str, str] | None = None) -> str:
    """``HX-Trigger`` for a Replication action that changes what a sibling block renders.

    ``source`` names the block that fired it, so that block's own listener can
    skip the re-fetch: its response already swapped it.
    """
    triggers: dict[str, object] = {"replicationChanged": {"source": source}}
    if flash is not None:
        triggers["showFlash"] = {"level": flash[0], "body": flash[1]}
    return json.dumps(triggers)


@router.get("/{item_id}/rep-fields", response_class=HTMLResponse)
async def rep_fields_block(
    item_id: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX partial: the Path fields block, re-read on a sibling's ``replicationChanged``.

    ``swapped=False``: a re-fetch leaves focus where the operator acted.
    """
    item = await _resolve_item(item_id, session)
    context = await _rep_fields_context(item, session)
    response = _templates.TemplateResponse(
        request,
        "info_items/_rep_fields.html",
        {"user": user, **context, "swapped": False},
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/{item_id}/rep-fields/readout", response_class=HTMLResponse)
async def rep_fields_readout(
    item_id: str,
    request: Request,
    group: str = Query(default=""),
    field_key: list[str] = Query(default=[]),
    field_value: list[str] = Query(default=[]),
    field_type: list[str] = Query(default=[]),
    field_scope: list[str] = Query(default=[]),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: one group's rows and path for the *unsaved* input, out of band.

    The live readout. ``group`` is the destination (an active assignment of this
    item). Its input merges over the stored bag as a save would (``merge_scoped``),
    so a row and the path read what Save would store. Rendered here rather than
    in the browser so the slug is the one render will produce (co-core's
    slugger, through ``effective_rep_fields``). Writes nothing and fires
    nothing. The input is read leniently, because half-typed is its normal state.
    Any other ``group`` answers with nothing.
    """
    item = await _resolve_item(item_id, session)
    assigned = [
        pair
        for pair in await _active_assigned(item.info_item_id, session)
        if str(pair[0].id) == group
    ]
    groups: tuple = ()
    if assigned:
        bag = merge_scoped(
            dict(item.rep_fields or {}),
            parse_fields_form(field_key, field_value, field_type, strict=False),
            field_scope,
        )
        groups = build_field_groups(
            bag,
            assigned,
            occasion=await preview_occasion(session, item.info_item_id),
            org=await load_org_values(session, item),
            item_name=item.name,
        )
    response = _templates.TemplateResponse(
        request, "info_items/_rep_fields_readout.html", {"user": user, "groups": groups}
    )
    response.headers["Cache-Control"] = "no-store"
    return response


@router.patch("/{item_id}/rep-fields", response_class=HTMLResponse)
async def patch_rep_fields(
    item_id: str,
    request: Request,
    rep_fields: str | None = Form(default=None),
    field_key: list[str] = Form(default=[]),
    field_value: list[str] = Form(default=[]),
    field_type: list[str] = Form(default=[]),
    field_scope: list[str] = Form(default=[]),
    flash_id: str = Form(default=""),
    allow_destination_change: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: save the rep_fields bag through ``set_rep_fields``.

    Two bodies, one gate: a form's rows (``field_key``/``field_value``/
    ``field_type``), or "Edit as JSON"'s ``rep_fields`` string, which is also
    what the 409's **Save and move** re-sends. The rows come from one Path
    fields group or from Other fields, and **merge** over the stored bag:
    ``field_scope`` names the keys the form owns, and only those are replaced
    or removed (``merge_scoped``, archiver#654). The JSON replaces the bag whole.
    The same gate as ``PUT
    /info-items/{id}/rep-fields`` (archiver#302): a bag off the v1 shape, or
    one that would break an active assignment, is a 422 naming the RepSpec and
    key; one that moves an assignment's destination is a 409 asking the
    operator to confirm. Both land in the posting form's flash (``flash_id``:
    a group's ``rf-flash-<id>``, else ``#rep-fields-flash``) and leave the
    operator's input on screen.

    Success re-renders the whole block from the stored bag (``HX-Retarget``:
    the form targets the flash) and fires ``replicationChanged``.
    """
    item = await _resolve_item(item_id, session)
    # Echoed into the 409's confirm as a selector, so only a shape it can be.
    target = f"#{flash_id}" if _FLASH_ID.fullmatch(flash_id) else f"#{_BLOCK_FLASH}"

    def flash(status_code: int, **context) -> HTMLResponse:
        return _move_flash(request, status_code, **context)

    if rep_fields is not None:
        try:
            parsed = json.loads(rep_fields) if rep_fields.strip() else {}
            if not isinstance(parsed, dict):
                raise ValueError("rep_fields must be a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            return flash(422, message=f"Invalid rep_fields: {exc}")
    else:
        try:
            parsed = merge_scoped(
                dict(item.rep_fields or {}),
                parse_fields_form(field_key, field_value, field_type),
                field_scope,
            )
        except FieldsFormError as exc:
            return flash(422, message=f"Not saved: {exc}")

    refusal = await _save_fields(
        request,
        session,
        item,
        parsed,
        allow_destination_change=_flag(allow_destination_change),
        confirm_url=f"/dashboard/info-items/{item.info_item_id}/rep-fields",
        confirm_verb="patch",
        target=target,
    )
    if refusal is not None:
        return refusal

    await session.commit()
    response = _templates.TemplateResponse(
        request,
        "info_items/_rep_fields.html",
        {
            "user": user,
            **await _rep_fields_context(item, session),
            "swapped": True,
        },
    )
    response.headers["HX-Retarget"] = "#ii-rep-fields"
    response.headers["HX-Reswap"] = "outerHTML"
    response.headers["HX-Trigger"] = _replication_changed(
        _FIELDS_SOURCE, ("success", "Rep Fields saved.")
    )
    return response


async def _save_fields(
    request: Request,
    session: AsyncSession,
    item: InfoItem,
    bag: dict,
    *,
    allow_destination_change: bool,
    confirm_url: str,
    confirm_verb: str,
    target: str,
    confirm_vals: dict[str, str] | None = None,
) -> HTMLResponse | None:
    """Store ``bag`` through ``set_rep_fields``, or the flash saying why not.

    The one translation of #302's gate for both writers of the bag on this
    page: the Path fields save and the Add flow's Assign (archiver#654). A
    shape or assignment refusal is a 422. A move is a 409 whose **Save and
    move** re-sends ``bag`` exactly, plus ``confirm_vals`` (Assign's own
    fields), to ``confirm_url`` into ``target``. ``None`` means stored, not
    committed.
    """

    def flash(status_code: int, **context) -> HTMLResponse:
        return _move_flash(request, status_code, **context)

    try:
        await set_rep_fields(
            session,
            info_item_id=item.info_item_id,
            rep_fields=bag,
            allow_destination_change=allow_destination_change,
        )
    except AssignItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except RepFieldsInvalidError as e:
        return flash(
            422,
            message=(
                "Not saved: the linked Power Map organization sets these; unlink it to type them."
                if e.linked_org
                else "Not saved: Rep Fields must map each namespace to an object of plain values."
            ),
            problems=[f"{err['path']}: {err['message']}" for err in e.errors],
        )
    except RepFieldsRefusedError as e:
        return flash(
            422,
            message="Not saved: this would break assigned RepSpecs.",
            problems=[
                f"RepSpec '{r.rep_spec_name}': {err['message']}"
                for r in e.refusals
                for err in r.errors
            ],
        )
    except RepFieldsMoveError as e:
        return flash(
            409,
            moves=e.moves,
            occasion=e.occasion,
            lead="Not saved yet: this changes where assigned RepSpecs replicate to.",
            confirm={
                "verb": confirm_verb,
                "url": confirm_url,
                "vals": {
                    **(confirm_vals or {}),
                    "rep_fields": json.dumps(bag),
                    "allow_destination_change": "true",
                },
                "target": target,
                "label": "Save and move",
            },
        )
    return None


# ---------------------------------------------------------------------------
# POST /{item_id}/bind-source
# ---------------------------------------------------------------------------


@router.post("/{item_id}/bind-source")
async def bind_source(
    item_id: str,
    info_source_id: str = Form(...),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Bind an existing InfoSource to this InfoItem."""
    try:
        item_ulid = ULID.from_str(item_id)
    except Exception as e:
        raise DashboardNotFound("Information Item not found") from e

    try:
        source_ulid = ULID.from_str(info_source_id)
    except Exception as e:
        raise_envelope(422, "domain", "info_source_id is not a valid ULID", source_exc=e)

    try:
        await bind_info_source(session, info_item_id=item_ulid, info_source_id=source_ulid)
    except BindItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except BindSourceNotFoundError as e:
        raise DashboardNotFound("Information Source not found") from e
    except ActiveBindingAlreadyExistsError as e:
        raise_envelope(
            409, "conflict", "An active binding already exists for this item", source_exc=e
        )

    await announce_info_item(session, item_ulid)
    await session.commit()
    return RedirectResponse(
        url=f"/dashboard/info-items/{item_id}?tab=sources",
        status_code=303,
    )


# ---------------------------------------------------------------------------
# DELETE /{item_id}/info-sources/{source_id}
# ---------------------------------------------------------------------------


@router.delete("/{item_id}/info-sources/{source_id}")
async def deactivate_source_binding(
    item_id: str,
    source_id: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Set deactivated_at on an InfoItemSource binding (HTMX — removes row)."""
    try:
        item_ulid = ULID.from_str(item_id)
        source_ulid = ULID.from_str(source_id)
    except Exception as e:
        raise DashboardNotFound("Binding not found") from e

    try:
        await deactivate_info_item_source_binding(
            session, info_item_id=item_ulid, info_source_id=source_ulid
        )
    except BindingNotFoundError as e:
        raise DashboardNotFound("Active binding not found") from e

    # Revoked: no active primary remains, and silence would leave the consumer
    # fetching the retired URL until the next mutation.
    await announce_info_item(session, item_ulid)
    await session.commit()
    return Response(status_code=200)


# ---------------------------------------------------------------------------
# The Replication section's Add a destination flow  (archiver#308, #654)
# ---------------------------------------------------------------------------
#
# Its own swap target, `#ii-rep-spec-picker`. Collapsed behind one button. Opened
# (`?add=1`), it offers each unassigned spec. Picked (`&spec=<id>`), it shows
# that spec's required fields inline, a live path preview, and Assign with
# "replicate now". The state rides the block's own re-fetch URL, so a sibling's
# `replicationChanged` keeps the flow where the operator left it. Assign saves
# the fields, assigns and replicates in one transaction, and answers with the
# block collapsed.

_PICKER_SOURCE = "picker"
_ADD_FLASH = "rf-add-flash"
_GONE_SPEC = "That Replication Spec no longer exists. Reload to see the current list."


class _Picked(NamedTuple):
    """The spec picked in the open flow, judged against a bag."""

    entry: PickerEntry
    rows: tuple
    scope: tuple[str, ...]


async def _unassigned_specs(item: InfoItem, session: AsyncSession) -> list[RepSpec]:
    active = select(InfoItemRepSpec.rep_spec_id).where(
        InfoItemRepSpec.info_item_id == item.info_item_id,
        InfoItemRepSpec.deactivated_at.is_(None),
    )
    return list(
        (
            await session.execute(
                select(RepSpec)
                .where(RepSpec.rep_spec_id.not_in(active))
                .order_by(RepSpec.name, RepSpec.rep_spec_id)
            )
        ).scalars()
    )


def _pick(bag: dict, spec: RepSpec, *, occasion, org, item_name: str) -> _Picked:
    """``spec`` judged on ``bag``: its readiness and path, and the fields it needs."""
    (entry,) = build_picker(bag, [spec], occasion=occasion, org=org)
    rows = build_fields(bag, [(spec.name, spec.document or {})], org=org, item_name=item_name).rows
    scope = tuple(dict.fromkeys(k for r in rows for k in (r.key, *(o.key for o in r.overrides))))
    return _Picked(entry, rows, scope)


async def _rep_spec_picker_context(
    item: InfoItem,
    session: AsyncSession,
    *,
    add: bool = False,
    spec: str = "",
) -> dict:
    """The Add flow's context: one builder for the page, the re-fetch and Assign.

    ``entries`` is every spec not actively assigned, by name, each judged by the
    gate ``assign_rep_spec`` refuses on, so the choice can say why one is
    disabled. ``picked`` is ``spec`` when it names one of them: its rows,
    prefilled from the stored bag, and its path previewed against the revision
    ``issue_for_assignment`` would replicate, or a labelled example occasion
    when there is none.
    """
    specs = await _unassigned_specs(item, session) if add else []
    bag = dict(item.rep_fields or {})
    occasion = await preview_occasion(session, item.info_item_id)
    org = await load_org_values(session, item)
    entries = build_picker(bag, specs, occasion=occasion, org=org)
    chosen = next((s for s in specs if str(s.rep_spec_id) == spec.strip()), None)
    has_specs = bool(entries) or bool(await session.scalar(select(func.count(RepSpec.rep_spec_id))))
    return {
        "item_id": item.info_item_id,
        "add_open": add,
        "entries": entries,
        "has_specs": has_specs,
        "preview_occasion": occasion,
        "picked": (
            _pick(bag, chosen, occasion=occasion, org=org, item_name=item.name) if chosen else None
        ),
    }


async def _render_picker(
    request: Request,
    *,
    user,
    item: InfoItem,
    session: AsyncSession,
    focus: str | None = None,
    add: bool = False,
    spec: str = "",
) -> HTMLResponse:
    """The flow from the rows as they stand; ``focus`` names the element a swap focuses."""
    context = await _rep_spec_picker_context(item, session, add=add, spec=spec)
    response = _templates.TemplateResponse(
        request, "info_items/_rep_spec_picker.html", {"user": user, **context, "focus": focus}
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _flag(value: str) -> bool:
    """A form or query flag. A str parsed by hand: FastAPI's bool coercion fails as JSON (#86)."""
    return value.strip().lower() in ("1", "true")


@router.get("/{item_id}/rep-spec-picker", response_class=HTMLResponse)
async def rep_spec_picker(
    item_id: str,
    request: Request,
    add: str = Query(default=""),
    spec: str = Query(default=""),
    focus: str = Query(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX partial: the Add flow, collapsed, open (``add``) or with a spec picked.

    The block's own buttons (open, Cancel) and its choice GET this, and so does
    its re-fetch on a sibling's ``replicationChanged``. ``focus`` is the
    buttons': open focuses the choice, Cancel the open button. Picking a spec
    and a re-fetch leave focus where it is (htmx restores it by id).
    """
    item = await _resolve_item(item_id, session)
    open_flow = _flag(add)
    target = None
    if _flag(focus):
        target = "ii-add-spec" if open_flow else "ii-add-destination"
    return await _render_picker(
        request, user=user, item=item, session=session, focus=target, add=open_flow, spec=spec
    )


@router.get("/{item_id}/rep-spec-picker/readout", response_class=HTMLResponse)
async def rep_spec_picker_readout(
    item_id: str,
    request: Request,
    spec: str = Query(default=""),
    field_key: list[str] = Query(default=[]),
    field_value: list[str] = Query(default=[]),
    field_type: list[str] = Query(default=[]),
    field_scope: list[str] = Query(default=[]),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: the picked spec's rows, readiness and path for the *unsaved* input, out of band.

    The Add flow's live readout (archiver#654). The input merges over the stored
    bag as Assign would merge it. Writes nothing and fires nothing; any other
    ``spec`` answers with nothing.
    """
    item = await _resolve_item(item_id, session)
    chosen = next(
        (s for s in await _unassigned_specs(item, session) if str(s.rep_spec_id) == spec.strip()),
        None,
    )
    picked = None
    occasion = await preview_occasion(session, item.info_item_id)
    if chosen is not None:
        bag = merge_scoped(
            dict(item.rep_fields or {}),
            parse_fields_form(field_key, field_value, field_type, strict=False),
            field_scope,
        )
        picked = _pick(
            bag,
            chosen,
            occasion=occasion,
            org=await load_org_values(session, item),
            item_name=item.name,
        )
    response = _templates.TemplateResponse(
        request,
        "info_items/_rep_spec_picker_readout.html",
        {"user": user, "picked": picked, "preview_occasion": occasion},
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _assigned_flash(label: str, *, refusal, issued, latest) -> tuple[str, str]:
    """The one toast for an Assign: what was assigned, then what "replicate now" did."""
    if refusal is None and issued is None and latest is None:
        return "success", f"Assigned {label}."
    outcome = json.loads(outcome_flash_header(refusal=refusal, issued=issued, latest=latest))
    level, body = outcome["showFlash"]["level"], outcome["showFlash"]["body"]
    if refusal is not None:
        return "warning", f"Assigned {label}. Not replicated: {body}"
    return ("success" if level == "success" else "warning"), f"Assigned {label}. {body}"


@router.post("/{item_id}/rep-spec-picker/assign", response_class=HTMLResponse)
async def assign_from_picker(
    item_id: str,
    request: Request,
    rep_spec_id: str = Form(...),
    rep_fields: str | None = Form(default=None),
    field_key: list[str] = Form(default=[]),
    field_value: list[str] = Form(default=[]),
    field_type: list[str] = Form(default=[]),
    field_scope: list[str] = Form(default=[]),
    replicate_now: str = Form(default=""),
    allow_destination_change: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: save the picked spec's fields, assign it, and maybe replicate now (archiver#654).

    One transaction, in order:

    1. **The fields.** The form's rows merge over the stored bag
       (``merge_scoped``), or the 409's confirm re-sends ``rep_fields`` whole.
       A changed bag goes through ``set_rep_fields``, so its 422 and its move
       409 are the Path fields save's own, landing in ``#rf-add-flash``.
       The 409's **Save and move** re-sends this whole request.
    2. **The assignment**, through ``assign_rep_spec``. Its refusal is a 200
       into ``#rf-add-flash`` (``#picker-refusal``, ``role="alert"``; htmx
       discards a 4xx body, docs/STYLE.md), rolled back with the fields.
       The provider is re-checked here: a disabled option is only a template
       gate (#167).
    3. **Replicate now**, when asked, through ``issue_for_assignment`` as the
       row action does (``trigger='manual'``). Its refusal leaves the
       assignment standing, since new content will still replicate.

    Success answers with the block collapsed (``HX-Retarget``: the form
    targets the flash), focuses the open button, fires
    ``replicationChanged`` (``picker``), and toasts once for both writes.
    """
    item = await _resolve_item(item_id, session)

    def refused(message: str) -> HTMLResponse:
        response = HTMLResponse(
            f'<p id="picker-refusal" class="text-danger text-sm" role="alert">'
            f"Not assigned: {html_escape(message)}</p>"
        )
        response.headers["HX-Retarget"] = f"#{_ADD_FLASH}"
        response.headers["HX-Reswap"] = "innerHTML"
        return response

    try:
        rs_ulid = ULID.from_str(rep_spec_id.strip())
    except ValueError:
        return refused(_GONE_SPEC)
    # Columns, not the instance (CR 1): assign_rep_spec re-reads the spec FOR
    # UPDATE without populate_existing, so an instance loaded here would keep
    # its attributes - a draft edited in between would be gated on its old
    # document and frozen on the new one (#83).
    row = (
        await session.execute(
            select(RepSpec.name, RepSpec.provider).where(RepSpec.rep_spec_id == rs_ulid)
        )
    ).one_or_none()
    if row is None:
        return refused(_GONE_SPEC)
    name, provider = row
    label = f"RepSpec '{name}'"
    if provider in UNWRITABLE_PROVIDERS:
        return refused(f"{label} cannot be assigned: {UNWRITABLE_PROVIDERS[provider]}.")

    stored = dict(item.rep_fields or {})
    if rep_fields is not None:
        try:
            bag = json.loads(rep_fields) if rep_fields.strip() else {}
            if not isinstance(bag, dict):
                raise ValueError("rep_fields must be a JSON object")
        except (json.JSONDecodeError, ValueError) as exc:
            return _move_flash(request, 422, message=f"Invalid rep_fields: {exc}")
    else:
        try:
            bag = merge_scoped(
                stored, parse_fields_form(field_key, field_value, field_type), field_scope
            )
        except FieldsFormError as exc:
            return _move_flash(request, 422, message=f"Not saved: {exc}")
    wants_replication = _flag(replicate_now)
    # The fields and the assignment are one write: a SAVEPOINT, so a refusal
    # undoes exactly this request's writes and keeps neither.
    write = await session.begin_nested()
    if bag != stored:
        refusal = await _save_fields(
            request,
            session,
            item,
            bag,
            allow_destination_change=_flag(allow_destination_change),
            confirm_url=f"/dashboard/info-items/{item.info_item_id}/rep-spec-picker/assign",
            confirm_verb="post",
            target=f"#{_ADD_FLASH}",
            confirm_vals={
                "rep_spec_id": str(rs_ulid),
                "replicate_now": "true" if wants_replication else "",
            },
        )
        if refusal is not None:
            await write.rollback()
            return refusal

    try:
        assignment = await assign_rep_spec(
            session, info_item_id=item.info_item_id, rep_spec_id=rs_ulid
        )
    except AssignItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except (
        RepSpecNotFoundError,
        RepSpecInvalidError,
        RepFieldsIncompleteError,
        RepFieldsUnrenderableError,
        DuplicateAssignmentError,
    ) as e:
        await write.rollback()
        return refused(_assign_refusal(label, e))
    await write.commit()

    issue_refusal: ManualIssuanceError | None = None
    issued: ReplicationCommand | None = None
    latest: ReplicationCommand | None = None
    if wants_replication:
        try:
            issued = (
                await issue_for_assignment(session, assignment, actor=Actor.dashboard(user.id))
            ).issued
        except ManualIssuanceError as e:
            issue_refusal = e
    await session.commit()
    if wants_replication and issued is None and issue_refusal is None:
        latest = (await recent_commands_by_assignment(session, [assignment.id], limit=1)).get(
            assignment.id, [None]
        )[0]
    response = await _render_picker(
        request, user=user, item=item, session=session, focus="ii-add-destination"
    )
    level, body = _assigned_flash(label, refusal=issue_refusal, issued=issued, latest=latest)
    response.headers["HX-Retarget"] = "#ii-rep-spec-picker"
    response.headers["HX-Reswap"] = "outerHTML"
    response.headers["HX-Trigger"] = _replication_changed(_PICKER_SOURCE, (level, body))
    return response


def _assign_refusal(label: str, e: Exception) -> str:
    """``assign_rep_spec``'s refusal, in #301's words."""
    if isinstance(e, RepSpecNotFoundError):
        return _GONE_SPEC
    if isinstance(e, RepSpecInvalidError):
        return (
            f"{label} cannot be assigned: its document fails validation: "
            f"{first_document_error(e.errors)}. "
            "Edit it if it has never been assigned; otherwise create a corrected spec."
        )
    if isinstance(e, RepFieldsIncompleteError):
        missing = ", ".join(m.get("path", "").strip("/").replace("/", ".") for m in e.missing)
        return f"This item's Rep Fields lack what {label} requires: {missing}."
    if isinstance(e, RepFieldsUnrenderableError):
        return f"This item's Rep Fields cannot render the path of {label}: {e.reason}"
    return (
        f"{label} is already assigned to this item. Deactivate that assignment first to replace it."
    )


# ---------------------------------------------------------------------------
# DELETE /{item_id}/rep-spec-assignments/{aid}
# ---------------------------------------------------------------------------


async def _rep_spec_assignments_context(item_id: ULID, session: AsyncSession) -> dict:
    """The Replication Specs section's context, including whether to keep asking.

    One builder for every render site - the detail page as well as the three
    swaps (CR 12). Wired only to the swaps, the detail page rendered the section
    without ``poll`` at all, so a reload while a command was in flight produced
    an inert section: archiver#212's defect surviving on the most ordinary path
    to this screen. The RepSpec twin routed all four of its sites from the
    start, so the two screens disagreed.

    ``tests/dashboard/test_partial_contracts.py`` now holds every render site
    to spreading this, including ones no test renders (archiver#219).
    """
    irs_rows, rep_specs_by_id, recent = await _load_active_rep_spec_assignments(item_id, session)
    latest_commands = {aid: commands[0] for aid, commands in recent.items()}
    item = await session.get(InfoItem, item_id)
    destinations = build_destinations(
        irs_rows,
        rep_specs_by_id,
        recent,
        bag=dict(item.rep_fields or {}) if item is not None else {},
        occasion=await preview_occasion(session, item_id),
        org=await load_org_values(session, item) if item is not None else None,
        cap=HISTORY_CAP,
    )
    return {
        "item_id": item_id,
        "destinations": destinations,
        "latest_commands": latest_commands,
        "replicate_warning": await _replicate_warning(item_id, session) if irs_rows else None,
        "poll": live_poll(latest_commands),
        "poll_interval_seconds": POLL_INTERVAL_SECONDS,
    }


async def _replicate_warning(item_id: ULID, session: AsyncSession):
    """The row warning: what *Replicate now* would read, when it deserves a look (archiver#654).

    What remains of the Persistence block (#299) on this section. The revision
    is the one ``issue_for_assignment`` reads, the active binding's latest; no
    binding or no revision, no warning (Replicate now refuses those itself).
    """
    info_source_id = await session.scalar(
        select(InfoItemSource.info_source_id).where(
            InfoItemSource.info_item_id == item_id,
            InfoItemSource.deactivated_at.is_(None),
        )
    )
    if info_source_id is None:
        return None
    revision = await latest_revision_for_source(session, info_source_id)
    if revision is None:
        return None
    return replicate_read_warning(revision, now=datetime.now(UTC))


async def _render_rep_spec_assignments(
    request: Request,
    *,
    user,
    item_id: ULID,
    session: AsyncSession,
    swapped: bool,
) -> tuple[HTMLResponse, dict[ULID, ReplicationCommand]]:
    """Render the assignments section from the rows as they stand right now.

    One renderer for all three callers - the deactivate swap, the Replicate now
    swap and the poll - because the polling attributes are derived from the same
    ``latest_commands`` the badges are (archiver#212). Rendered anywhere else,
    a section could show a terminal badge while still asking for updates, or
    stop asking while a command was open.

    ``swapped`` stays the caller's to decide: it runs the focus script, which
    belongs to a swap the operator caused and not to a tick of the clock.

    Returns the rendered response and the commands it was rendered from. Reading
    them a second time for the flash header would let the message describe a
    different read than the table beside it.
    """
    context = await _rep_spec_assignments_context(item_id, session)
    return _templates.TemplateResponse(
        request,
        "info_items/_rep_spec_assignments.html",
        {"user": user, **context, "swapped": swapped},
    ), context["latest_commands"]


# ---------------------------------------------------------------------------
# GET /{item_id}/rep-spec-assignments  (archiver#212)
# ---------------------------------------------------------------------------
#
# The second render. A replication is issued synchronously but closed by the
# ``content.artifacts`` writeback a bus round trip later, so the swap the POST
# returns is necessarily too early to show the outcome - it renders while the
# command is still ``requested``, and nothing re-rendered when the fact landed.


@router.get("/{item_id}/rep-spec-assignments", response_class=HTMLResponse)
async def rep_spec_assignments_section(
    item_id: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX partial: the Replication Specs section, re-read.

    Polled while a command is open rather than pushed, because the fact arrives
    on the bus in the *server* process and the dashboard holds no connection to
    the browser. ``swapped=False``: a poll must not move focus.
    """
    item = await _resolve_item(item_id, session)
    response, _ = await _render_rep_spec_assignments(
        request, user=user, item_id=item.info_item_id, session=session, swapped=False
    )
    # A fragment fetched every two seconds is the one response here that must
    # never come from a cache: a stale body would freeze the section on a state
    # that reads as authoritative, which is the defect #212 exists to fix
    # wearing a different hat (CR 15).
    response.headers["Cache-Control"] = "no-store"
    return response


@router.get("/{item_id}/rep-spec-assignments/{aid}/history", response_class=HTMLResponse)
async def rep_spec_assignment_history(
    item_id: str,
    aid: str,
    request: Request,
    before: str = Query(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: a destination's next ``HISTORY_PAGE`` earlier occasions after ``before`` (#654).

    *Show more* in a row's history. It answers with table rows that replace the
    *Show more* row, ending in another one while older occasions remain. It
    reads only and fires nothing. A poll tick re-renders the history at its
    first ``HISTORY_CAP``, which is documented: the poll runs only while a
    command is open.
    """
    try:
        item_ulid = ULID.from_str(item_id)
        aid_ulid = ULID.from_str(aid)
    except ValueError as e:
        raise DashboardNotFound("Assignment not found") from e
    assignment = await session.get(InfoItemRepSpec, aid_ulid)
    if assignment is None or assignment.info_item_id != item_ulid:
        raise DashboardNotFound("Assignment not found")
    page = await commands_before(session, aid_ulid, before=before, limit=HISTORY_PAGE + 1)
    response = _templates.TemplateResponse(
        request,
        "info_items/_rep_history_rows.html",
        {
            "user": user,
            "item_id": item_ulid,
            "assignment": assignment,
            "commands": page[:HISTORY_PAGE],
            "more": len(page) > HISTORY_PAGE,
        },
    )
    response.headers["Cache-Control"] = "no-store"
    return response


# ---------------------------------------------------------------------------


@router.delete("/{item_id}/rep-spec-assignments/{aid}", response_class=HTMLResponse)
async def deactivate_rep_spec_assignment(
    item_id: str,
    aid: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Deactivate a RepSpec assignment and re-render the assignments section (HTMX).

    The re-rendered `_rep_spec_assignments.html` fragment updates the table +
    empty-state in one swap and moves focus to the section heading.
    """
    try:
        item_ulid = ULID.from_str(item_id)
        aid_ulid = ULID.from_str(aid)
    except Exception as e:
        raise DashboardNotFound("Assignment not found") from e

    assignment = await session.get(InfoItemRepSpec, aid_ulid)
    if assignment is None or assignment.info_item_id != item_ulid:
        raise DashboardNotFound("Assignment not found")

    # Idempotent: don't overwrite the original deactivation timestamp on a repeat call.
    if assignment.deactivated_at is None:
        assignment.deactivated_at = datetime.now(UTC)
        await session.flush()
        await session.commit()

    response, _ = await _render_rep_spec_assignments(
        request, user=user, item_id=item_ulid, session=session, swapped=True
    )
    # The Fields rows come from the active assignments, and the picker lists the
    # specs not assigned, so this changed both (archiver#307, #308).
    response.headers["HX-Trigger"] = _replication_changed("assignments")
    return response


# ---------------------------------------------------------------------------
# POST /{item_id}/rep-spec-assignments/{aid}/replicate  (archiver#171)
# ---------------------------------------------------------------------------
#
# This replaced ``PATCH .../public-url``. That route let an author type a URL
# into a column #170 gave an automated writer, so the next occasion silently
# clobbered whatever they entered — #143's "do not ship a column that silently
# populates", from the other direction.


@router.post("/{item_id}/rep-spec-assignments/{aid}/replicate", response_class=HTMLResponse)
async def replicate_assignment_now(
    request: Request,
    item_id: str,
    aid: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Issue one replication occasion for this assignment; re-renders the section.

    Closes a real gap: a new assignment on *stable* content never replicates,
    because issuance is triggered by a new revision and a stable InfoItem may
    never produce one.

    **Every outcome is a 200 that re-renders, and every outcome flashes.** A
    refusal the service would not record rides an ``HX-Trigger`` error toast
    because htmx discards a 4xx, so raising one reaches the operator as nothing
    at all (CR #36); an issued command confirms at ``success`` and a recorded
    skip warns, because silence is the wrong confirmation for an action that
    writes somewhere permanent (CR #42).

    Re-renders the whole section rather than the single row, matching the
    Deactivate beside it: the swap destroys the button that was clicked, so it
    has to move focus off it (CR #37).

    **No ``replicationChanged``** (archiver#307), unlike Deactivate: an occasion
    changes nothing a sibling block renders, and the Path fields block's re-fetch
    would discard whatever the operator had typed there and not yet saved.
    """
    try:
        item_ulid = ULID.from_str(item_id)
        aid_ulid = ULID.from_str(aid)
    except Exception as e:
        raise DashboardNotFound("Assignment not found") from e

    assignment = await session.get(InfoItemRepSpec, aid_ulid)
    if assignment is None or assignment.info_item_id != item_ulid:
        raise DashboardNotFound("Assignment not found")

    refusal: ManualIssuanceError | None = None
    issued: ReplicationCommand | None = None
    try:
        issued = (
            await issue_for_assignment(session, assignment, actor=Actor.dashboard(user.id))
        ).issued
    except ManualIssuanceError as e:
        # No rollback: every refusal path raises before writing anything, and a
        # rollback here would only risk discarding the caller's own work.
        refusal = e
    else:
        await session.commit()

    response, latest_commands = await _render_rep_spec_assignments(
        request, user=user, item_id=item_ulid, session=session, swapped=True
    )
    response.headers["HX-Trigger"] = outcome_flash_header(
        refusal=refusal, issued=issued, latest=latest_commands.get(assignment.id)
    )
    return response


# ---------------------------------------------------------------------------
# POST /{item_id}/swap-primary-source
# ---------------------------------------------------------------------------


@router.post("/{item_id}/swap-primary-source")
async def swap_primary_source(
    item_id: str,
    request: Request,
    url: str = Form(default=""),
    source_specs: str = Form(default="[]"),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Author new InfoSource inline and make it the item's primary.

    The swap is ``swap_primary_source`` (archiver#45), the core tool behind
    ``PUT /api/v1/info-items/{id}/primary-source``: one announcement, carrying
    the final state, which Watcher reconciles off ``info.registry``.
    """
    item = await _resolve_item(item_id, session)

    try:
        canonical_url = canonicalize_url(url)
    except ValueError as exc:
        return HTMLResponse(
            f'<div id="swap-error" role="alert" aria-live="polite" aria-atomic="true">'
            f'<p class="text-danger">Invalid URL: {html_escape(str(exc))}</p>'
            "</div>",
            status_code=422,
        )

    try:
        specs = json.loads(source_specs) if source_specs.strip() else []
        if not isinstance(specs, list):
            raise ValueError("must be a JSON array")
    except (json.JSONDecodeError, ValueError) as exc:
        return HTMLResponse(
            f'<div id="swap-error" role="alert" aria-live="polite" aria-atomic="true">'
            f'<p class="text-danger">Invalid source specs: {html_escape(str(exc))}</p>'
            "</div>",
            status_code=422,
        )

    try:
        new_src = await create_info_source(session, url=canonical_url, source_specs=specs)
    except (
        InvalidUrlError,
        InvalidSourceSpecError,
        MixedAlgorithmFamilyError,
        CreateInfoSourceError,
    ) as exc:
        return HTMLResponse(
            f'<div id="swap-error" role="alert" aria-live="polite" aria-atomic="true">'
            f'<p class="text-danger">Could not create source: {html_escape(str(exc))}</p>'
            "</div>",
            status_code=422,
        )

    await swap_primary_binding(
        session, info_item_id=item.info_item_id, info_source_id=new_src.info_source_id
    )
    await session.commit()

    return Response(
        status_code=204,
        headers={"HX-Redirect": f"/dashboard/info-items/{item_id}"},
    )


# ---------------------------------------------------------------------------
# POST /{item_id}/swap-primary-by-id
# ---------------------------------------------------------------------------


@router.post("/{item_id}/swap-primary-by-id")
async def swap_primary_by_id(
    item_id: str,
    info_source_id: str = Form(...),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Swap primary source to an existing InfoSource by ULID.

    Runs ``swap_primary_source`` (archiver#45): one announcement for the swap,
    nothing written when the source is already primary, and a new tenure row
    for a previous primary (archiver#392).
    """
    item = await _resolve_item(item_id, session)

    try:
        source_ulid = ULID.from_str(info_source_id)
    except Exception:
        return HTMLResponse(
            '<div id="swap-by-id-error" role="alert" aria-live="polite" aria-atomic="true">'
            '<p class="text-danger">Invalid InfoSource ID — must be a ULID.</p>'
            "</div>",
            status_code=422,
        )

    new_src = await session.get(InfoSource, source_ulid)
    if new_src is None:
        raise DashboardNotFound("Information Source not found")

    await swap_primary_binding(
        session, info_item_id=item.info_item_id, info_source_id=new_src.info_source_id
    )
    await session.commit()

    return Response(
        status_code=204,
        headers={"HX-Redirect": f"/dashboard/info-items/{item_id}"},
    )


# ---------------------------------------------------------------------------
# Watcher proxy helpers
# ---------------------------------------------------------------------------


def _format_spec_summary(source_specs: list) -> str:
    """Return a brief spec summary: '<algorithm> · N spec(s)', or 'Not extracted' for ``[]``.

    ``[]`` is the stated "not extracted" state of a URL-only media item
    (archiver#696), so it reads as that, not as a missing value.

    The ``to_dict()`` arm dates from when this also rendered SDK models; it is
    kept because the summary is defensive by design and a stored spec is not
    guaranteed to be a plain dict.
    """
    if not source_specs:
        return "Not extracted"
    try:
        spec = source_specs[0]
        spec_dict: dict = spec.to_dict() if hasattr(spec, "to_dict") else spec
        algo = spec_dict.get("extraction", {}).get("algorithm", "")
    except (AttributeError, IndexError, TypeError):
        algo = ""
    n = len(source_specs)
    parts = []
    if algo:
        parts.append(algo)
    parts.append(f"{n} spec{'s' if n != 1 else ''}")
    return " · ".join(parts)


_POLICY_WRITE_FAILED_FLASH = "Couldn't update the watch state — the change was not saved."
# The routes' own announceability gate (archiver#167); the copy names what
# closes the gap, as the nothing-to-fetch panel does.
_UNANNOUNCEABLE_FLASH = (
    "Not saved — this item has no active source with extraction specs, "
    "so there is no watch policy to announce."
)


async def _watch_template_context(session: AsyncSession, item: InfoItem) -> dict:
    """Panel context from local state alone — no SDK at all (archiver#151, #142).

    ``watch_status`` (the ``info.watch-status`` cache), the item's own
    ``watch_spec`` / generations, and the latest revision of the active source
    are everything the render needs. #151 made the *render* local; #142 removed
    the SDK the action buttons still rode, so nothing here reaches Watcher.
    """
    status = await session.get(WatchStatus, item.info_item_id)
    # One pass over the active bindings for both facts (CR round 2, finding 12).
    # Driven FROM the bindings with an outer join to revisions, so an item bound
    # to a source that has never been fetched still reports its announceability
    # — the previous revision-first query could not see a binding at all.
    #
    # `has_active_source` is announceability — `announceable_specs_clause`, the
    # SQL form of the one rule `_collect_full_set` and the announce service
    # apply (archiver#167): an active binding whose source carries non-empty
    # specs. The watch toggle and the cadence editor are both gated on it (CR round
    # 1 finding 3, round 2 finding 9), and since archiver#167 so are their
    # routes: mutating policy on an item that cannot announce *live* used to
    # emit a **tombstone** and burn a generation. (That once read as drift on
    # this panel; since archiver#142 an unannounceable item renders
    # `not_watching`, which carries no drift, so the cost left is wire churn.)
    #
    # Since archiver#142 it also selects the panel's *state*: it is what "watched"
    # now means, the announced set being the whole of the contract with Watcher.
    # It replaced `watcher_item_id`, which announcements never populate — keeping
    # that key would have reported `not_watching` for every item.
    #
    # The clause's `jsonb_typeof` guard (CR round 2, finding 11) is what keeps
    # this *render* path — archiver#151 made it unfailable on purpose — from
    # erroring on a hand-edited non-array row.
    aggregate = (
        await session.execute(
            select(
                func.max(SourceRevision.captured_at).label("last_changed_at"),
                func.coalesce(
                    func.bool_or(announceable_specs_clause()),
                    False,
                ).label("has_active_source"),
            )
            .select_from(InfoItemSource)
            .join(InfoSource, InfoSource.info_source_id == InfoItemSource.info_source_id)
            .outerjoin(
                SourceRevision,
                SourceRevision.info_source_id == InfoItemSource.info_source_id,
            )
            .where(
                InfoItemSource.info_item_id == item.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).one()  # an aggregate with no GROUP BY yields exactly one row, even on empty input
    last_changed_at = aggregate.last_changed_at
    has_active_source = aggregate.has_active_source
    # The announcing source's host, judged by the rules the announcement uses:
    # a suspended host announces the item inactive (archiver#360), and its default
    # cadence is the interval an item without its own inherits (archiver#364).
    host = (
        await session.execute(
            select(Domain)
            .join(InfoSource, InfoSource.domain_name == Domain.name)
            .join(InfoItemSource, InfoItemSource.info_source_id == InfoSource.info_source_id)
            .where(
                InfoItemSource.info_item_id == item.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    # The cadence's top tier (archiver#365): its stored result, never the clock.
    profile = await session.get(TemporalProfile, item.info_item_id, populate_existing=True)
    now = datetime.now(UTC)
    watch = build_watch_context(
        host=host,
        profile=profile,
        is_announceable=has_active_source,
        item=item,
        status=status,
        last_changed_at=last_changed_at,
        now=now,
    )
    return {
        "item_id": str(item.info_item_id),
        "state": watch["state"],
        "watch": watch,
        "has_active_source": has_active_source,
        "toggle_poll_seconds": TOGGLE_POLL_SECONDS,
        # Cadence is Archiver's own policy (archiver#158), gated only on
        # announceability. It renders wherever the panel shows an announced item
        # — ``watching`` and ``no_status`` — because those are the states in
        # which a cadence is a live question; ``not_watching`` has no
        # announceable source by definition, and ``degraded`` shows an error.
        # ``cadence_value`` is the item's *own* interval, "" meaning inherit
        # (archiver#364: the host's default, else Watcher's). Its label is not
        # passed separately: ``watch["own_cadence"]`` is already
        # ``format_interval`` of the same value, and a second formatter here
        # disagreed with it on any interval outside the offered four (CR round 1,
        # finding 1) - `30m` rendered `~30 min` in the panel and `30m` in the row.
        "cadence_options": CADENCE_LABELS,
        "cadence_value": (item.watch_spec or {}).get("interval") or "",
        # The Temporal profile row (archiver#365), on the cadence editor's gate.
        "profile": profile_view(profile),
        # The check-now control (archiver#370, #485), on the same gate plus the F4
        # switch, and the Health cell's pending badge.
        **await _check_context(session, item, now=now, watch=watch),
    }


async def _check_context(
    session: AsyncSession, item: InfoItem, *, now: datetime, watch: WatchPanelContext
) -> dict:
    """``check_enabled``, ``check`` and ``check_blocked``: read only while F4's switch is on.

    Every render site of the section and of the control's poll reads these from
    here: a site without ``check`` would render a control that never polls, and
    one without ``check_blocked`` would re-enable a check the POST can only
    refuse (archiver#603).
    """
    enabled = check_enabled()
    check = None
    if enabled:
        timeout = check_timeout()
        state = await current_state(session, item.info_item_id, now=now, timeout=timeout)
        check = check_view(state, now=now, timeout=timeout)
    return {
        "item_id": str(item.info_item_id),
        "check_enabled": enabled,
        "check": check,
        "check_blocked": watch["check_blocked"],
    }


def _watcher_hx_trigger(flash: tuple[str, str] | None = None) -> str:
    """Build the ``HX-Trigger`` header value for Watcher action endpoints.

    Always fires ``watcherUpdated`` so Section 3 self-refreshes. When ``flash``
    (a ``(level, body)`` pair) is supplied, also fires ``showFlash`` so
    ``flash.js`` surfaces the message to the operator instead of failing silently.
    """
    triggers: dict[str, object] = {"watcherUpdated": {}}
    if flash is not None:
        triggers["showFlash"] = {"level": flash[0], "body": flash[1]}
    return json.dumps(triggers)


def _watcher_response(flash: tuple[str, str] | None = None) -> Response:
    """A Watcher action's answer: an empty 200 and the trigger (archiver#479).

    Every Watcher form posts with ``hx-swap="none"``, so a rendered body was
    built and discarded; ``watcherUpdated`` re-renders the section from committed
    state, and the flash is what the operator reads of a refusal or a failure.
    """
    response = Response(status_code=200)
    response.headers["HX-Trigger"] = _watcher_hx_trigger(flash)
    return response


# ---------------------------------------------------------------------------
# GET /{item_id}/watcher-section  (HTMX partial — Section 3)
# ---------------------------------------------------------------------------


@router.get("/{item_id}/watcher-section", response_class=HTMLResponse)
async def watcher_section(
    item_id: str,
    request: Request,
    pending: str | None = Query(default=None),
    awaiting: str | None = Query(default=None),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """HTMX partial: detailed Watcher panel for Section 3 of the detail page.

    ``pending`` is the toggle poll's (archiver#604): the pending direction the
    page shows. While Watcher still hasn't applied it, and the poll's window is
    open, the answer is a 204 - no swap, nothing re-announced. Anything else
    (applied, the other direction, the window closed) answers the section,
    which carries the poll again only if it should.

    Only this answer toasts the landing, once (docs/HTMX.md: a polled outcome
    toasts from the poll's response alone): the swap replaces the section's
    live region, which a screen reader may not announce. Landed means Watcher's
    applied state is the one the page waited on - a start undone by a second
    stop clears ``pending`` too, and toasts nothing. No ``watcherUpdated``:
    the swap is the refresh.

    ``awaiting=report`` is ``no_status``'s poll for Watcher's first report
    (archiver#613), on the same terms: a 204 while the item is still unreported
    and the window open, else the section - which no longer carries the poll.
    It toasts nothing: a first report is not an outcome the operator asked for.

    ``awaiting=adoption`` is ``watching``'s poll for Watcher adopting a
    re-announcement (archiver#618), on the same terms and toasting nothing: the
    save that announced it already toasted.
    """
    item = await _resolve_item(item_id, session)
    context = await _watch_template_context(session, item)
    watch = context["watch"]
    if pending is not None and pending == watch["pending_toggle"] and watch["toggle_polls"]:
        return Response(status_code=204)
    if awaiting == "report" and watch["report_polls"]:
        return Response(status_code=204)
    if awaiting == "adoption" and watch["adoption_polls"]:
        return Response(status_code=204)
    response = _templates.TemplateResponse(request, "info_items/_watcher_section.html", context)
    landed = _TOGGLE_LANDED.get(pending or "")
    if landed is not None and watch["pending_toggle"] is None:
        applied_active, body = landed
        if watch["applied_active"] is applied_active:
            response.headers["HX-Trigger"] = json.dumps(
                {"showFlash": {"level": "success", "body": body}}
            )
    return response


#: The toggle poll's landing toast, by the direction it waited on (archiver#604):
#: the applied state that means it landed, and what the toast says.
_TOGGLE_LANDED: dict[str, tuple[bool, str]] = {
    "start": (True, "Watcher started watching this item."),
    "stop": (False, "Watcher stopped watching this item."),
}


# ---------------------------------------------------------------------------
# POST /{item_id}/toggle-watch-active  (start / stop watching)
# ---------------------------------------------------------------------------


@router.post("/{item_id}/toggle-watch-active", response_class=HTMLResponse)
async def toggle_watch_active(
    item_id: str,
    active: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Start or stop watching: write ``watch_active`` locally and announce it.

    It moves the schedule only (archiver#714): an unwatched item can still be
    retrieved, and checked.

    ``active`` is the desired target state ("true" → start, anything else →
    stop); the button submits the opposite of the current *applied* state.

    **The control plane is local as of archiver#158.** This was a
    ``patch_watched_item`` over the SDK; it is now an ``UPDATE`` plus an
    announcement in one transaction, and Watcher reconciles it off
    ``info.registry``. The re-render still shows *applied* state (archiver#151),
    so the button reflects the change only once Watcher reports it back on
    ``info.watch-status`` — the lag window is the announcement round-trip and
    stays visible as generation drift rather than becoming invisible.

    **An archived item is not refused** (archiver#361, D3). Archive is
    Archiver's own state now - ``info_items.archived_at``, orthogonal to
    ``watch_active`` - reversing #158, which called it Watcher-local mechanism
    because Archiver then had no notion of it; the design of record (D5) moved
    archive, restore and delete here. A toggle on an archived item stores the
    intent, as ``is_active`` on an archived Domain is stored, and the wire stays
    ``active=false`` until restore. Watcher's 409 is not ported. The panel
    offers Restore instead of the toggle, so only a stale tab or a script
    reaches this with an archived item.
    """
    item = await _resolve_item(item_id, session)

    # The template hides this button on an unannounceable item; the route
    # refuses too, for a stale tab or a script (archiver#167). The re-render
    # shows ``not_watching``, which corrects the stale tab. This read is
    # unlocked and only decides what the operator is told: enforcement is
    # ``announce_policy_change``, which re-checks under the row lock, so a
    # binding change landing between the two cannot announce anything wrong.
    if not await is_announceable(session, item.info_item_id):
        return _watcher_response(("error", _UNANNOUNCEABLE_FLASH))

    try:
        item.watch_active = active == "true"
        await announce_policy_change(session, item.info_item_id)
        await session.commit()
    except Exception:
        # A failed local write is our fault, not an upstream outage — but it
        # flashes rather than 500s (the #151 precedent). Nothing renders, so
        # the rolled-back ``item`` is never read again (MissingGreenlet).
        await session.rollback()
        logger.exception("Local watch_active write failed for InfoItem %s", item_id)
        return _watcher_response(("error", _POLICY_WRITE_FAILED_FLASH))

    return _watcher_response()


# ---------------------------------------------------------------------------
# POST /{item_id}/check-now, GET /{item_id}/watch-check  (archiver#370)
# ---------------------------------------------------------------------------

_CHECK_OPEN_FLASH = "A check is already pending for this item - wait for its answer."
_RETRIEVAL_OPEN_FLASH = "A retrieval is already fetching this item - nothing more was sent."
_CHECK_WRITE_FAILED_FLASH = "Couldn't request the check - nothing was sent."


def _require_check_now() -> None:
    """404 while F4's switch is off (D6): the routes do not exist until then."""
    if not check_enabled():
        raise DashboardNotFound("Not found")


@router.get("/{item_id}/watch-check", response_class=HTMLResponse)
async def watch_check_block(
    item_id: str,
    request: Request,
    command: str | None = Query(default=None),
    shown: str | None = Query(default=None),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """HTMX partial: the check-now control, re-read by its own poll (archiver#485).

    ``command`` and ``shown`` are what the page last rendered. The same rung is a
    204 - no swap, no trigger, the timer runs on. A changed one answers the
    control (inert once terminal, so no second tick sees the old rung) and fires
    ``watcherUpdated``, so Health, Last attempted and Last observed refresh, plus
    the rung's toast when it is this page's own command and a click sent it
    (``poll_answer``).
    """
    _require_check_now()
    item = await _resolve_item(item_id, session)
    context = await _watch_template_context(session, item)
    answer = poll_answer(context["check"], command=command, shown=shown)
    if not answer.changed:
        return Response(status_code=204)
    response = _templates.TemplateResponse(request, "info_items/_watch_check.html", context)
    if command is not None:
        response.headers["HX-Trigger"] = _watcher_hx_trigger(answer.flash)
    return response


@router.post("/{item_id}/check-now", response_class=HTMLResponse)
async def check_now(
    item_id: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Ask Watcher to check the item now: one ``info.watch-check`` command, outboxed.

    The Watcher-POST contract (docs/INFO_ITEM_ACTIONS.md): an empty body,
    ``watcherUpdated`` re-renders the section - Health badged pending, the
    control polling - and "Check requested" or a refusal rides ``showFlash``. A
    click while the item's latest command is pending writes nothing (D4). Not
    gated on announceability: Watcher's pre-flight is the authority on what it
    will run, and its ``check_rejected`` reason is the toast the poll fires.
    An archived item or a suspended host is refused here, with the reason as the
    toast (archiver#714): Watcher can't tell either from an unwatched item, which
    it checks.
    """
    _require_check_now()
    item = await _resolve_item(item_id, session)
    try:
        await request_check(session, item.info_item_id, requested_by=user.id)
        await session.commit()
    except CheckStopped as e:
        await session.rollback()
        reason = check_block_reason(archived=e.archived, suspended_by=e.suspended_by)
        flash = ("warning", reason)
    except CheckAlreadyOpen as e:
        await session.rollback()
        flash = ("warning", _RETRIEVAL_OPEN_FLASH if e.retrieval else _CHECK_OPEN_FLASH)
    except CheckNowDisabled as e:
        # The switch flipped between the gate and the write.
        await session.rollback()
        raise DashboardNotFound("Not found") from e
    except Exception:
        await session.rollback()
        logger.exception("Check-now request failed for InfoItem %s", item_id)
        flash = ("error", _CHECK_WRITE_FAILED_FLASH)
    else:
        flash = REQUESTED_FLASH
    return _watcher_response(flash)


# ---------------------------------------------------------------------------
# POST /{item_id}/archive, /{item_id}/restore  (watch lifecycle, archiver#361)
# ---------------------------------------------------------------------------


@router.post("/{item_id}/archive")
async def archive_info_item(
    item_id: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> RedirectResponse:
    """Archive the item's watch, announcing it inactive; redirect to detail.

    A plain POST and 303, the Domain archive's shape (archiver#360): the
    Overview badge and the panel both change, so the whole page re-renders.
    """
    item = await _resolve_item(item_id, session)
    await info_item_lifecycle.archive_info_item(session, item.info_item_id)
    await session.commit()
    return RedirectResponse(url=f"/dashboard/info-items/{item_id}", status_code=303)


@router.post("/{item_id}/restore")
async def restore_info_item(
    item_id: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> RedirectResponse:
    """Restore the item's watch to its own watch state; redirect to detail."""
    item = await _resolve_item(item_id, session)
    await info_item_lifecycle.restore_info_item(session, item.info_item_id)
    await session.commit()
    return RedirectResponse(url=f"/dashboard/info-items/{item_id}", status_code=303)


# ---------------------------------------------------------------------------
# POST /{item_id}/temporal-profile, /{item_id}/temporal-profile/delete  (archiver#365)
# ---------------------------------------------------------------------------


async def _profile_write_failed(session: AsyncSession, item_id: str) -> Response:
    """The cadence editor's failure path: roll back and flash."""
    await session.rollback()
    logger.exception("Local temporal-profile write failed for InfoItem %s", item_id)
    return _watcher_response(("error", _POLICY_WRITE_FAILED_FLASH))


@router.post("/{item_id}/temporal-profile", response_class=HTMLResponse)
async def save_temporal_profile(
    item_id: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Create or replace the item's temporal profile, through the API's service.

    Answers like the cadence editor: an empty body with ``watcherUpdated``, and a
    refusal - unparseable text, or anything ``ProfileInvalid`` names - as a
    ``showFlash`` with nothing stored. Gated on announceability like the cadence
    editor (archiver#167); the service re-checks under the item lock.
    """
    item = await _resolve_item(item_id, session)
    if not await is_announceable(session, item.info_item_id):
        return _watcher_response(("error", _UNANNOUNCEABLE_FLASH))

    fields, problems = fields_from_form(dict(await request.form()))
    if not problems:
        try:
            await profiles.put_temporal_profile(
                session, item.info_item_id, fields, today=utc_today(datetime.now(UTC))
            )
            await session.commit()
        except profiles.ProfileInvalid as e:
            problems = [f"{path}: {message}" for path, message in e.errors]
        except Exception:
            return await _profile_write_failed(session, item_id)
    if problems:
        # Nothing was written: the service validates before it locks.
        return _watcher_response(("error", "Profile not saved — " + "; ".join(problems)))
    return _watcher_response()


@router.post("/{item_id}/temporal-profile/delete", response_class=HTMLResponse)
async def delete_temporal_profile(
    item_id: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Delete the item's temporal profile; the tier below takes over on the wire.

    Not gated: removing a profile from an item that cannot announce changes
    nothing on the wire, and must still be possible.
    """
    item = await _resolve_item(item_id, session)
    try:
        await profiles.delete_temporal_profile(session, item.info_item_id)
        await session.commit()
    except Exception:
        return await _profile_write_failed(session, item_id)
    return _watcher_response()


# ---------------------------------------------------------------------------
# POST /{item_id}/watch-cadence  (set the announced fetch cadence)
# ---------------------------------------------------------------------------


@router.post("/{item_id}/watch-cadence", response_class=HTMLResponse)
async def set_watch_cadence(
    item_id: str,
    request: Request,
    interval: str = Form(default=""),
    interval_other: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Replace the item's cadence policy and announce it (archiver#158).

    **This affordance did not exist before the cutover.** Cadence was chosen at
    registration and then display-only, because the live value was Watcher's and
    the dashboard had nothing local to edit.

    The empty selection means *inherit* — the document keeps only
    ``schema_version``, and the announcement resolves the host's default
    cadence, else none, so Watcher applies its own (archiver#364). That is why
    this replaces the whole document instead of merging: a merge would make
    "inherit" unreachable once an interval had ever been set, the same
    reasoning the API's whole-document ``PUT /watch-spec`` gives.

    ``interval`` is the select's choice and ``interval_other`` the Other…
    field's (archiver#614), parsed by ``resolve_cadence``: a listed value,
    blank, or a typed interval held to the grammar and a one-minute floor. A
    hand-posted choice outside the list is still refused - Other… is how an
    unlisted interval is asked for.
    """
    item = await _resolve_item(item_id, session)

    # Same server-side refusal as the watch toggle, and likewise advisory: the
    # service re-checks under the row lock (archiver#167).
    if not await is_announceable(session, item.info_item_id):
        return _watcher_response(("error", _UNANNOUNCEABLE_FLASH))

    # The item's *own* stored interval passes back unfloored (CR round 1,
    # finding 2): re-submitting it is a no-op, and refusing it would strand the
    # operator on every item the API configured through the full grammar. It is
    # still held to the grammar, so a hand-edited row holding garbage is refused.
    own_interval = (item.watch_spec or {}).get("interval") or ""
    try:
        interval = resolve_cadence(interval, interval_other, stored=own_interval or None)
    except CadenceRefused as e:
        return _watcher_response(("error", str(e)))

    document: dict[str, object] = {"schema_version": 1}
    if interval:
        document["interval"] = interval

    ok, errors = validate_watch_spec(document)
    if not ok:
        # Belt and braces: resolve_cadence above should make this
        # unreachable. If the two ever disagree, refuse rather than announce a
        # document the consumer will fail to parse.
        logger.error("Dashboard built an invalid watch_spec for InfoItem %s: %s", item_id, errors)
        return _watcher_response(
            ("error", "Couldn't set the cadence — the policy document was rejected.")
        )

    try:
        item.watch_spec = document
        await announce_policy_change(session, item.info_item_id)
        await session.commit()
    except Exception:
        await session.rollback()
        logger.exception("Local watch_spec write failed for InfoItem %s", item_id)
        return _watcher_response(("error", _POLICY_WRITE_FAILED_FLASH))

    return _watcher_response()
