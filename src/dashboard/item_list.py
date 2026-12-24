"""The Information Items list's query: one row per item, its Status in SQL (archiver#649).

**One row per item.** ``InfoItem`` outer-joins its *active* binding
(``uq_info_item_sources_active`` allows one), that binding's ``InfoSource``, the
source's host ``Domain`` and the item's ``watch_status`` row. Every join is
to-one, so the row count is the item count: search, filter, sort and page all
happen in SQL, across pages.

**Status** is one word per item. It is drawn from the same facts the Watcher
panel reads, and the first rule that matches wins:

1. ``archived``: the item is archived (#361);
2. ``host_archived``, then ``host_paused``: the host is suspended (#360), in
   #647's words;
3. ``not_watching`` ("nothing to fetch"): outside the announced set. That means no
   active binding, or a source without ``source_specs``
   (``announceable_specs_clause``). It is judged before the status row, which can
   outlive the fact it describes;
4. ``retrieval_failed``, then ``not_watched``: nothing is checked on a schedule -
   the item's own choice, or Watcher's applied one (a start in flight). It can still
   be retrieved (#714), and its health is as old as its last fetch, so the active
   source's latest retrieval ending ``failed`` or ``abandoned`` is named here. A
   later fetch that Watcher reports ``ok`` clears it, if the source has a kept file:
   Check now, the dashboard's retry, writes no retrieval, and Watcher also calls a
   file with no readable text ``ok``, though nothing of it is kept;
5. ``no_status``: announced, but Watcher has never reported;
6. ``ok``, ``unchecked`` or ``unhealthy``: the health Watcher reported. ``"ok"``
   is the only healthy value. NULL and ``"unknown"`` read as not checked yet.
   Anything else is unhealthy, and the cell shows the token verbatim.

``status_expr`` is that ladder in SQL, for the cell, the filter and the sort.
``status_from_watch`` reads it off ``build_watch_context``'s output instead, the
panel's own derivation. ``tests/dashboard/test_item_list.py`` holds the two equal
for every case, so the list and the panel cannot drift.

**Sort rank** is separate from precedence. Ascending puts what needs attention
first, and ``ok`` last.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Select, and_, case, exists, func, or_, select

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemIdentifier,
    InfoItemSource,
    InfoSource,
    Retrieval,
    SourceRevision,
    WatchStatus,
)
from src.core.services.registry_announcement import announceable_specs_clause
from src.core.services.retrievals import STATE_ABANDONED, STATE_FAILED
from src.core.url_canonicalization import canonicalize_url
from src.dashboard.text_filter import free_text

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement

    from src.dashboard.watch_panel import WatchPanelContext

#: Keys in sort rank: ascending is what needs attention first.
STATUS_KEYS: tuple[str, ...] = (
    "unhealthy",
    "retrieval_failed",
    "no_status",
    "unchecked",
    "not_watching",
    "not_watched",
    "host_paused",
    "host_archived",
    "archived",
    "ok",
)
STATUS_RANK: dict[str, int] = {key: rank for rank, key in enumerate(STATUS_KEYS)}
#: The cell's word. ``unhealthy`` shows Watcher's health token instead; this is
#: its filter label.
STATUS_LABELS: dict[str, str] = {
    "unhealthy": "not healthy",
    "retrieval_failed": "retrieval failed",
    "no_status": "no status",
    "unchecked": "not checked yet",
    "not_watching": "nothing to fetch",
    "not_watched": "not watched",
    "host_paused": "host paused",
    "host_archived": "host archived",
    "archived": "archived",
    "ok": "ok",
}
#: The pre-#714 key, so a bookmarked filter still works.
_LEGACY_STATUS = {"paused": "not_watched"}
STATUS_BADGES: dict[str, str] = {
    "unhealthy": "danger",
    "retrieval_failed": "danger",
    "archived": "warning",
    "host_archived": "warning",
    "ok": "success",
}


#: The retrieval states that ended with no file (archiver#714).
_NOT_KEPT = (STATE_FAILED, STATE_ABANDONED)


def _retrieval_failed_expr() -> ColumnElement[bool]:
    """Whether the active source's latest retrieval failed, with nothing good since.

    NULL with no retrieval. ``retrievals.latest_for_source``'s row, as a subquery.
    """
    good_since = and_(
        WatchStatus.health == "ok",
        WatchStatus.last_observed_at > Retrieval.closed_at,
        exists().where(
            SourceRevision.info_source_id == Retrieval.info_source_id,
            SourceRevision.blob_fingerprint.is_not(None),
            SourceRevision.persisted_at.is_not(None),
        ),
    )
    return (
        select(and_(Retrieval.state.in_(_NOT_KEPT), ~func.coalesce(good_since, False)))
        .where(
            Retrieval.info_item_id == InfoItem.info_item_id,
            Retrieval.info_source_id == InfoItemSource.info_source_id,
        )
        .order_by(Retrieval.created_at.desc(), Retrieval.retrieval_id.desc())
        .limit(1)
        .correlate(InfoItem, InfoItemSource, WatchStatus)
        .scalar_subquery()
    )


def _retrieval_failed(
    retrieval: Retrieval | None, status: WatchStatus | None, has_file: bool
) -> bool:
    """``_retrieval_failed_expr`` over loaded rows."""
    if retrieval is None or retrieval.state not in _NOT_KEPT:
        return False
    return not (
        has_file
        and status is not None
        and status.health == "ok"
        and status.last_observed_at is not None
        and status.last_observed_at > retrieval.closed_at
    )


def status_expr() -> ColumnElement[str]:
    """The Status ladder as SQL, over ``list_select``'s joins."""
    return case(
        (InfoItem.archived_at.is_not(None), "archived"),
        (Domain.archived_at.is_not(None), "host_archived"),
        (Domain.is_active.is_(False), "host_paused"),
        (~announceable_specs_clause(), "not_watching"),
        (
            or_(InfoItem.watch_active.is_(False), WatchStatus.applied_active.is_(False)),
            case((_retrieval_failed_expr(), "retrieval_failed"), else_="not_watched"),
        ),
        (WatchStatus.info_item_id.is_(None), "no_status"),
        (WatchStatus.health == "ok", "ok"),
        (or_(WatchStatus.health.is_(None), WatchStatus.health == "unknown"), "unchecked"),
        else_="unhealthy",
    )


