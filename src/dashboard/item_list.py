"""The Information Items list: its columns, labels, search and sort (archiver#649).

One row per item, over ``src/core/services/item_status.py``'s joins. **Status** is that
module's ladder, shared with the API (archiver#745): change a rule there.

``status_from_watch`` reads the same ladder off ``build_watch_context``'s output
instead, the Watcher panel's own derivation. ``tests/dashboard/test_item_list.py``
holds the two equal for every case, so the list and the panel cannot drift.

The cell shows an unhealthy item's health token verbatim. **Sort rank** is separate
from precedence: ascending puts what needs attention first, and ``ok`` last.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from sqlalchemy import Select, case, func, or_, select

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemIdentifier,
    InfoSource,
    Retrieval,
    WatchStatus,
)
from src.core.services.item_status import (
    RETRIEVAL_NOT_KEPT,
    STATUS_KEYS,
    item_select,
    last_changed_expr,
    status_expr,
)
from src.core.url_canonicalization import canonicalize_url
from src.dashboard.text_filter import free_text

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement

    from src.dashboard.watch_panel import WatchPanelContext

#: ``STATUS_KEYS`` is in sort rank: ascending is what needs attention first.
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


def _retrieval_failed(
    retrieval: Retrieval | None, status: WatchStatus | None, has_file: bool
) -> bool:
    """``item_status``'s failed-retrieval rule over loaded rows."""
    if retrieval is None or retrieval.state not in RETRIEVAL_NOT_KEPT:
        return False
    return not (
        has_file
        and status is not None
        and status.health == "ok"
        and status.last_observed_at is not None
        and status.last_observed_at > retrieval.closed_at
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


def list_select() -> Select:
    """Every item, one row each: the item, its active source, Status and both times."""
    return item_select(
        InfoItem,
        InfoItem.info_item_id,
        InfoSource.info_source_id.label("source_id"),
        InfoSource.url.label("url"),
        status_expr().label("status"),
        WatchStatus.health.label("health"),
        WatchStatus.last_observed_at.label("last_observed_at"),
        last_changed_expr().label("last_changed_at"),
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
