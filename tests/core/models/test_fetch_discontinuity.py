"""FetchDiscontinuityRow column contracts (archiver#567 D1)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError

from src.core.models import ApiKey, AppUser, FetchDiscontinuityRow, InfoSource

T0 = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)


async def _source(session) -> InfoSource:
    source = InfoSource(url="https://example.test/567", source_specs=[])
    session.add(source)
    await session.flush()
    return source


def _row(source: InfoSource, **overrides) -> FetchDiscontinuityRow:
    values = {
        "info_source_id": source.info_source_id,
        "field": "render",
        "before_value": "http",
        "after_value": "browser",
        "surface": "dashboard",
    }
    return FetchDiscontinuityRow(**(values | overrides))


@pytest.mark.asyncio
async def test_a_row_records_what_moved_and_who_moved_it(session):
    source = await _source(session)
    user = AppUser(external_id="ext-567", email="op@example.com")
    session.add(user)
    await session.flush()
    key = ApiKey(user_id=user.id, label="567", key_prefix="co_567ab", key_hash="h" * 64)
    session.add(key)
    await session.flush()
    row = _row(source, surface="api", changed_by=user.id, changed_by_key=key.id)
    session.add(row)
    await session.flush()

    assert row.fetch_discontinuity_id is not None
    assert row.changed_at is not None  # the server default, returned with the insert
    assert (row.field, row.before_value, row.after_value) == ("render", "http", "browser")
    assert (row.changed_by, row.changed_by_key, row.domain_name) == (user.id, key.id, None)


@pytest.mark.asyncio
async def test_changed_at_defaults_to_the_transactions_start(session):
    source = await _source(session)
    row = _row(source)
    session.add(row)
    await session.flush()

    started = (await session.execute(text("SELECT now()"))).scalar_one()
    assert row.changed_at == started


@pytest.mark.asyncio
async def test_a_user_agent_row_may_name_watchers_pin_as_null(session):
    source = await _source(session)
    session.add(
        _row(
            source,
            field="user_agent",
            before_value=None,
            after_value="ExampleBot/1.0",
            domain_name="example.test",
        )
    )
    await session.flush()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("overrides", "constraint"),
    [
        ({"field": "timeout"}, "ck_fetch_discontinuities_field"),
        ({"surface": "cli"}, "ck_fetch_discontinuities_surface"),
        ({"before_value": None}, "ck_fetch_discontinuities_render_values"),
        ({"after_value": "lynx"}, "ck_fetch_discontinuities_render_values"),
        ({"after_value": "http"}, "ck_fetch_discontinuities_moved"),
        (
            {"field": "user_agent", "before_value": None, "after_value": None},
            "ck_fetch_discontinuities_moved",
        ),
    ],
)
async def test_the_checks_refuse_a_row_that_records_nothing_or_nonsense(
    session, overrides, constraint
):
    source = await _source(session)
    session.add(_row(source, **overrides))
    with pytest.raises(IntegrityError, match=constraint):
        await session.flush()


@pytest.mark.asyncio
async def test_deleting_the_user_keeps_the_row_and_nulls_the_actor(session):
    source = await _source(session)
    user = AppUser(external_id="ext-567-gone", email="gone@example.com")
    session.add(user)
    await session.flush()
    row = _row(source, changed_by=user.id)
    session.add(row)
    await session.commit()

    await session.execute(delete(AppUser).where(AppUser.id == user.id))
    await session.commit()

    kept = await session.get(
        FetchDiscontinuityRow, row.fetch_discontinuity_id, populate_existing=True
    )
    assert kept is not None
    assert kept.changed_by is None
    assert kept.surface == "dashboard"


@pytest.mark.asyncio
async def test_deleting_the_source_deletes_its_rows(session):
    source = await _source(session)
    row = _row(source)
    session.add(row)
    await session.commit()

    await session.execute(
        delete(InfoSource).where(InfoSource.info_source_id == source.info_source_id)
    )
    await session.commit()

    left = await session.execute(
        select(FetchDiscontinuityRow).where(
            FetchDiscontinuityRow.fetch_discontinuity_id == row.fetch_discontinuity_id
        )
    )
    assert left.scalar_one_or_none() is None


@pytest.mark.parametrize(
    ("field", "before", "after", "summary"),
    [
        ("render", "http", "browser", "render http → browser"),
        ("render", "browser", "http", "render browser → http"),
        ("user_agent", None, "Bot/1", "user agent Watcher's default → Bot/1"),
        ("user_agent", "Bot/1", None, "user agent Bot/1 → Watcher's default"),
    ],
)
def test_the_summary_names_what_moved(field, before, after, summary):
    row = FetchDiscontinuityRow(field=field, before_value=before, after_value=after)
    assert row.summary == summary