def status_from_watch(
    watch: WatchPanelContext,
    host: Domain | None,
    *,
    status: WatchStatus | None,
    retrieval: Retrieval | None,
    has_file: bool,
) -> str:
    """The same ladder, read off the panel's context: ``status_expr``'s reference.

    ``host`` tells an archived host from a paused one; the context names only
    that it is suspended (``suspended_by``). ``retrieval`` is the active source's
    latest and ``has_file`` whether that source has a kept file; the panel reads neither.
    """
    if watch["archived"]:
        return "archived"
    if watch["suspended_by"] is not None:
        return "host_archived" if host is not None and host.archived_at else "host_paused"
    if watch["state"] == "not_watching":
        return "not_watching"
    if watch["desired_active"] is False or watch["applied_active"] is False:
        failed = _retrieval_failed(retrieval, status, has_file)
        return "retrieval_failed" if failed else "not_watched"
    if watch["state"] == "no_status":
        return "no_status"
    if watch["health"] == "ok":
        return "ok"
    if watch["health"] in (None, "unknown"):
        return "unchecked"
    return "unhealthy"


def last_changed_expr() -> ColumnElement:
    """The active source's latest capture (``ix_source_revisions_source_captured``)."""
    return (
        select(func.max(SourceRevision.captured_at))
        .where(SourceRevision.info_source_id == InfoItemSource.info_source_id)
        .scalar_subquery()
    )


