"""Check now waits for an archive or a host pause, then sees it (archiver#714 slice D).

Archiver alone refuses a check of an archived item or a suspended host: Watcher
sees both as an unwatched item, which it checks. ``request_check`` reads them under
the item's lock, which both writes take first. Real rows, two sessions.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import delete, func, select, text

from src.core.models import Domain, InfoItem, InfoItemSource, InfoSource, WatchCheckCommand
from src.core.services.domain_policy import update_domain
from src.core.services.info_item_lifecycle import archive_info_item
from src.core.services.watch_check import ENABLED_ENV, CheckStopped, request_check

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("clean")]

HOST = "check-lock.example"
SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
_TRUNCATE = text(
    "TRUNCATE TABLE information.info_items, information.info_sources, "
    "information.changes_outbox CASCADE"
)
_DROP_HOST = delete(Domain).where(Domain.name == HOST)


@pytest.fixture
async def clean(test_engine):
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)
        await conn.execute(_DROP_HOST)
    yield
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)
        await conn.execute(_DROP_HOST)


async def _archive(session, info_item_id) -> None:
    await archive_info_item(session, info_item_id)


async def _pause_host(session, info_item_id) -> None:
    await update_domain(session, HOST, {"is_active": False}, create=False)


@pytest.mark.parametrize(
    ("stop", "expected"), [(_archive, (True, None)), (_pause_host, (False, HOST))]
)
async def test_a_check_waits_for_an_uncommitted_stop_and_is_refused(
    session_factory, stop, expected
):
    async with session_factory() as s:
        item = InfoItem(name="check lock probe")
        source = InfoSource(url=f"https://{HOST}/a", domain_name=HOST, source_specs=[SPEC])
        s.add_all([Domain(name=HOST), item, source])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        await s.commit()

    async with session_factory() as stopper, session_factory() as clicker:
        await stop(stopper, item.info_item_id)
        click = asyncio.create_task(
            request_check(clicker, item.info_item_id, requested_by=None, environ={ENABLED_ENV: "1"})
        )
        done, _ = await asyncio.wait({click}, timeout=0.5)
        assert not done, "the check did not wait for the item's lock"

        await stopper.commit()
        with pytest.raises(CheckStopped) as caught:
            await asyncio.wait_for(click, timeout=5)
        await clicker.rollback()

    assert (caught.value.archived, caught.value.suspended_by) == expected
    async with session_factory() as s:
        assert await s.scalar(select(func.count()).select_from(WatchCheckCommand)) == 0
