"""``replication_commands`` records what started an occasion (archiver#653).

Two nullable columns, no default and no back-fill: a row written before the
migration keeps ``trigger`` NULL, which is how it reads as **unknown** rather
than as either manual or automatic. Expand-only (archiver#330 D3): the previous
release's ORM never names either column.
"""

import importlib.util
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text

_MIGRATION = next(
    (Path(__file__).parent.parent.parent / "alembic" / "versions").glob(
        "*_replication_commands_trigger.py"
    )
)
_CHECK = "ck_replication_commands_trigger"
_FK = "fk_replication_commands_requested_by"


def _load_migration():
    spec = importlib.util.spec_from_file_location("_replication_commands_trigger", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run(test_engine, step: str) -> None:
    module = _load_migration()

    def _apply(sync_conn):
        context = MigrationContext.configure(sync_conn)
        with Operations.context(context):
            getattr(module, step)()

    async with test_engine.begin() as conn:
        await conn.run_sync(_apply)


async def _columns(test_engine) -> dict[str, tuple[str, str | None]]:
    """``{name: (is_nullable, column_default)}`` for the two #653 columns."""
    async with test_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT column_name, is_nullable, column_default"
                " FROM information_schema.columns"
                " WHERE table_schema = 'information' AND table_name = 'replication_commands'"
                "   AND column_name IN ('trigger', 'requested_by')"
            )
        )
        return {name: (nullable, default) for name, nullable, default in rows}


async def _constraints(test_engine) -> dict[str, str]:
    async with test_engine.connect() as conn:
        rows = await conn.execute(
            text(
                "SELECT conname, pg_get_constraintdef(oid) FROM pg_constraint"
                " WHERE conrelid = 'information.replication_commands'::regclass"
                "   AND conname IN (:check, :fk)"
            ),
            {"check": _CHECK, "fk": _FK},
        )
        return dict(rows.all())


@pytest.mark.asyncio
async def test_head_has_both_columns_nullable_with_no_default(test_engine):
    """No default: a default would stamp a value on rows that never had one."""
    assert await _columns(test_engine) == {"trigger": ("YES", None), "requested_by": ("YES", None)}


@pytest.mark.asyncio
async def test_head_enforces_the_vocabulary_and_the_user_fk(test_engine):
    constraints = await _constraints(test_engine)
    assert "'revision'" in constraints[_CHECK] and "'manual'" in constraints[_CHECK]
    assert "REFERENCES information.app_users(id) ON DELETE SET NULL" in constraints[_FK]


@pytest.mark.asyncio
async def test_downgrade_drops_both_and_upgrade_restores_them(test_engine):
    await _run(test_engine, "downgrade")
    try:
        assert await _columns(test_engine) == {}
        assert await _constraints(test_engine) == {}
    finally:
        await _run(test_engine, "upgrade")
    assert set(await _columns(test_engine)) == {"trigger", "requested_by"}
    assert set(await _constraints(test_engine)) == {_CHECK, _FK}
