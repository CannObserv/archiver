"""The Information Items list's Status, held to the Watcher panel (archiver#649).

The list's Status is SQL (it filters and sorts across pages); the panel's state
is Python over loaded rows. Neither may drift from the other: for every seeded
case, the SQL value equals ``status_from_watch`` over ``build_watch_context``'s
output for the same item, and both equal the case's expected word.
"""

from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from src.core.models import Domain, InfoItemSource, InfoSource, SourceRevision, WatchStatus
from src.core.services import retrievals
from src.core.services.registry_announcement import source_is_announceable
from src.dashboard.item_list import (
    STATUS_KEYS,
    STATUS_LABELS,
    STATUS_RANK,
    list_select,
    status_from_watch,
)
from src.dashboard.watch_panel import build_watch_context
from tests.dashboard._item_states import CASES, seed

TAG = "parity649"


async def _panel_status(session, item) -> str:
    """The Status the panel's own derivation reads, loaded as the detail route loads it."""
    binding = (
        await session.execute(
            select(InfoItemSource).where(
                InfoItemSource.info_item_id == item.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    source = await session.get(InfoSource, binding.info_source_id) if binding else None
    host = (
        (
            await session.execute(select(Domain).where(Domain.name == source.domain_name))
        ).scalar_one_or_none()
        if source is not None
        else None
    )
    status = await session.get(WatchStatus, item.info_item_id)
    latest, has_file = None, False
    if source is not None:
        has_file = bool(
            await session.scalar(
                select(func.count()).where(
                    SourceRevision.info_source_id == source.info_source_id,
                    SourceRevision.persisted_at.is_not(None),
                )
            )
        )
        latest, _ = await retrievals.latest_for_source(
            session, item.info_item_id, source.info_source_id
        )
    watch = build_watch_context(
        host=host,
        profile=None,
        is_announceable=source_is_announceable(source),
        item=item,
        status=status,
        last_changed_at=None,
        now=datetime.now(UTC),
    )
    return status_from_watch(watch, host, status=status, retrieval=latest, has_file=has_file)


@pytest.mark.asyncio
async def test_sql_status_matches_the_panel_for_every_case(session):
    items = await seed(session, TAG)
    stmt = list_select()
    rows = {r.info_item_id: r.status for r in (await session.execute(stmt)).all()}

    seen = {}
    for case in CASES:
        item = items[case.slug]
        seen[case.slug] = (rows[item.info_item_id], await _panel_status(session, item))
    expected = {case.slug: (case.expect, case.expect) for case in CASES}
    assert seen == expected


def test_every_status_has_a_label_and_a_rank():
    assert set(STATUS_LABELS) == set(STATUS_KEYS) == set(STATUS_RANK)
    assert sorted(STATUS_RANK.values()) == list(range(len(STATUS_KEYS)))


def test_rank_puts_what_needs_attention_first_and_ok_last():
    order = sorted(STATUS_KEYS, key=STATUS_RANK.get)
    assert order[:2] == ["unhealthy", "retrieval_failed"]
    assert order[-1] == "ok"


def test_every_case_status_is_a_known_key():
    assert {case.expect for case in CASES} == set(STATUS_KEYS)
