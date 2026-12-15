"""Dashboard — Information Items (list, detail, create, sub-resource mutations)."""

import json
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
from src.core.power_map import PowerMapClient, PowerMapUnavailableError
from src.core.power_map.snapshots import OrgUnnamedError, load_org_values
from src.core.rep_fields_schema.validator import validate_rep_fields
from src.core.replication.providers import UNWRITABLE_PROVIDERS
from src.core.services import info_item_lifecycle, info_item_tags, notification_subscriptions
from src.core.services import temporal_profiles as profiles
from src.core.services.capture import capture_enabled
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
    is_announceable,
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
from src.dashboard.destinations import build_destinations
from src.dashboard.exceptions import DashboardNotFound
from src.dashboard.notification_form import event_labels
from src.dashboard.org_row import ORG_LINK_NOTICES, build_org_row, local_org_options
from src.dashboard.org_row import RECENT_DAYS as ORG_RECENT_DAYS
from src.dashboard.pagination import Pagination, pagination
from src.dashboard.persist_view import persist_view, replicate_read_warning
from src.dashboard.rep_fields_block import (
    FieldRow,
    FieldsFormError,
    build_fields,
    parse_fields_form,
    raw_keys,
)
from src.dashboard.rep_spec_picker import build_picker, first_document_error
from src.dashboard.replication_actions import (
    POLL_INTERVAL_SECONDS,
    live_poll,
    outcome_flash_header,
)
from src.dashboard.routes.info_sources import capture_read_context
from src.dashboard.stored_documents import finding_views
from src.dashboard.templating import dashboard_templates
from src.dashboard.temporal_profile_form import fields_from_form, profile_view
from src.dashboard.watch_check_view import REQUESTED_FLASH, check_view, poll_answer
from src.dashboard.watch_panel import (
    TOGGLE_POLL_SECONDS,
    WatchPanelContext,
    build_watch_context,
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
        where.append(item_list.status_expr() == filters["status"])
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
            "statuses": [(k, item_list.STATUS_LABELS[k]) for k in item_list.STATUS_KEYS],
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

    source_specs_list: list | None = None
    if initial_source_specs and initial_source_specs.strip():
        try:
            source_specs_list = json.loads(initial_source_specs)
            if not isinstance(source_specs_list, list):
                errors["initial_source_specs"] = "Must be a JSON array."
        except json.JSONDecodeError:
            errors["initial_source_specs"] = "Invalid JSON."

    if errors:
        return _templates.TemplateResponse(
            request,
            "info_items/new.html",
            {"user": user, "errors": errors},
            status_code=422,
        )

    info_source = None
    url_val = initial_url.strip() if initial_url else None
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
    capture_ctx = await _item_capture_context(
        sources_by_id.get(iis_rows[0].info_source_id) if iis_rows else None, session
    )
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
            **capture_ctx,
            **assignments_ctx,
            **fields_ctx,
            **picker_ctx,
            "revisions": revisions,
            "rev_sources_by_id": rev_sources_by_id,
            **rev_persist_ctx,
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
# The Replication section's Fields block  (archiver#307)
# ---------------------------------------------------------------------------
#
# Its own swap target, `#ii-rep-fields`, beside the assignments table rather
# than inside it: the table polls every two seconds while a command is open,
# and a poll must never clobber a half-edited form. It re-fetches itself on a
# sibling's `replicationChanged` instead (docs/HTMX.md § Blocks that share a
# section).

_FIELDS_SOURCE = "fields"


async def _active_specs(item_id: ULID, session: AsyncSession) -> list[tuple[str, dict]]:
    """``(name, document)`` for each active assignment's RepSpec, oldest assignment first."""
    rows = await session.execute(
        select(RepSpec.name, RepSpec.document)
        .join(InfoItemRepSpec, InfoItemRepSpec.rep_spec_id == RepSpec.rep_spec_id)
        .where(
            InfoItemRepSpec.info_item_id == item_id,
            InfoItemRepSpec.deactivated_at.is_(None),
        )
        .order_by(InfoItemRepSpec.id)
    )
    return [(name, document or {}) for name, document in rows]


async def _selectable_spec(
    item_id: ULID, selected_spec: str | None, session: AsyncSession
) -> RepSpec | None:
    """The spec the picker selected (archiver#308), if it names one not actively assigned.

    Anything else - blank, not a ULID, gone, or assigned since - is no
    selection: an assigned spec's keys are already rows.
    """
    if not selected_spec or not selected_spec.strip():
        return None
    try:
        rep_spec_id = ULID.from_str(selected_spec.strip())
    except ValueError:
        return None
    spec = await session.get(RepSpec, rep_spec_id)
    if spec is None:
        return None
    assigned = await session.scalar(
        select(InfoItemRepSpec.id).where(
            InfoItemRepSpec.info_item_id == item_id,
            InfoItemRepSpec.rep_spec_id == rep_spec_id,
            InfoItemRepSpec.deactivated_at.is_(None),
        )
    )
    return None if assigned is not None else spec


async def _fields_specs(
    item_id: ULID, selected_spec: str | None, session: AsyncSession
) -> tuple[list[tuple[str, dict]], RepSpec | None]:
    """The specs the block's rows span: assigned specs ∪ the picker's selection."""
    specs = await _active_specs(item_id, session)
    selected = await _selectable_spec(item_id, selected_spec, session)
    if selected is not None:
        specs.append((selected.name, selected.document or {}))
    return specs, selected


def _first_needed(rows: tuple[FieldRow, ...], document: dict) -> str | None:
    """The input focus moves to on selecting a spec: its first key still to fix.

    A missing or empty-slug key first; else the spec's first editable row,
    since a spec that cannot render on a stored value is fixed there too.
    Matched by the spec's own raw keys, not its name: names are not unique (CR 4).
    """
    keys: set[str] = set()
    for required in document.get("required_fields") or []:
        ns, _, key = str(required).partition(".")
        if ns and key:
            keys.update(f"{ns}.{raw}" for raw in raw_keys(key))
    editable = [r for r in rows if r.key in keys and r.badge != "from_power_map"]
    needed = [r for r in editable if r.badge in ("missing", "slugs_to_nothing")]
    first = (needed or editable or [None])[0]
    return f"rf-input-{first.dom_id}" if first is not None else None


async def _rep_fields_context(
    item: InfoItem,
    session: AsyncSession,
    *,
    selected_spec: str | None = None,
    focus: bool = False,
) -> dict:
    """The Fields block's context: one builder for the page, the re-fetch and the save.

    Rows come from the active assignments' ``required_fields`` and the spec
    selected in the picker (archiver#308), which the block then carries in its
    re-fetch URL and both forms so a save or a sibling's re-fetch keeps it.
    ``focus`` (the picker's Select) names the input to focus. Values read
    through ``effective_rep_fields`` over the item's linked Power Map org
    (archiver#304), so its ``org.*`` keys show as *from Power Map*.
    """
    bag = dict(item.rep_fields or {})
    specs, selected = await _fields_specs(item.info_item_id, selected_spec, session)
    view = build_fields(bag, specs, org=await load_org_values(session, item), item_name=item.name)
    return {
        "item_id": item.info_item_id,
        "rows": view.rows,
        "other_fields": view.other_fields,
        "bag_json": json.dumps(bag, indent=2),
        "selected": selected,
        "focus_input": (
            _first_needed(view.rows, selected.document or {}) if focus and selected else None
        ),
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
    selected_spec: str = Query(default=""),
    focus: str = Query(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX partial: the Fields block, re-read on a sibling's ``replicationChanged``.

    Also the picker's Select (archiver#308): ``selected_spec`` adds that spec's
    keys, and ``focus`` moves focus to the first one it still needs.
    ``swapped=False``: a re-fetch leaves focus where the operator acted.
    """
    item = await _resolve_item(item_id, session)
    # A str parsed by hand: FastAPI's bool coercion fails as JSON (#86).
    context = await _rep_fields_context(
        item, session, selected_spec=selected_spec, focus=focus.strip().lower() == "true"
    )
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
    field_key: list[str] = Query(default=[]),
    field_value: list[str] = Query(default=[]),
    field_type: list[str] = Query(default=[]),
    selected_spec: str = Query(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: each row's derived slug and source for the *unsaved* input, out of band.

    The live readout. Rendered here rather than in the browser so the slug is
    the one render will produce (co-core's slugger, through
    ``effective_rep_fields``). Writes nothing and fires nothing; the input is
    read leniently, because half-typed is its normal state.
    """
    item = await _resolve_item(item_id, session)
    bag = parse_fields_form(field_key, field_value, field_type, strict=False)
    specs, _selected = await _fields_specs(item.info_item_id, selected_spec, session)
    view = build_fields(bag, specs, org=await load_org_values(session, item), item_name=item.name)
    response = _templates.TemplateResponse(
        request, "info_items/_rep_fields_readout.html", {"user": user, "rows": view.rows}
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
    allow_destination_change: str = Form(default=""),
    selected_spec: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: save the rep_fields bag through ``set_rep_fields``.

    Two bodies, one gate: the Fields form's rows (``field_key``/``field_value``/
    ``field_type``) or "Edit as JSON"'s ``rep_fields`` string, which is also
    what the 409's **Save and move** re-sends. The same gate as ``PUT
    /info-items/{id}/rep-fields`` (archiver#302): a bag off the v1 shape, or
    one that would break an active assignment, is a 422 naming the RepSpec and
    key; one that moves an assignment's destination is a 409 asking the
    operator to confirm. Both land in ``#rep-fields-flash`` and leave the
    operator's input on screen.

    Success re-renders the whole block from the stored bag (``HX-Retarget``:
    the form targets the flash) and fires ``replicationChanged``.
    """
    item = await _resolve_item(item_id, session)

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
            parsed = parse_fields_form(field_key, field_value, field_type)
        except FieldsFormError as exc:
            return flash(422, message=f"Not saved: {exc}")

    try:
        await set_rep_fields(
            session,
            info_item_id=item.info_item_id,
            rep_fields=parsed,
            # A str parsed by hand: FastAPI's bool coercion fails as JSON (#86).
            allow_destination_change=allow_destination_change.strip().lower() == "true",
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
                "verb": "patch",
                "url": f"/dashboard/info-items/{item.info_item_id}/rep-fields",
                "vals": {
                    "rep_fields": json.dumps(parsed),
                    "allow_destination_change": "true",
                    "selected_spec": selected_spec.strip(),
                },
                "target": "#rep-fields-flash",
                "label": "Save and move",
            },
        )

    await session.commit()
    response = _templates.TemplateResponse(
        request,
        "info_items/_rep_fields.html",
        {
            "user": user,
            **await _rep_fields_context(item, session, selected_spec=selected_spec),
            "swapped": True,
        },
    )
    response.headers["HX-Retarget"] = "#ii-rep-fields"
    response.headers["HX-Reswap"] = "outerHTML"
    response.headers["HX-Trigger"] = _replication_changed(
        _FIELDS_SOURCE, ("success", "Rep Fields saved.")
    )
    return response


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
# The Replication section's Add-a-spec picker  (archiver#308)
# ---------------------------------------------------------------------------
#
# Replaced the `<details>` ULID form and its full-page `POST …/assign-rep-spec`.
# Its own swap target, `#ii-rep-spec-picker`: Assign answers with the picker and
# fires `replicationChanged`, so the table gains the row and Fields re-reads
# its rows; the picker re-fetches itself on its siblings' changes (a Fields save
# changes readiness, a deactivate frees a spec).

_PICKER_SOURCE = "picker"
_GONE_SPEC = "That Replication Spec no longer exists. Reload to see the current list."


class _Assigned(NamedTuple):
    """What the success prompt names: the new assignment, and its spec."""

    assignment_id: ULID
    name: str


async def _rep_spec_picker_context(
    item: InfoItem,
    session: AsyncSession,
    *,
    assigned: _Assigned | None = None,
    refusal: str | None = None,
) -> dict:
    """The picker's context: one builder for the page, the re-fetch and Assign.

    Every spec not actively assigned, by name, each judged by the gate
    ``assign_rep_spec`` refuses on and previewed against the revision
    ``issue_for_assignment`` would replicate - or a labelled example occasion
    when there is none. ``assigned`` (a success) and ``refusal`` are Assign's.
    """
    active = select(InfoItemRepSpec.rep_spec_id).where(
        InfoItemRepSpec.info_item_id == item.info_item_id,
        InfoItemRepSpec.deactivated_at.is_(None),
    )
    specs = list(
        (
            await session.execute(
                select(RepSpec)
                .where(RepSpec.rep_spec_id.not_in(active))
                .order_by(RepSpec.name, RepSpec.rep_spec_id)
            )
        ).scalars()
    )
    occasion = await preview_occasion(session, item.info_item_id)
    entries = build_picker(
        dict(item.rep_fields or {}),
        specs,
        occasion=occasion,
        org=await load_org_values(session, item),
    )
    has_specs = bool(entries) or bool(await session.scalar(select(func.count(RepSpec.rep_spec_id))))
    return {
        "item_id": item.info_item_id,
        "entries": entries,
        "has_specs": has_specs,
        "preview_occasion": occasion,
        "assigned": assigned,
        "refusal": refusal,
    }


async def _render_picker(
    request: Request,
    *,
    user,
    item: InfoItem,
    session: AsyncSession,
    swapped: bool,
    assigned: _Assigned | None = None,
    refusal: str | None = None,
) -> HTMLResponse:
    """The picker from the rows as they stand; ``swapped`` runs the focus script."""
    context = await _rep_spec_picker_context(item, session, assigned=assigned, refusal=refusal)
    return _templates.TemplateResponse(
        request, "info_items/_rep_spec_picker.html", {"user": user, **context, "swapped": swapped}
    )


@router.get("/{item_id}/rep-spec-picker", response_class=HTMLResponse)
async def rep_spec_picker(
    item_id: str,
    request: Request,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX partial: the picker, re-read on a sibling's ``replicationChanged``.

    ``swapped=False``: a re-fetch leaves focus where the operator acted.
    """
    item = await _resolve_item(item_id, session)
    response = await _render_picker(request, user=user, item=item, session=session, swapped=False)
    response.headers["Cache-Control"] = "no-store"
    return response


@router.post("/{item_id}/rep-spec-picker/assign", response_class=HTMLResponse)
async def assign_from_picker(
    item_id: str,
    request: Request,
    rep_spec_id: str = Form(...),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX: assign one spec through ``assign_rep_spec``; answers with the picker.

    **Success** re-renders the picker with an inline "Replicate latest revision
    now?" prompt, and fires ``replicationChanged`` (``{"source": "picker"}``)
    plus a toast. **A refusal is a 200** with the reason inside the picker, in
    #301's words: htmx discards a 4xx body (docs/STYLE.md). The button is
    disabled for a spec that is not ready, but the server re-checks: the gate
    is ``assign_rep_spec``'s, and an unwritable provider is refused here, since
    a disabled button is only a template gate (#167).
    """
    item = await _resolve_item(item_id, session)

    async def refused(message: str) -> HTMLResponse:
        # No rollback: assign_rep_spec raises before writing, and a rollback
        # would only risk the caller's own work (as Replicate now, #171).
        return await _render_picker(
            request, user=user, item=item, session=session, swapped=True, refusal=message
        )

    try:
        rs_ulid = ULID.from_str(rep_spec_id.strip())
    except ValueError:
        return await refused(_GONE_SPEC)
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
        return await refused(_GONE_SPEC)
    name, provider = row
    label = f"RepSpec '{name}'"
    if provider in UNWRITABLE_PROVIDERS:
        return await refused(f"{label} cannot be assigned: {UNWRITABLE_PROVIDERS[provider]}.")

    try:
        assignment = await assign_rep_spec(
            session, info_item_id=item.info_item_id, rep_spec_id=rs_ulid
        )
    except AssignItemNotFoundError as e:
        raise DashboardNotFound("Information Item not found") from e
    except RepSpecNotFoundError:
        return await refused(_GONE_SPEC)
    except RepSpecInvalidError as e:
        return await refused(
            f"{label} cannot be assigned: its document fails validation: "
            f"{first_document_error(e.errors)}. "
            "Edit it if it has never been assigned; otherwise create a corrected spec."
        )
    except RepFieldsIncompleteError as e:
        missing = ", ".join(m.get("path", "").strip("/").replace("/", ".") for m in e.missing)
        return await refused(
            f"This item's Rep Fields lack what {label} requires: {missing}. "
            "Add them under Fields, save, and assign again."
        )
    except RepFieldsUnrenderableError as e:
        return await refused(
            f"This item's Rep Fields cannot render the path of {label}: {e.reason}"
        )
    except DuplicateAssignmentError:
        return await refused(
            f"{label} is already assigned to this item. "
            "Deactivate that assignment first to replace it."
        )

    await session.commit()
    response = await _render_picker(
        request,
        user=user,
        item=item,
        session=session,
        swapped=True,
        assigned=_Assigned(assignment.id, name),
    )
    response.headers["HX-Trigger"] = _replication_changed(
        _PICKER_SOURCE, ("success", f"Assigned {label}.")
    )
    return response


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
    changes nothing a sibling block renders, and the Fields block's re-fetch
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
        issued = await issue_for_assignment(session, assignment, requested_by=user.id)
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
    """Return a brief spec summary: '<algorithm> · N spec(s)' or '' when empty.

    The ``to_dict()`` arm dates from when this also rendered SDK models; it is
    kept because the summary is defensive by design and a stored spec is not
    guaranteed to be a plain dict.
    """
    if not source_specs:
        return ""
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
# closes the gap, as the not-watching panel does.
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
    # specs. Pause/resume and the cadence editor are both gated on it (CR round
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
    # a suspended host announces the item paused (archiver#360), and its default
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
        # switch, and the Health cell's pending badge; blocked while paused (#603).
        **await _check_context(session, item, now=now, watch=watch),
    }


async def _check_context(
    session: AsyncSession, item: InfoItem, *, now: datetime, watch: WatchPanelContext
) -> dict:
    """``check_enabled``, ``check`` and ``check_blocked``: read only while F4's switch is on.

    Every render site of the section and of the control's poll reads these from
    here: a site without ``check`` would render a control that never polls, and
    one without ``check_blocked`` would re-enable a check Watcher can only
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
    applied state is the one the page waited on - a resume undone by a second
    pause clears ``pending`` too, and toasts nothing. No ``watcherUpdated``:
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
    "resume": (True, "Watcher resumed this item."),
    "pause": (False, "Watcher paused this item."),
}


# ---------------------------------------------------------------------------
# POST /{item_id}/toggle-watch-active  (pause / resume)
# ---------------------------------------------------------------------------


@router.post("/{item_id}/toggle-watch-active", response_class=HTMLResponse)
async def toggle_watch_active(
    item_id: str,
    active: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Pause or resume by writing ``watch_active`` locally and announcing it.

    ``active`` is the desired target state ("true" → resume, anything else →
    pause); the button submits the opposite of the current *applied* state.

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
    the rung's toast when it is this page's own command (``poll_answer``).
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
    The one exception is a pause (archiver#603), a refusal known before asking:
    ``check_blocked`` writes nothing and toasts its reason.
    """
    _require_check_now()
    item = await _resolve_item(item_id, session)
    # archiver#603: the control is disabled where Watcher can only refuse; a
    # stale tab or a script gets the same reason, and no command is written.
    blocked = (await _watch_template_context(session, item))["check_blocked"]
    if blocked is not None:
        return _watcher_response(("warning", blocked))
    try:
        await request_check(session, item.info_item_id, requested_by=user.id)
        await session.commit()
    except CheckAlreadyOpen:
        await session.rollback()
        flash = ("warning", _CHECK_OPEN_FLASH)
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
    """Restore the item's watch to its own pause state; redirect to detail."""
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

    # Same server-side refusal as pause/resume, and likewise advisory: the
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
