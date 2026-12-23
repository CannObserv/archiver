"""Dashboard — Domain pages (list, detail, pause/resume, archive/restore, notes and
fetch-policy edit)."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_db_session
from src.core.models import InfoItem, InfoItemSource, InfoSource, NotificationSubscription
from src.core.models.domain import Domain
from src.core.services.domain_policy import count_items_following_host, update_domain
from src.core.services.fetch_policy import producer_enabled
from src.core.services.registry_announcement import domain_suspended
from src.core.url_canonicalization import source_hostname
from src.core.watch_spec_schema.validator import validate_domain_watch_spec
from src.dashboard.cadence import CADENCE_LABELS, CadenceRefused, resolve_cadence
from src.dashboard.deps import get_dashboard_user
from src.dashboard.exceptions import DashboardNotFound
from src.dashboard.pagination import Pagination, clamp_pagination, pagination
from src.dashboard.templating import dashboard_templates
from src.dashboard.text_filter import free_text
from src.dashboard.watch_panel import format_interval

router = APIRouter(prefix="/dashboard/domains")

_templates = dashboard_templates()

_ITEM_LIMIT_DESCRIPTION = (
    "Rows per page for the Information Items table. Clamped, not rejected — see "
    "src/dashboard/pagination.py."
)
_ITEM_OFFSET_DESCRIPTION = (
    "Row offset for the Information Items table. Clamped, not rejected — see "
    "src/dashboard/pagination.py."
)


async def item_pagination(
    item_limit: str | None = Query(default=None, description=_ITEM_LIMIT_DESCRIPTION),
    item_offset: str | None = Query(default=None, description=_ITEM_OFFSET_DESCRIPTION),
) -> Pagination:
    """Second, independent page window for the detail screen's Items table.

    Domain detail renders two paginated tables. Sharing one ``limit``/``offset``
    pair would make paging either table silently reposition the other, so Items
    gets its own params and Sources keeps the bare ones. Same clamp-don't-reject
    contract as ``pagination`` — see ``src/dashboard/pagination.py`` for why
    these arrive as ``str``.
    """
    return clamp_pagination(item_limit, item_offset)


async def _get_domain_or_404(name: str, session: AsyncSession) -> Domain:
    result = await session.execute(select(Domain).where(Domain.name == name))
    domain = result.scalar_one_or_none()
    if domain is None:
        raise DashboardNotFound(f"Domain {name!r} not found")
    return domain


# ---------------------------------------------------------------------------
# GET /dashboard/domains/
# ---------------------------------------------------------------------------


#: Status filter values, matching the list's badge (archived, then paused,
#: then active): a value lists exactly the rows that wear its badge (#645).
#: "paused" is ``is_active = false``, the Pause/Resume control's word (#647).
_STATUS_WHERE = {
    "active": (Domain.is_active.is_(True), Domain.archived_at.is_(None)),
    "paused": (Domain.is_active.is_(False), Domain.archived_at.is_(None)),
    "archived": (Domain.archived_at.is_not(None),),
}
#: The pre-#645 ``is_active=`` links, read on the badge's meaning.
_LEGACY_IS_ACTIVE = {"true": "active", "false": "paused"}
#: The pre-#647 status value, before the badge said "paused".
_LEGACY_STATUS = {"inactive": "paused"}
#: Sortable columns; one today. The query ends in ``Domain.id`` whatever the
#: column: the #149 guard can't read a column from a variable, and the next,
#: non-unique column needs the tie-break anyway.
_SORT_COLUMNS = {"name": Domain.name}
_DEFAULT_SORT = ("name", "asc")


def _domain_search(q: str | None) -> str | None:
    """The text ``q`` matches names on: stripped; a URL reduced to its host.

    ``source_hostname`` raises on a malformed URL and answers ``None`` on a
    host-less one; either way the raw text stands, and simply matches nothing.
    ``free_text`` drops a NUL first.
    """
    text = free_text(q) or ""
    if "://" in text:
        try:
            return source_hostname(text) or text
        except ValueError:
            return text
    return text or None


def _domain_status(status: str | None, is_active: str | None) -> str | None:
    """A known ``status`` or its legacy name, else the ``is_active`` alias, else no filter."""
    status = _LEGACY_STATUS.get(status or "", status)
    if status in _STATUS_WHERE:
        return status
    return _LEGACY_IS_ACTIVE.get(is_active or "")


def _domain_sort(sort: str | None, direction: str | None) -> tuple[str, str]:
    """Known values only: the dashboard ignores, never 422s (docs/SCREENS.md)."""
    return (
        sort if sort in _SORT_COLUMNS else _DEFAULT_SORT[0],
        direction if direction in ("asc", "desc") else _DEFAULT_SORT[1],
    )


def _sort_params(sort_key: str, direction: str) -> dict[str, str]:
    """The sort as URL params: none for the default, so a default URL stays bare."""
    return {} if (sort_key, direction) == _DEFAULT_SORT else {"sort": sort_key, "dir": direction}


async def _counts_by_domain(
    session: AsyncSession, names: list[str]
) -> tuple[dict[str, int], dict[str, int]]:
    """Sources and Items per domain for one page, one grouped query each.

    Items counts what the detail page's **Information Items (n)** heading
    counts: items with an active binding to a source on the domain, archived
    ones included. ``uq_info_item_sources_active`` holds an item to one active
    binding today; DISTINCT keeps it counting once through two sources on the
    domain should that relax, as the detail page's semi-join does.
    """
    if not names:
        return {}, {}
    sources = (
        await session.execute(
            select(InfoSource.domain_name, func.count())
            .where(InfoSource.domain_name.in_(names))
            .group_by(InfoSource.domain_name)
        )
    ).all()
    items = (
        await session.execute(
            select(InfoSource.domain_name, func.count(InfoItemSource.info_item_id.distinct()))
            .join(InfoItemSource, InfoItemSource.info_source_id == InfoSource.info_source_id)
            .where(InfoSource.domain_name.in_(names), InfoItemSource.deactivated_at.is_(None))
            .group_by(InfoSource.domain_name)
        )
    ).all()
    return dict(sources), dict(items)


@router.get("/", response_class=HTMLResponse)
async def list_domains(
    request: Request,
    q: str | None = None,
    status: str | None = None,
    is_active: str | None = None,
    sort: str | None = None,
    direction: str | None = Query(default=None, alias="dir"),
    page: Pagination = Depends(pagination),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Domains, filtered live by name or pasted URL (``q``) and ``status``, sorted by name.

    ``is_active=true|false`` is the pre-#645 filter, still honoured as
    ``status=active|inactive`` when ``status`` is absent.
    """
    filters = {"q": _domain_search(q), "status": _domain_status(status, is_active)}
    filters = {k: v for k, v in filters.items() if v}
    sort_key, direction = _domain_sort(sort, direction)

    where = list(_STATUS_WHERE.get(filters.get("status"), ()))
    if "q" in filters:
        where.append(Domain.name.icontains(filters["q"], autoescape=True))
    column = _SORT_COLUMNS[sort_key]
    rows = list(
        (
            await session.execute(
                select(Domain)
                .where(*where)
                .order_by(column.desc() if direction == "desc" else column.asc(), Domain.id)
                .offset(page.offset)
                .limit(page.limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > page.limit
    rows = rows[: page.limit]
    total = await session.scalar(select(func.count()).select_from(Domain).where(*where))
    source_counts, item_counts = await _counts_by_domain(session, [d.name for d in rows])

    sort_params = _sort_params(sort_key, direction)
    flipped = _sort_params(sort_key, "asc" if direction == "desc" else "desc")
    return _templates.TemplateResponse(
        request,
        "domains/list.html",
        {
            "user": user,
            "domains": rows,
            "total": total,
            "source_counts": source_counts,
            "item_counts": item_counts,
            "has_more": has_more,
            "limit": page.limit,
            "offset": page.offset,
            "filters": filters,
            "search": (q or "").strip(),
            "sort_params": sort_params,
            "descending": direction == "desc",
            "query": urlencode({**filters, **sort_params}),
            "sort_query": urlencode(sort_params),
            "flip_query": urlencode({**filters, **flipped}),
        },
    )


# ---------------------------------------------------------------------------
# GET /dashboard/domains/{name}
# ---------------------------------------------------------------------------


@router.get("/{name}", response_class=HTMLResponse)
async def detail_domain(
    name: str,
    request: Request,
    page: Pagination = Depends(pagination),
    item_page: Pagination = Depends(item_pagination),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """Domain detail: notes, status, linked InfoItems and InfoSources."""
    domain = await _get_domain_or_404(name, session)

    # Exact total for the section heading — the table is paginated, so a template
    # `|length` would report only the current page (#82).
    source_total = (
        await session.execute(
            select(func.count()).select_from(InfoSource).where(InfoSource.domain_name == name)
        )
    ).scalar_one()

    # `has_more` deliberately does NOT derive from source_total. The limit+1 probe
    # is self-consistent by construction — one statement, one snapshot — so the
    # Next link always matches the rows actually rendered. Deriving it from the
    # COUNT would compare across two statements (two READ COMMITTED snapshots),
    # letting a concurrent delete produce a Next link into an empty page. The two
    # values answer different questions; the redundancy is intentional (CR round 8).
    src_rows = list(
        (
            await session.execute(
                select(InfoSource)
                .where(InfoSource.domain_name == name)
                .order_by(InfoSource.created_at.desc(), InfoSource.info_source_id.desc())
                .offset(page.offset)
                .limit(page.limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(src_rows) > page.limit
    src_rows = src_rows[: page.limit]

    # Items reachable from this domain: InfoItem → active InfoItemSource →
    # InfoSource.domain_name. `deactivated_at IS NULL` keeps a superseded primary
    # out — that binding is succession history, not a current dependency on this
    # domain (see src/core/models/info_item_source.py).
    #
    # A semi-join (IN over the binding table), not a join onto InfoItem. Joining
    # would multiply an item by its matching bindings and need DISTINCT to put it
    # back — and DISTINCT here means deduplicating whole InfoItem rows, `rep_fields`
    # and `watch_spec` JSONB payloads included, on every render. The semi-join
    # cannot produce a duplicate in the first place, so it stays correct if the
    # one-active-binding-per-item invariant is ever relaxed, without paying for the
    # dedup while it holds.
    items_on_domain = (
        select(InfoItemSource.info_item_id)
        .join(InfoSource, InfoSource.info_source_id == InfoItemSource.info_source_id)
        .where(
            InfoSource.domain_name == name,
            InfoItemSource.deactivated_at.is_(None),
        )
    )
    # Bound once: the count and the page must ask the same question, and nothing
    # else enforces that they do.
    on_domain = InfoItem.info_item_id.in_(items_on_domain)
    item_query = select(InfoItem).where(on_domain)

    item_total = (
        await session.execute(select(func.count()).select_from(InfoItem).where(on_domain))
    ).scalar_one()

    # Own limit+1 probe rather than a comparison against item_total, for the same
    # cross-snapshot reason spelled out above the sources probe.
    item_rows = list(
        (
            await session.execute(
                item_query.order_by(InfoItem.created_at.desc(), InfoItem.info_item_id.desc())
                .offset(item_page.offset)
                .limit(item_page.limit + 1)
            )
        )
        .scalars()
        .all()
    )
    item_has_more = len(item_rows) > item_page.limit
    item_rows = item_rows[: item_page.limit]

    return _templates.TemplateResponse(
        request,
        "domains/detail.html",
        {
            "user": user,
            "domain": domain,
            "sources": src_rows,
            "source_total": source_total,
            "has_more": has_more,
            "limit": page.limit,
            "offset": page.offset,
            "cadence_labels": CADENCE_LABELS,
            "stored_interval": _stored_interval(domain),
            "min_interval_text": _seconds_text(domain.min_interval_seconds),
            "cadence_text": _cadence_text(_stored_interval(domain)),
            "fetch_policy_live": producer_enabled(),
            **await _status_context(session, domain),
            "items": item_rows,
            "item_total": item_total,
            "item_has_more": item_has_more,
            "item_limit": item_page.limit,
            "item_offset": item_page.offset,
            "subscriptions": list(
                (
                    await session.execute(
                        select(NotificationSubscription)
                        .where(NotificationSubscription.domain_id == domain.id)
                        .order_by(NotificationSubscription.created_at, NotificationSubscription.id)
                    )
                ).scalars()
            ),
        },
    )


async def _status_context(session: AsyncSession, domain: Domain) -> dict[str, object]:
    """What ``domains/_status_partial.html`` reads beyond the domain (archiver#647).

    ``follow_count`` - the watched items a pause would stop - is read only
    while Pause is offered: an active, unarchived host.
    """
    offers_pause = domain.is_active and domain.archived_at is None
    return {
        "suspended": domain_suspended(domain),
        "follow_count": (
            await count_items_following_host(session, domain.name) if offers_pause else 0
        ),
    }


# ---------------------------------------------------------------------------
# POST /dashboard/domains/{name}/active  (HTMX pause/resume, archiver#647)
# ---------------------------------------------------------------------------

_ACTIVE_VALUES = {"true": True, "false": False}


@router.post("/{name}/active")
async def set_domain_active(
    name: str,
    request: Request,
    active: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Pause (``active=false``) or resume (``active=true``) the host.

    Writes ``is_active`` through ``update_domain``, which announces on
    ``info.registry`` the host's items whose resolved ``active`` moves
    (archiver#360). Refused, writing nothing, on an archived host - the archive
    suspends it either way, so Restore comes first - or an unknown direction.

    HTMX requests get ``_status_partial.html`` (badge, control, suspended line)
    and a toast, success or refusal, with focus moved to ``#domain-heading``.
    Non-HTMX requests get POST→303 back to detail; a refusal is then silent.
    """
    domain = await _get_domain_or_404(name, session)
    if domain.archived_at is not None:
        refusal = "This host is archived: restore it first."
    elif active not in _ACTIVE_VALUES:
        refusal = "Choose pause or resume."
    else:
        refusal = None
        domain = await update_domain(
            session, name, {"is_active": _ACTIVE_VALUES[active]}, create=False
        )
        if domain is None:  # deleted since the read above
            raise DashboardNotFound(f"Domain {name!r} not found")
        await session.commit()
        await session.refresh(domain)

    if not request.headers.get("HX-Request"):
        return RedirectResponse(url=f"/dashboard/domains/{name}", status_code=303)

    response = _templates.TemplateResponse(
        request,
        "domains/_status_partial.html",
        {
            "user": user,
            "domain": domain,
            **await _status_context(session, domain),
            "swapped": True,
        },
    )
    if refusal is not None:
        flash = {"level": "error", "body": refusal}
    elif domain.is_active:
        flash = {"level": "success", "body": f"Resumed {name}: its items are watched as before."}
    else:
        flash = {
            "level": "success",
            "body": f"Paused {name}: no item on it is checked or retrieved until it resumes.",
        }
    response.headers["HX-Trigger"] = json.dumps({"showFlash": flash})
    return response


# ---------------------------------------------------------------------------
# POST /dashboard/domains/{name}/notes  (HTMX inline edit)
# ---------------------------------------------------------------------------


@router.post("/{name}/notes")
async def update_notes(
    name: str,
    request: Request,
    notes: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Update domain notes.

    HTMX requests get the re-rendered ``_notes_partial.html`` swapped in place,
    in read-only mode, with an ``HX-Trigger: showFlash`` toast and focus moved to
    the heading. Non-HTMX requests — the operator submitting the same form with
    JS off — get the plain POST→303 back to detail, so the fallback the form
    declares actually lands somewhere rather than rendering a bare fragment as a
    whole page. Branching on the header, not the target, per
    docs/SCREENS.md.

    Notes have no validation-error path: any string is a legal note, and an
    empty one clears the field.
    """
    domain = await _get_domain_or_404(name, session)
    domain.notes = notes.strip() or None
    await session.commit()
    await session.refresh(domain)

    if not request.headers.get("HX-Request"):
        return RedirectResponse(url=f"/dashboard/domains/{name}", status_code=303)

    response = _templates.TemplateResponse(
        request,
        "domains/_notes_partial.html",
        # `swapped` gates the focus-move script — emitted only for the swap.
        {"user": user, "domain": domain, "swapped": True},
    )
    response.headers["HX-Trigger"] = json.dumps(
        {"showFlash": {"level": "success", "body": "Notes updated."}}
    )
    return response


# ---------------------------------------------------------------------------
# POST /dashboard/domains/{name}/fetch-policy  (HTMX inline save, archiver#360)
# ---------------------------------------------------------------------------


def _seconds_text(seconds: float) -> str:
    """``min_interval_seconds`` for the readout and the input, exactly (CR 1).

    The shortest text that reads back as the same float, ``.0`` dropped. Not
    ``%g``: its six significant digits put a rounded value in the input, and
    Save wrote it back.
    """
    text = repr(float(seconds))
    return text.removesuffix(".0")


def _cadence_text(interval: str | None) -> str:
    """The Default cadence readout (CR 5): labelled as the InfoItem page labels it.

    A listed value reads as its label, an off-list one through
    ``format_interval`` (``~13 hr``), one it cannot parse as stored.
    """
    if not interval:
        return "None (no domain default)"
    return format_interval(interval) or interval


def _stored_interval(domain: Domain) -> str | None:
    """The stored cadence's ``interval``, or ``None``.

    Tolerates a hand-edited non-object ``default_watch_spec`` (CR 18): the
    stored-document sweep flags it, and this page is where it gets fixed, so it
    must not 500 here.
    """
    spec = domain.default_watch_spec
    interval = spec.get("interval") if isinstance(spec, dict) else None
    return interval if isinstance(interval, str) else None


def _policy_changes(
    domain: Domain,
    min_interval_seconds: str | None,
    default_interval: str | None,
    default_interval_other: str,
) -> tuple[str | None, dict[str, object]]:
    """``(refusal, changes)``: why the post is refused (``None`` when it may be
    stored), and the columns to write.

    Each field is its own view/edit row (archiver#647), so a post carries one
    field or both; an absent field is left as stored, and a post with neither
    is refused. A blank ``default_interval`` clears the cadence.

    The cadence goes through ``resolve_cadence`` like the item cadence editor
    (archiver#614): a listed value, or Other… held to the grammar and a
    one-minute floor, except that the interval already stored passes back
    unfloored - an imported or API-set value must not strand the operator on
    re-save. The API takes the full grammar.
    """
    changes: dict[str, object] = {}
    if min_interval_seconds is None and default_interval is None:
        return "Nothing to save.", changes
    if min_interval_seconds is not None:
        try:
            seconds = float(min_interval_seconds.strip())
        except ValueError:
            return "The minimum interval must be a number of seconds.", changes
        if not math.isfinite(seconds) or seconds < 0:
            return "The minimum interval must be a finite number of seconds, 0 or more.", changes
        changes["min_interval_seconds"] = seconds
    if default_interval is not None:
        try:
            interval = resolve_cadence(
                default_interval.strip(), default_interval_other, stored=_stored_interval(domain)
            )
        except CadenceRefused as e:
            return str(e), {}
        if interval:
            ok, _errors = validate_domain_watch_spec({"schema_version": 1, "interval": interval})
            if not ok:
                return f"“{interval}” is not a valid interval.", {}
        changes["default_watch_spec"] = (
            {"schema_version": 1, "interval": interval} if interval else None
        )
    return None, changes


@router.post("/{name}/fetch-policy")
async def update_fetch_policy(
    name: str,
    request: Request,
    min_interval_seconds: str = Form(default=""),
    default_interval: str = Form(default=""),
    default_interval_other: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> Response:
    """Store the host's minimum interval (live since F1) and/or default cadence (live, #364).

    Each row posts its own field (archiver#647); a field absent from the post is
    left as stored, so an interval-only save touches no ``ANNOUNCING_COLUMNS``
    and takes no item locks. An empty ``default_interval`` clears the cadence.
    HTMX requests get the re-rendered ``_policy_partial.html`` and a toast,
    success or refusal; a refusal writes nothing. Non-HTMX requests get POST→303
    back to detail, the notes row's fallback - a refusal is then silent (the
    page shows the stored values), the price of a no-JS path on an operator
    screen.
    """
    domain = await _get_domain_or_404(name, session)
    # Presence, not value: FastAPI hands a blank field its default, and a blank
    # cadence is a real post (it clears the cadence).
    posted = (await request.form()).keys()
    refusal, changes = _policy_changes(
        domain,
        min_interval_seconds if "min_interval_seconds" in posted else None,
        default_interval if "default_interval" in posted else None,
        default_interval_other,
    )
    if refusal is None:
        domain = await update_domain(session, name, changes, create=False)
        if domain is None:  # deleted since the read above (CR 4)
            raise DashboardNotFound(f"Domain {name!r} not found")
        await session.commit()
        await session.refresh(domain)

    if not request.headers.get("HX-Request"):
        return RedirectResponse(url=f"/dashboard/domains/{name}", status_code=303)

    response = _templates.TemplateResponse(
        request,
        "domains/_policy_partial.html",
        {
            "user": user,
            "domain": domain,
            "cadence_labels": CADENCE_LABELS,
            "stored_interval": _stored_interval(domain),
            "min_interval_text": _seconds_text(domain.min_interval_seconds),
            "cadence_text": _cadence_text(_stored_interval(domain)),
            "fetch_policy_live": producer_enabled(),
            "swapped": True,
        },
    )
    flash = (
        {"level": "success", "body": "Fetch policy saved."}
        if refusal is None
        else {"level": "error", "body": refusal}
    )
    response.headers["HX-Trigger"] = json.dumps({"showFlash": flash})
    return response


# ---------------------------------------------------------------------------
# POST /dashboard/domains/{name}/archive
# POST /dashboard/domains/{name}/restore
# ---------------------------------------------------------------------------


@router.post("/{name}/archive")
async def archive_domain(
    name: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Archive a domain, suspending its host (archiver#360); redirect to detail."""
    await _get_domain_or_404(name, session)
    await update_domain(session, name, {"archived_at": datetime.now(UTC)}, create=False)
    await session.commit()
    return RedirectResponse(url=f"/dashboard/domains/{name}", status_code=303)


@router.post("/{name}/restore")
async def restore_domain(
    name: str,
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
):
    """Restore an archived domain, resuming its host unless inactive; redirect to detail."""
    await _get_domain_or_404(name, session)
    await update_domain(session, name, {"archived_at": None}, create=False)
    await session.commit()
    return RedirectResponse(url=f"/dashboard/domains/{name}", status_code=303)
