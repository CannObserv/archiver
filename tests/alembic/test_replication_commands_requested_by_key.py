"""``replication_commands.requested_by_key``: the API key that asked (archiver#748).

One nullable column, no default and no back-fill: NULL is a dashboard click, an
automatic occasion, or a row from before the migration. Expand-only (archiver#330
D3): the previous release's ORM never names it.
"""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

_MIGRATION = next(
    (Path(__file__).parent.parent.parent / "alembic" / "versions").glob(
        "*_replication_commands_requested_by_key.py"
    )
)
_FK = "fk_replication_commands_requested_by_key"


async def _run(test_engine, step: str) -> None:
    spec = importlib.util.spec_from_file_location("_requested_by_key", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)

    def _apply(sync_conn):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(module, step)()

    async with test_engine.begin() as conn:
        await conn.run_sync(_apply)


async def _column(test_engine) -> tuple[str, str | None] | None:
    async with test_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT is_nullable, column_default FROM information_schema.columns"
                " WHERE table_schema = 'information' AND table_name = 'replication_commands'"
                "   AND column_name = 'requested_by_key'"
            )
        )
        row = rows.one_or_none()
        return None if row is None else tuple(row)


async def _foreign_key(test_engine) -> str | None:
    async with test_engine.connect() as conn:
        return await conn.scalar(
            text(
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conrelid = 'information.replication_commands'::regclass AND conname = :fk"
            ),
            {"fk": _FK},
        )


@pytest.mark.asyncio
async def test_head_has_the_column_nullable_with_no_default(test_engine):
    assert await _column(test_engine) == ("YES", None)


@pytest.mark.asyncio
async def test_deleting_a_key_keeps_the_command(test_engine):
    assert "REFERENCES information.api_keys(id) ON DELETE SET NULL" in await _foreign_key(
        test_engine
    )


@pytest.mark.asyncio
async def test_downgrade_drops_it_and_upgrade_restores_it(test_engine):
    await _run(test_engine, "downgrade")
    try:
        assert await _column(test_engine) is None
        assert await _foreign_key(test_engine) is None
    finally:
        await _run(test_engine, "upgrade")
    assert await _column(test_engine) == ("YES", None)
    assert await _foreign_key(test_engine) is not None
