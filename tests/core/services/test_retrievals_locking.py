"""Retrieval writes never wait on, or double, another transaction's (archiver#714 slice B).

Real rows, two sessions from one factory:

- a dispatch skips a queued row whose item another transaction holds, rather than
  waiting for it under the advisory lock that every fact's dispatch needs;
- two dispatches serialize on that lock, so together they stay under the limit;
- two writers that both find a source newly fetchable leave one open row;
- a spec edit that makes a source fetchable waits for a swap away from it, and
  leaves nothing open for the source the item left;
- a request over the API waits for a swap, and asks for the source the item has now.
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select, text

from src.core.models import InfoItem, InfoItemSource, InfoSource, Retrieval, WatchStatus
from src.core.services import retrievals as rt
from src.core.tools.rep_fields_gate import lock_info_item
from src.core.tools.swap_primary_source import swap_primary_source
from src.core.tools.update_info_source_specs import update_info_source_specs

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("clean")]

ON = {rt.ISSUANCE_ENV: "1"}
SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
_TRUNCATE = text(
    "TRUNCATE TABLE information.info_items, information.info_sources, "
    "information.changes_outbox CASCADE"
)


@pytest.fixture
async def clean(test_engine):
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)
    yield
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)


async def _seed(factory, count: int, *, state: str | None = "queued") -> list[InfoItem]:
    """``count`` items, each on its own host, acknowledged by Watcher."""
    items = []
    async with factory() as s:
        for n in range(count):
            source = InfoSource(
                url=f"https://h{n}.example/a.pdf",
                domain_name=f"h{n}.example",
                source_specs=[{"schema_version": 1, "extraction": {"algorithm": "full_page"}}],
            )
            item = InfoItem(
                name=f"lock probe {n}", announcement_generation=1, announced_at=datetime.now(UTC)
            )
            s.add_all([source, item])
            await s.flush()
            s.add_all(
                [
                    InfoItemSource(
                        info_item_id=item.info_item_id, info_source_id=source.info_source_id
                    ),
                    WatchStatus(
                        info_item_id=item.info_item_id,
                        applied_generation=1,
                        health="ok",
                        occurred_at=datetime.now(UTC),
                    ),
                ]
            )
            if state is not None:
                s.add(
                    Retrieval(
                        info_item_id=item.info_item_id,
                        info_source_id=source.info_source_id,
                        state=state,
                    )
                )
            items.append(item)
        await s.commit()
    return items


async def _count(factory, state: str) -> int:
    async with factory() as s:
        return (
            await s.execute(
                select(func.count()).select_from(Retrieval).where(Retrieval.state == state)
            )
        ).scalar_one()


async def test_a_dispatch_skips_an_item_another_transaction_holds(session_factory):
    held, free = await _seed(session_factory, 2)
    async with session_factory() as holder, session_factory() as worker:
        await holder.execute(
            select(InfoItem.info_item_id)
            .where(InfoItem.info_item_id == held.info_item_id)
            .with_for_update()
        )

        sent = await asyncio.wait_for(rt.dispatch(worker, environ=ON), timeout=5)

        assert [row.info_item_id for row in sent] == [free.info_item_id]
        await worker.commit()
        await holder.rollback()
    assert await _count(session_factory, "queued") == 1


async def test_concurrent_dispatches_stay_under_the_limit_together(session_factory):
    await _seed(session_factory, 6)

    async def _one() -> None:
        async with session_factory() as s:
            await rt.dispatch(s, environ=ON)
            await s.commit()

    await asyncio.wait_for(asyncio.gather(_one(), _one()), timeout=10)

    assert await _count(session_factory, "requested") == rt.DEFAULT_MAX_OPEN


async def test_two_writers_queue_one_row(session_factory):
    [item] = await _seed(session_factory, 1, state=None)

    async def _one() -> None:
        async with session_factory() as s:
            await rt.queue_retrieval(s, item.info_item_id)
            await asyncio.sleep(0.2)  # both asked before either commits
            await s.commit()

    await asyncio.wait_for(asyncio.gather(_one(), _one()), timeout=10)

    assert await _count(session_factory, "queued") == 1


@pytest.mark.parametrize("new_specs", [[SPEC], []], ids=["fetchable", "never-extracted"])
async def test_a_spec_edit_waits_for_a_swap_away_from_its_source(session_factory, new_specs):
    [item] = await _seed(session_factory, 1, state=None)
    async with session_factory() as s:
        old_id = (await s.execute(select(InfoItemSource.info_source_id))).scalar_one()
        (await s.get(InfoSource, old_id)).source_specs = []
        new = InfoSource(
            url="https://new.example/a.pdf", domain_name="new.example", source_specs=new_specs
        )
        s.add(new)
        await s.commit()

    async def _edit() -> None:
        async with session_factory() as s:
            await update_info_source_specs(s, info_source_id=old_id, source_specs=[SPEC])
            await s.commit()

    async with session_factory() as swapper:
        await lock_info_item(swapper, item.info_item_id)
        edit = asyncio.create_task(_edit())
        await asyncio.sleep(0.3)  # the edit reaches the item's lock
        await swap_primary_source(
            swapper, info_item_id=item.info_item_id, info_source_id=new.info_source_id
        )
        await swapper.commit()
    await asyncio.wait_for(edit, timeout=10)

    async with session_factory() as s:
        asked = (await s.execute(select(Retrieval.info_source_id))).scalars().all()
    assert asked == ([new.info_source_id] if new_specs else [])


async def test_a_request_waits_for_a_swap_and_asks_for_the_new_source(session_factory):
    [item] = await _seed(session_factory, 1, state=None)
    async with session_factory() as s:
        new = InfoSource(
            url="https://new.example/a.pdf", domain_name="new.example", source_specs=[SPEC]
        )
        s.add(new)
        await s.commit()

    async def _ask() -> tuple:
        async with session_factory() as s:
            row, queued = await rt.request_retrieval(s, item.info_item_id)
            await s.commit()
            return row.info_source_id, queued

    async with session_factory() as swapper:
        await lock_info_item(swapper, item.info_item_id)
        ask = asyncio.create_task(_ask())
        await asyncio.sleep(0.3)  # the request reaches the item's lock
        await swap_primary_source(
            swapper, info_item_id=item.info_item_id, info_source_id=new.info_source_id
        )
        await swapper.commit()

    assert await asyncio.wait_for(ask, timeout=10) == (new.info_source_id, False)


async def test_two_requests_at_once_queue_one(session_factory):
    [item] = await _seed(session_factory, 1, state=None)

    async def _ask() -> bool:
        async with session_factory() as s:
            _, queued = await rt.request_retrieval(s, item.info_item_id)
            await asyncio.sleep(0.2)
            await s.commit()
            return queued

    answers = await asyncio.wait_for(asyncio.gather(_ask(), _ask()), timeout=10)

    assert sorted(answers) == [False, True]
    assert await _count(session_factory, "queued") == 1