def list_select() -> Select:
    """Every item, one row each: the item, its active source, Status and both times."""
    status = status_expr()
    return (
        select(
            InfoItem,
            InfoItem.info_item_id,
            InfoSource.info_source_id.label("source_id"),
            InfoSource.url.label("url"),
            status.label("status"),
            WatchStatus.health.label("health"),
            WatchStatus.last_observed_at.label("last_observed_at"),
            last_changed_expr().label("last_changed_at"),
        )
        .select_from(InfoItem)
        .outerjoin(
            InfoItemSource,
            and_(
                InfoItemSource.info_item_id == InfoItem.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            ),
        )
        .outerjoin(InfoSource, InfoSource.info_source_id == InfoItemSource.info_source_id)
        .outerjoin(Domain, Domain.name == InfoSource.domain_name)
        .outerjoin(WatchStatus, WatchStatus.info_item_id == InfoItem.info_item_id)
    )


# ---------------------------------------------------------------------------
# Search, filter, sort: the list route's params (HTMX.md § A list that filters
# itself, § A column that sorts)
# ---------------------------------------------------------------------------

#: Sortable columns: key -> the header's label and the direction its link opens at
#: (text and Status ascending, timestamps newest first).
SORT_COLUMNS: dict[str, tuple[str, str]] = {
    "name": ("Name", "asc"),
    "source": ("Information Source", "asc"),
    "status": ("Status", "asc"),
    "last_observed": ("Last Observed", "desc"),
    "last_changed": ("Last Changed", "desc"),
}
DEFAULT_SORT = ("last_observed", "desc")


def _sort_expr(key: str) -> ColumnElement:
    if key == "name":
        return func.lower(InfoItem.name)
    if key == "source":
        return InfoSource.url
    if key == "status":
        return case(STATUS_RANK, value=status_expr())
    if key == "last_observed":
        return WatchStatus.last_observed_at
    return last_changed_expr()


def parse_sort(sort: str | None, direction: str | None) -> tuple[str, str]:
    """Known values only: the dashboard ignores, never 422s (docs/SCREENS.md)."""
    return (
        sort if sort in SORT_COLUMNS else DEFAULT_SORT[0],
        direction if direction in ("asc", "desc") else DEFAULT_SORT[1],
    )


def sort_params(key: str, direction: str) -> dict[str, str]:
    """The sort as URL params: none for the default, so a default URL stays bare."""
    return {} if (key, direction) == DEFAULT_SORT else {"sort": key, "dir": direction}


def sort_clause(key: str, direction: str) -> ColumnElement:
    """The sort key, NULLs last both ways; the caller ends in the primary key (#149)."""
    expr = _sort_expr(key)
    return (expr.desc() if direction == "desc" else expr.asc()).nulls_last()


def search_text(q: str | None, name_contains: str | None) -> str | None:
    """``q``, else the pre-#649 ``name_contains``, as ``free_text`` reads it."""
    return free_text(q if q is not None else name_contains)


def search_where(text: str) -> ColumnElement[bool]:
    """Title or active source URL contains ``text``, case-insensitively and literally.

    A pasted URL also matches as ``canonicalize_url`` stores it (lowercased scheme
    and host, no fragment, single slashes); one that won't parse matches raw only.
    An identifier value of any type matches only exactly, as the API's lookup
    does (archiver#664): a semi-join, so the list stays one row per item.
    """
    terms = {text}
    if "://" in text:
        try:
            terms.add(canonicalize_url(text))
        except ValueError:
            pass
    return or_(
        InfoItem.name.icontains(text, autoescape=True),
        *(InfoSource.url.icontains(term, autoescape=True) for term in sorted(terms)),
        InfoItem.info_item_id.in_(
            select(InfoItemIdentifier.info_item_id).where(InfoItemIdentifier.value == text)
        ),
    )


def status_filter(status: str | None) -> str | None:
    """A known Status key, else no filter."""
    status = _LEGACY_STATUS.get(status or "", status)
    return status if status in STATUS_RANK else None
