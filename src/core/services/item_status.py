"""An item's Status: one word for how its watching goes, in SQL (archiver#649, #745).

The API's ``watch.status`` and ``?status=``, and the dashboard list's cell, filter and
sort, all read ``status_expr``, so the two surfaces can't disagree.

**One row per item.** ``item_select`` outer-joins an ``InfoItem``'s *active* binding
(``uq_info_item_sources_active`` allows one), that binding's ``InfoSource``, the
source's host ``Domain`` and the item's ``watch_status`` row. Every join is
to-one, so the row count is the item count: filter, sort and page all happen in SQL.

**Status** is drawn from the same facts the dashboard's Watcher panel reads, and the
first rule that matches wins:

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
   Anything else is unhealthy.

``src/dashboard/item_list.py``'s ``status_from_watch`` is the same ladder read off the
panel's own derivation, and ``tests/dashboard/test_item_list.py`` holds the two equal.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import Row, Select, and_, case, exists, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    Retrieval,
    SourceRevision,
    TemporalProfile,
    WatchStatus,
)
from src.core.services.cadence_resolution import ResolvedInterval, resolve_interval
from src.core.services.registry_announcement import announceable_specs_clause
from src.core.services.retrievals import STATE_ABANDONED, STATE_FAILED
from src.core.url_canonicalization import canonicalize_url

if TYPE_CHECKING:
    from sqlalchemy import ColumnElement

#: Every Status, what needs attention first. The dashboard sorts by this order.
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

#: The retrieval states that ended with no file (archiver#714).
RETRIEVAL_NOT_KEPT = (STATE_FAILED, STATE_ABANDONED)


def item_select(*columns) -> Select:
    """Select ``columns`` over every item, one row each, on the joins Status reads."""
    return (
        select(*columns)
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
        select(and_(Retrieval.state.in_(RETRIEVAL_NOT_KEPT), ~func.coalesce(good_since, False)))
        .where(
            Retrieval.info_item_id == InfoItem.info_item_id,
            Retrieval.info_source_id == InfoItemSource.info_source_id,
        )
        .order_by(Retrieval.created_at.desc(), Retrieval.retrieval_id.desc())
        .limit(1)
        .correlate(InfoItem, InfoItemSource, WatchStatus)
        .scalar_subquery()
    )


def status_expr() -> ColumnElement[str]:
    """The Status ladder as SQL, over ``item_select``'s joins."""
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


def last_changed_expr() -> ColumnElement:
    """The active source's latest capture (``ix_source_revisions_source_captured``).

    When the newest version first appeared: content that changes back moves nothing.
    """
    return (
        select(func.max(SourceRevision.captured_at))
        .where(SourceRevision.info_source_id == InfoItemSource.info_source_id)
        .scalar_subquery()
    )


@dataclass(frozen=True, slots=True)
class ItemWatch:
    """An item's Status and the facts behind it.

    ``interval`` is the one Archiver announces. ``reported`` is Watcher's last report,
    ``None`` before the first; its ``applied_interval`` is the one Watcher runs.
    """

    status: str
    interval: ResolvedInterval
    reported: WatchStatus | None
    last_changed_at: datetime | None


def watch_select() -> Select:
    """``(InfoItem, …)`` rows for :func:`watch_of`, one per item, over ``item_select``.

    One statement for a filter on Status and the Status shown, so a row can't be
    matched under one word and shown under another.
    """
    return item_select(
        InfoItem,
        status_expr().label("status"),
        Domain,
        TemporalProfile,
        WatchStatus,
        last_changed_expr().label("last_changed_at"),
    ).outerjoin(TemporalProfile, TemporalProfile.info_item_id == InfoItem.info_item_id)


def watch_of(row: Row) -> ItemWatch:
    """The :class:`ItemWatch` in a ``watch_select`` row."""
    return ItemWatch(
        status=row.status,
        interval=resolve_interval(
            profile=row.TemporalProfile, item=row.InfoItem, domain=row.Domain
        ),
        reported=row.WatchStatus,
        last_changed_at=row.last_changed_at,
    )


async def load_watches(session: AsyncSession, item_ids: Collection[ULID]) -> dict[ULID, ItemWatch]:
    """Each item's :class:`ItemWatch`, in one query."""
    if not item_ids:
        return {}
    rows = await session.execute(watch_select().where(InfoItem.info_item_id.in_(item_ids)))
    return {row.InfoItem.info_item_id: watch_of(row) for row in rows}


def watch_active_clause(active: bool) -> ColumnElement[bool]:
    """Switched off (``False``), or not switched off.

    NULL, "no opinion yet", counts as on, as ``status_expr`` counts it: an item created
    without ``watch_active`` holds it, and Watcher checks that item.
    """
    return InfoItem.watch_active.is_(False) if not active else InfoItem.watch_active.is_not(False)


def source_url_clause(url: str) -> ColumnElement[bool]:
    """The active source's address is ``url``, as given or as ``canonicalize_url`` stores it.

    Raises ValueError for a ``url`` with no scheme or host: no source can have it.
    """
    return InfoSource.url.in_({url, canonicalize_url(url)})
