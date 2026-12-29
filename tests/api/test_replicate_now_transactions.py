"""``POST …/replicate`` commits what it answers, and queues a retry (archiver#748).

On real connections. The ``client`` fixture hands every request the test's own session,
where a row reads back whether or not the route committed it, and no lock ever waits.
"""

import asyncio
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.services.replication_issuance import lock_assignment

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("clean")]

HEADERS = {"X-API-Key": "test-secret-key"}
_TRUNCATE = text(
    "TRUNCATE TABLE information.info_items, information.info_sources, information.rep_specs, "
    "information.changes_outbox CASCADE"
)


@pytest.fixture
def connect(test_engine) -> async_sessionmaker:
    """Sessions on their own connections: each sees only what others committed."""
    return async_sessionmaker(test_engine, expire_on_commit=False)


@pytest.fixture
async def clean(test_engine):
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)
    yield
    async with test_engine.begin() as conn:
        await conn.execute(_TRUNCATE)


async def _assignment(connect, *, blob: str | None = "gs://temp/a.bin") -> InfoItemRepSpec:
    async with connect() as s:
        source = InfoSource(url="https://a.example/roster", source_specs=[])
        item = InfoItem(name="wire probe", rep_fields={})
        spec = RepSpec(
            provider="gcs",
            name="wire probe",
            schema_version=1,
            document={
                "provider": "gcs",
                "credentials_alias": "gcs-publication",
                "path_template": "a/{source_revision.id}.html",
            },
        )
        s.add_all([source, item, spec])
        await s.flush()
        row = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
        s.add_all(
            [
                row,
                InfoItemSource(
                    info_item_id=item.info_item_id, info_source_id=source.info_source_id
                ),
                SourceRevision(
                    info_source_id=source.info_source_id,
                    content_fingerprint="sha256:" + "a" * 64,
                    captured_at=datetime.now(UTC),
                    content_cache_uri=blob,
                ),
            ]
        )
        await s.commit()
        return row


def _replicate(app, row: InfoItemRepSpec):
    return app.post(
        f"/api/v1/info-items/{row.info_item_id}/rep-spec-assignments/{row.id}/replicate",
        headers=HEADERS,
    )


async def _committed(connect) -> tuple[list[tuple[str, str]], list[str]]:
    """Every command's id and state, and the id of each one on the outbox."""
    async with connect() as s:
        commands = await s.execute(select(ReplicationCommand.command_id, ReplicationCommand.state))
        sent = await s.scalars(
            select(ChangesOutboxRow.payload["command_id"].astext).where(
                ChangesOutboxRow.topic == "content.replicate"
            )
        )
        return [tuple(c) for c in commands], list(sent)


async def test_a_202_names_a_command_already_committed(unshared_app, connect):
    row = await _assignment(connect)

    resp = await _replicate(unshared_app, row)

    assert resp.status_code == 202
    command_id = resp.json()["command_id"]
    assert await _committed(connect) == ([(command_id, "requested")], [command_id])


async def test_a_recorded_refusal_outlives_its_422(unshared_app, connect):
    row = await _assignment(connect, blob=None)

    resp = await _replicate(unshared_app, row)

    assert resp.status_code == 422
    command_id = resp.json()["detail"]["data"]["command_id"]
    assert await _committed(connect) == ([(command_id, "skipped")], [])


async def test_two_requests_at_once_issue_one_command(unshared_app, connect):
    row = await _assignment(connect)
    async with connect() as holder:
        assert await lock_assignment(holder, row.info_item_id, row.id) is not None
        asks = [asyncio.create_task(_replicate(unshared_app, row)) for _ in range(2)]
        done, _ = await asyncio.wait(asks, timeout=0.5)
        assert not done, "a request didn't wait for the assignment's lock"
        await holder.rollback()
    answers = await asyncio.wait_for(asyncio.gather(*asks), timeout=10)

    assert sorted(a.status_code for a in answers) == [200, 202]
    [command_id] = {a.json()["command_id"] for a in answers}
    assert await _committed(connect) == ([(command_id, "requested")], [command_id])
