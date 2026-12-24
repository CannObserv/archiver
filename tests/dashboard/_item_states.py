"""One InfoItem per Status the Information Items list derives (archiver#649).

Shared by the list's route tests and the parity test that holds the list's SQL
Status to the Watcher panel's ``build_watch_context``. Each case names the
Status it must read as; several Statuses get more than one case, where two
different facts arrive at the same word.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.models import (
    Domain,
    InfoItem,
    InfoItemSource,
    InfoSource,
    Retrieval,
    SourceRevision,
    WatchStatus,
)

STAMP = datetime(2026, 6, 11, 11, 0, tzinfo=UTC)
#: Every retrieval below closes after ``STAMP``, the default ``last_observed_at``.
CLOSED = STAMP + timedelta(hours=1)
LATER = STAMP + timedelta(hours=2)
_SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}


@dataclass(frozen=True)
class Case:
    """An item's facts, and the Status the list must show for them."""

    slug: str
    expect: str
    item: dict = field(default_factory=dict)
    #: ``None``: no binding at all.
    specs: list | None = field(default_factory=lambda: [_SPEC])
    #: Domain kwargs for the source's host; ``None`` leaves the host without a row.
    host: dict | None = None
    #: WatchStatus overrides; ``None``: no status row.
    status: dict | None = field(default_factory=dict)
    #: Bind the source, then deactivate the binding: a past binding only.
    inactive_binding: bool = False
    #: Retrieval states of the active source, oldest first (archiver#714).
    retrievals: tuple[str, ...] = ()
    #: Whether the active source has a file in the permanent store.
    kept_file: bool = False
    #: Retrieval states of a source the item no longer uses.
    past_retrievals: tuple[str, ...] = ()


_UNWATCHED = {"watch_active": False}

CASES: tuple[Case, ...] = (
    Case("archived", "archived", item={"archived_at": STAMP}),
    Case(
        "archived-on-paused-host",
        "archived",
        item={"archived_at": STAMP},
        host={"is_active": False},
    ),
    Case("host-archived", "host_archived", host={"archived_at": STAMP}),
    Case(
        "host-archived-and-paused", "host_archived", host={"archived_at": STAMP, "is_active": False}
    ),
    Case("host-paused", "host_paused", host={"is_active": False}),
    Case("host-active", "ok", host={}),
    Case("unbound", "not_watching", specs=None, status=None),
    Case("no-specs", "not_watching", specs=[], status=None),
    Case("no-specs-lingering-row", "not_watching", specs=[]),
    Case("past-binding-only", "not_watching", inactive_binding=True, status=None),
    Case(
        "unwatched", "not_watched", item={"watch_active": False}, status={"applied_active": False}
    ),
    Case("unwatched-unreported", "not_watched", item={"watch_active": False}, status=None),
    Case("stop-pending", "not_watched", item={"watch_active": False}),
    Case("applied-unwatched", "not_watched", status={"applied_active": False}),
    Case(
        "start-pending",
        "not_watched",
        item={"watch_active": True},
        status={"applied_active": False},
    ),
    Case("retrieval-failed", "retrieval_failed", item=_UNWATCHED, retrievals=("failed",)),
    Case("retrieval-abandoned", "retrieval_failed", item=_UNWATCHED, retrievals=("abandoned",)),
    Case(
        "retrieval-failed-unreported",
        "retrieval_failed",
        item=_UNWATCHED,
        status=None,
        retrievals=("failed",),
    ),
    Case("refresh-failed", "retrieval_failed", item=_UNWATCHED, retrievals=("kept", "failed")),
    Case("retried-and-kept", "not_watched", item=_UNWATCHED, retrievals=("failed", "kept")),
    Case("being-retried", "not_watched", item=_UNWATCHED, retrievals=("failed", "requested")),
    Case(
        "old-source-failed",
        "not_watched",
        item=_UNWATCHED,
        retrievals=("kept",),
        past_retrievals=("failed",),
    ),
    # Check now is the dashboard's retry, and it writes no retrieval.
    Case(
        "failed-then-checked-ok",
        "not_watched",
        item=_UNWATCHED,
        status={"last_observed_at": LATER},
        retrievals=("failed",),
        kept_file=True,
    ),
    # Watcher calls a file with no readable text ok, and keeps nothing.
    Case(
        "failed-then-checked-empty",
        "retrieval_failed",
        item=_UNWATCHED,
        status={"last_observed_at": LATER},
        retrievals=("failed",),
    ),
    Case(
        "failed-with-an-older-file",
        "retrieval_failed",
        item=_UNWATCHED,
        retrievals=("failed",),
        kept_file=True,
    ),
    Case(
        "failed-then-checked-error",
        "retrieval_failed",
        item=_UNWATCHED,
        status={"last_observed_at": LATER, "health": "error"},
        retrievals=("failed",),
    ),
    # Watched: health already says how fetching goes.
    Case("watched-retrieval-failed", "ok", retrievals=("failed",)),
    Case("no-status", "no_status", status=None),
    Case("ok", "ok"),
    Case("ok-no-opinion", "ok", item={"watch_active": None}),
    Case("unknown", "unchecked", status={"health": "unknown"}),
    Case("null-health", "unchecked", status={"health": None}),
    Case("error", "unhealthy", status={"health": "error", "health_reason": "http_status"}),
    Case("degraded", "unhealthy", status={"health": "degraded"}),
)


def _add_retrievals(session, item, source, states, *, after=STAMP) -> None:
    for n, state in enumerate(states):
        session.add(
            Retrieval(
                info_item_id=item.info_item_id,
                info_source_id=source.info_source_id,
                state=state,
                created_at=after + timedelta(minutes=n),
                closed_at=None if state == "requested" else CLOSED,
            )
        )


async def seed(session: AsyncSession, tag: str, cases=CASES) -> dict[str, InfoItem]:
    """Seed every case under ``tag`` (in names and hosts); return items by slug."""
    items: dict[str, InfoItem] = {}
    for case in cases:
        host = f"{case.slug}.{tag}.example"
        if case.host is not None:
            session.add(Domain(name=host, **case.host))
        item = InfoItem(name=f"{tag} {case.slug}", **case.item)
        session.add(item)
        await session.flush()
        if case.specs is not None:
            source = InfoSource(
                url=f"https://{host}/page", source_specs=case.specs, domain_name=host
            )
            session.add(source)
            await session.flush()
            binding = InfoItemSource(
                info_item_id=item.info_item_id, info_source_id=source.info_source_id
            )
            if case.inactive_binding:
                binding.deactivated_at = STAMP
            session.add(binding)
            _add_retrievals(session, item, source, case.retrievals)
            if case.kept_file:
                session.add(
                    SourceRevision(
                        info_source_id=source.info_source_id,
                        captured_at=STAMP,
                        content_fingerprint="cd" * 32,
                        blob_fingerprint="ab" * 32,
                        persisted_at=STAMP,
                    )
                )
            if case.past_retrievals:
                past = InfoSource(
                    url=f"https://{host}/old", source_specs=case.specs, domain_name=host
                )
                session.add(past)
                await session.flush()
                _add_retrievals(session, item, past, case.past_retrievals, after=LATER)
        if case.status is not None:
            values = dict(
                info_item_id=item.info_item_id,
                applied_generation=item.announcement_generation,
                applied_active=True,
                last_attempt_at=STAMP,
                last_observed_at=STAMP,
                health="ok",
                occurred_at=STAMP,
            )
            values.update(case.status)
            session.add(WatchStatus(**values))
        await session.flush()
        items[case.slug] = item
    return items
