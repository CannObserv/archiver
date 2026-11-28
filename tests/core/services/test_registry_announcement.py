"""The ``info.registry`` announcement service (archiver#141).

One function behind every emit site. Sixteen hand-built payloads across the API
and dashboard would drift; one builder cannot. The service owns the atomic
generation bump, the joined read of announced state, and the
``changes_outbox`` row — callers get one line, inside their own transaction.

The live/revoked/skip rule:

- active primary binding present → **live** announcement
- no active binding, previously announced → **revoked** (the item is
  unannounceable, and skipping would leave the consumer fetching the old URL
  forever — the exact drift bug this channel removes)
- no active binding, never announced → **skip** (the consumer has never heard
  of the key; a tombstone for it would only grow every consumer's tombstone
  table)
"""

import asyncio
from datetime import UTC, date, datetime

import pytest
from co_core.pure.adapters.bus.envelope import payload_from_dict, to_wire
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import async_sessionmaker
from ulid import ULID

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    RevokedInfoItem,
    TemporalProfile,
)
from src.core.models.domain import Domain
from src.core.services.registry_announcement import (
    INFO_REGISTRY_TOPIC,
    announce_for_info_source,
    announce_info_item,
    announce_info_item_revoked,
    announce_policy_change,
    announce_policy_changes,
    announceable_specs_clause,
    domain_suspended,
    is_announceable,
    resolved_active,
    source_is_announceable,
)

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "css", "selector": "body"}}]


async def _make_item(session, *, name: str = "Item", bound: bool = True) -> InfoItem:
    item = InfoItem(name=name)
    session.add(item)
    await session.flush()
    if bound:
        source = InfoSource(url="https://example.test/doc", source_specs=_SPECS)
        session.add(source)
        await session.flush()
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
        await session.flush()
    return item


async def _outbox_rows(session) -> list[ChangesOutboxRow]:
    result = await session.execute(
        select(ChangesOutboxRow).where(ChangesOutboxRow.topic == INFO_REGISTRY_TOPIC)
    )
    return list(result.scalars())


@pytest.mark.asyncio
async def test_live_announcement_carries_the_joined_state(session):
    item = await _make_item(session)

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    payload = row.payload
    assert payload["event_type"] == "registry_announcement"
    assert payload["info_item_id"] == str(item.info_item_id)
    assert payload["generation"] == 1
    assert payload["url"] == "https://example.test/doc"
    assert payload["source_specs"] == _SPECS
    assert payload["watch_spec"] == {"schema_version": 1}
    assert payload["active"] is None  # column NULL = the registry has no opinion yet
    assert payload["render"] is None  # http: today's frame, byte for byte (archiver#379)
    assert payload["revoked"] is False


@pytest.mark.asyncio
async def test_a_browser_source_announces_its_render_beside_the_specs(session):
    """archiver#379: ``render`` sits at the top level, never inside ``source_specs``
    (co-core: ``spec_fingerprint`` hashes each spec dict whole)."""
    item = await _make_item(session)
    source = (await session.execute(select(InfoSource))).scalars().one()
    source.render = "browser"
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["render"] == "browser"
    assert row.payload["source_specs"] == _SPECS
    assert payload_from_dict(row.payload).render == "browser"


@pytest.mark.asyncio
async def test_payload_round_trips_the_co_core_contract(session):
    """The outbox build phase dead-letters an unvalidatable payload on the FIRST
    attempt — so what the service writes must be exactly what co-core accepts."""
    item = await _make_item(session)

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    wire = to_wire(payload_from_dict(row.payload))
    assert wire["key"].startswith(f"{item.info_item_id}:")


@pytest.mark.asyncio
async def test_generation_increments_per_announcement(session):
    item = await _make_item(session)

    await announce_info_item(session, item.info_item_id)
    await announce_info_item(session, item.info_item_id)

    rows = await _outbox_rows(session)
    assert sorted(r.payload["generation"] for r in rows) == [1, 2]


@pytest.mark.asyncio
async def test_watch_state_is_projected_from_the_columns(session):
    item = await _make_item(session)
    item.watch_spec = {"schema_version": 1, "interval": "6h"}
    item.watch_active = False
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["watch_spec"] == {"schema_version": 1, "interval": "6h"}
    assert row.payload["active"] is False


@pytest.mark.asyncio
async def test_never_announced_sourceless_item_emits_nothing(session):
    """A bare POST /info-items has no announced state — the key does not exist
    for any consumer, so there is nothing to announce and nothing to revoke."""
    item = await _make_item(session, bound=False)

    await announce_info_item(session, item.info_item_id)

    assert await _outbox_rows(session) == []


@pytest.mark.asyncio
async def test_previously_announced_item_losing_its_binding_emits_revoked(session):
    """Binding deactivation without a replacement announces revoked. Skipping
    would leave the consumer fetching the old URL forever; a later re-binding
    announces live at a higher generation and the consumer resurrects the key."""
    item = await _make_item(session)
    await announce_info_item(session, item.info_item_id)  # gen 1, live

    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    rows = sorted(await _outbox_rows(session), key=lambda r: r.payload["generation"])
    assert rows[1].payload["revoked"] is True
    assert rows[1].payload["generation"] == 2
    # Tombstones are minimal — no hydrated state (cannobserv#324's ruling).
    assert rows[1].payload.get("url") is None
    assert rows[1].payload.get("source_specs") is None
    # And it still round-trips the contract.
    payload_from_dict(rows[1].payload)


@pytest.mark.asyncio
async def test_bound_source_with_empty_specs_is_not_announceable_live(session):
    """co-core refuses a live announcement with empty source_specs — "nothing to
    reconcile against". An item bound to a spec-less source is therefore
    unannounceable-as-live and follows the same rule as an unbound one: skip if
    never announced, revoke if previously announced. The spec edit that later
    fills the list fans out and announces live at a higher generation."""
    item = InfoItem(name="specless")
    source = InfoSource(url="https://example.test/specless", source_specs=[])
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()

    await announce_info_item(session, item.info_item_id)
    assert await _outbox_rows(session) == []  # never announced → skip, no bump

    source.source_specs = _SPECS
    await session.flush()
    await announce_info_item(session, item.info_item_id)  # live, gen 1

    source.source_specs = []
    await session.flush()
    await announce_info_item(session, item.info_item_id)  # revoked, gen 2

    rows = sorted(await _outbox_rows(session), key=lambda r: r.payload["generation"])
    assert [r.payload["revoked"] for r in rows] == [False, True]
    assert [r.payload["generation"] for r in rows] == [1, 2]
    for r in rows:
        payload_from_dict(r.payload)


async def _generation(session, item_id) -> int:
    return (
        await session.execute(
            select(InfoItem.announcement_generation).where(InfoItem.info_item_id == item_id)
        )
    ).scalar_one()


@pytest.mark.asyncio
async def test_never_announced_item_stays_at_generation_zero(session):
    """Generation 0 is the only "never announced" signal (archiver#167).

    The skip used to be keyed on the bump *returning* 1, but every call bumped
    first - so the second mutation of a bare item (a create, then a
    ``PUT /watch-spec``) reached gen 2 and tombstoned a key no consumer had
    ever held. The snapshot's ``announcement_generation > 0`` guard then kept
    tombstoning it in every full set, forever. Not bumping away from 0 while
    unannounceable makes ``> 0`` mean "was announced" everywhere.
    """
    item = await _make_item(session, bound=False)

    await announce_info_item(session, item.info_item_id)
    await announce_info_item(session, item.info_item_id)

    assert await _outbox_rows(session) == []
    assert await _generation(session, item.info_item_id) == 0


@pytest.mark.asyncio
async def test_policy_change_on_an_announceable_item_announces_live(session):
    item = await _make_item(session)
    item.watch_active = False
    await session.flush()

    assert await announce_policy_change(session, item.info_item_id) is True

    (row,) = await _outbox_rows(session)
    assert row.payload["revoked"] is False
    assert row.payload["active"] is False
    assert row.payload["generation"] == 1


@pytest.mark.asyncio
async def test_policy_change_on_a_revoked_item_emits_nothing(session):
    """The stale-tab case (archiver#167): the item was live, its binding was
    deactivated (tombstone at gen 2), and a policy write arrives after.

    Policy cannot change announceability, so the key's announced state is
    unchanged - still revoked. A second tombstone would only burn a generation
    and put churn on the wire. The next binding announces live with whatever
    policy was written meanwhile.
    """
    item = await _make_item(session)
    await announce_info_item(session, item.info_item_id)  # gen 1, live
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    await announce_info_item(session, item.info_item_id)  # gen 2, revoked

    item.watch_active = False
    await session.flush()
    assert await announce_policy_change(session, item.info_item_id) is False

    assert len(await _outbox_rows(session)) == 2
    assert await _generation(session, item.info_item_id) == 2


@pytest.mark.asyncio
async def test_policy_change_on_a_never_announced_item_emits_nothing(session):
    item = await _make_item(session, bound=False)

    assert await announce_policy_change(session, item.info_item_id) is False

    assert await _outbox_rows(session) == []
    assert await _generation(session, item.info_item_id) == 0


@pytest.mark.asyncio
async def test_policy_change_on_a_missing_item_is_a_silent_no_op(session):
    assert await announce_policy_change(session, ULID()) is False
    assert await _outbox_rows(session) == []


async def _revoked_item(session) -> InfoItem:
    """An item announced live (gen 1), then unbound: tombstoned at gen 2."""
    item = await _make_item(session)
    await announce_info_item(session, item.info_item_id)
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    await announce_info_item(session, item.info_item_id)
    return item


async def _bind_new_source(session, item: InfoItem, *, specs: list) -> InfoSource:
    source = InfoSource(url=f"https://example.test/{ULID()}", source_specs=specs)
    session.add(source)
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    return source


@pytest.mark.asyncio
async def test_binding_mutation_on_an_already_revoked_item_emits_nothing(session):
    """archiver#293: binding a spec-less source leaves a revoked item revoked.

    The key's announced state is unchanged, so a second tombstone would only
    burn a generation - the same churn #167 removed for policy writes, reached
    through the binding path. The snapshot keeps republishing the tombstone.
    """
    item = await _revoked_item(session)

    await _bind_new_source(session, item, specs=[])
    await announce_info_item(session, item.info_item_id)

    assert len(await _outbox_rows(session)) == 2
    assert await _generation(session, item.info_item_id) == 2


@pytest.mark.asyncio
async def test_a_live_announcement_rearms_the_tombstone(session):
    """The skip keys on the *last announcement's kind*, not on history.

    Revoked, skipped, then bound live (gen 3): the key is live again, so losing
    the binding once more is a real transition and owes a tombstone (gen 4).
    """
    item = await _revoked_item(session)
    await _bind_new_source(session, item, specs=[])
    await announce_info_item(session, item.info_item_id)  # skipped

    live_binding = (
        await session.execute(
            select(InfoItemSource).where(
                InfoItemSource.info_item_id == item.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalar_one()
    live_binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    await _bind_new_source(session, item, specs=_SPECS)
    await announce_info_item(session, item.info_item_id)  # live, gen 3

    (binding,) = (
        await session.execute(
            select(InfoItemSource).where(
                InfoItemSource.info_item_id == item.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalars()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    await announce_info_item(session, item.info_item_id)  # revoked, gen 4

    rows = sorted(await _outbox_rows(session), key=lambda r: r.payload["generation"])
    assert [r.payload["generation"] for r in rows] == [1, 2, 3, 4]
    assert [r.payload["revoked"] for r in rows] == [False, True, False, True]


@pytest.mark.asyncio
async def test_fan_out_over_already_revoked_items_emits_nothing(session):
    """archiver#293's multiplying path: re-saving empty specs on a spec-less
    source used to tombstone every revoked item it backs, once per save."""
    first = await _revoked_item(session)
    second = await _revoked_item(session)
    specless = InfoSource(url="https://example.test/shared-specless", source_specs=[])
    session.add(specless)
    await session.flush()
    for item in (first, second):
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=specless.info_source_id)
        )
    await session.flush()

    assert await announce_for_info_source(session, specless.info_source_id) == 0

    assert len(await _outbox_rows(session)) == 4
    assert await _generation(session, first.info_item_id) == 2
    assert await _generation(session, second.info_item_id) == 2


@pytest.mark.asyncio
async def test_is_announceable_follows_the_active_binding_and_its_specs(session):
    bound = await _make_item(session, name="bound")
    unbound = await _make_item(session, name="unbound", bound=False)
    specless = InfoItem(name="specless")
    empty = InfoSource(url="https://example.test/empty", source_specs=[])
    session.add_all([specless, empty])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=specless.info_item_id, info_source_id=empty.info_source_id)
    )
    await session.flush()

    assert await is_announceable(session, bound.info_item_id) is True
    assert await is_announceable(session, unbound.info_item_id) is False
    assert await is_announceable(session, specless.info_item_id) is False
    assert await is_announceable(session, ULID()) is False

    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == bound.info_item_id)
        )
    ).scalar_one()
    binding.deactivated_at = datetime.now(UTC)
    await session.flush()
    assert await is_announceable(session, bound.info_item_id) is False


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "specs",
    [_SPECS, [], {}, {"extraction": "not a list"}, "a string", 0, None],
    # `None` is JSON `null`, not SQL NULL: the ORM's JSONB stores it as 'null',
    # which is how a NOT NULL column still admits it, and `jsonb_typeof` answers
    # 'null' rather than NULL - a different SQL branch from every other case.
    ids=["non-empty-list", "empty-list", "empty-object", "object", "string", "number", "json-null"],
)
async def test_python_and_sql_predicates_agree(session, specs):
    """One rule, two forms (archiver#167): the Python check the announce
    service and the full set apply to a loaded source, and the SQL expression
    the panel aggregates over. Three hand copies had already drifted - the
    panel refused a non-array ``source_specs`` while the service only asked for
    truthiness. The non-list cases are unreachable through the app (both write
    paths validate a list); they pin where a hand-edited row lands."""
    source = InfoSource(url="https://example.test/parity", source_specs=specs)
    session.add(source)
    await session.flush()

    in_sql = (
        await session.execute(
            select(announceable_specs_clause()).where(
                InfoSource.info_source_id == source.info_source_id
            )
        )
    ).scalar_one()

    assert in_sql is source_is_announceable(source)
    assert in_sql is (specs == _SPECS)


@pytest.mark.asyncio
async def test_missing_item_is_a_silent_no_op(session):
    await announce_info_item(session, ULID())
    assert await _outbox_rows(session) == []


@pytest.mark.asyncio
async def test_fan_out_announces_every_item_actively_bound_to_the_source(session):
    """info_item_sources has no uniqueness on info_source_id — one InfoSource can
    be the active primary for several InfoItems. A spec edit is one mutation and
    N announcements, each with its own item's bumped generation."""
    source = InfoSource(url="https://example.test/shared", source_specs=_SPECS)
    session.add(source)
    await session.flush()

    items = []
    for name in ("a", "b"):
        item = InfoItem(name=name)
        session.add(item)
        await session.flush()
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
        items.append(item)
    # A deactivated binding to the same source must NOT announce.
    stale_item = InfoItem(name="stale")
    session.add(stale_item)
    await session.flush()
    session.add(
        InfoItemSource(
            info_item_id=stale_item.info_item_id,
            info_source_id=source.info_source_id,
            deactivated_at=datetime.now(UTC),
        )
    )
    await session.flush()

    count = await announce_for_info_source(session, source.info_source_id)

    assert count == 2
    rows = await _outbox_rows(session)
    announced = {r.payload["info_item_id"] for r in rows}
    assert announced == {str(i.info_item_id) for i in items}
    assert all(r.payload["generation"] == 1 for r in rows)


async def _fan_out_statements(session, test_engine, *, items: int) -> int:
    """Statements ``announce_for_info_source`` issues over ``items`` bound items."""
    source = InfoSource(url=f"https://example.test/{ULID()}", source_specs=_SPECS)
    session.add(source)
    await session.flush()
    for n in range(items):
        item = InfoItem(name=f"fan-{n}")
        session.add(item)
        await session.flush()
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
    await session.flush()

    statements = 0

    def _count(*_args) -> None:
        nonlocal statements
        statements += 1

    event.listen(test_engine.sync_engine, "before_cursor_execute", _count)
    try:
        assert await announce_for_info_source(session, source.info_source_id) == items
    finally:
        event.remove(test_engine.sync_engine, "before_cursor_execute", _count)
    return statements


@pytest.mark.asyncio
async def test_fan_out_round_trips_do_not_grow_with_the_item_count(session, test_engine):
    """One spec edit on a source backing O(10^3) items was ~4k sequential
    round-trips inside one transaction (CR round 3, #14). The batch form locks,
    reads, bumps and hydrates the whole set in a fixed number of statements."""
    one = await _fan_out_statements(session, test_engine, items=1)
    many = await _fan_out_statements(session, test_engine, items=5)

    assert many == one


@pytest.mark.asyncio
async def test_fan_out_judges_each_item_on_its_own_announced_state(session):
    """One pass, three outcomes. A spec edit that empties the source's list
    tombstones the item that was live on it, and skips both the item already
    revoked and the item never announced."""
    source = InfoSource(url="https://example.test/mixed", source_specs=_SPECS)
    session.add(source)
    await session.flush()
    was_live = InfoItem(name="was-live")
    never = InfoItem(name="never")
    session.add_all([was_live, never])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=was_live.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    await announce_info_item(session, was_live.info_item_id)  # live, gen 1
    revoked = await _revoked_item(session)  # gen 2, tombstone

    source.source_specs = []
    for item in (revoked, never):
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
    await session.flush()
    rows_before = len(await _outbox_rows(session))

    assert await announce_for_info_source(session, source.info_source_id) == 1

    rows = await _outbox_rows(session)
    assert len(rows) == rows_before + 1
    (tombstone,) = [
        r
        for r in rows
        if r.payload["info_item_id"] == str(was_live.info_item_id) and r.payload["revoked"]
    ]
    assert tombstone.payload["generation"] == 2
    assert await _generation(session, was_live.info_item_id) == 2
    assert await _generation(session, revoked.info_item_id) == 2
    assert await _generation(session, never.info_item_id) == 0


@pytest.mark.asyncio
async def test_rollback_rolls_back_announcement_and_generation(session):
    """The whole point of the outbox: the announcement shares the mutation's
    transaction, so a rolled-back mutation leaves no orphaned announcement and
    no burned generation."""
    item = await _make_item(session)
    # session.rollback() below expires every instance regardless of
    # expire_on_commit, so reading item.info_item_id afterwards would lazy-load
    # in a sync context (MissingGreenlet). Capture it while it is loaded.
    item_id = item.info_item_id
    await announce_info_item(session, item_id)
    await session.commit()

    await announce_info_item(session, item_id)  # would be gen 2
    assert len(await _outbox_rows(session)) == 2
    await session.rollback()

    assert len(await _outbox_rows(session)) == 1
    gen = (
        await session.execute(
            select(InfoItem.announcement_generation).where(InfoItem.info_item_id == item_id)
        )
    ).scalar_one()
    assert gen == 1


@pytest.mark.asyncio
async def test_revoked_flow_records_the_tombstone_and_emits(session):
    """The DELETE route's flow: bump, record RevokedInfoItem, emit — all before
    the row itself is deleted, all in the deletion's transaction. The table is
    what the snapshot's full-set tombstone republish reads after the item row
    is gone."""
    item = await _make_item(session)
    await announce_info_item(session, item.info_item_id)  # gen 1

    await announce_info_item_revoked(session, item)
    await session.delete(item)
    await session.flush()

    revoked = (
        await session.execute(
            select(RevokedInfoItem).where(RevokedInfoItem.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    assert revoked.generation == 2

    rows = sorted(await _outbox_rows(session), key=lambda r: r.payload["generation"])
    assert rows[1].payload["revoked"] is True
    assert rows[1].payload["generation"] == 2
    payload_from_dict(rows[1].payload)


@pytest.mark.asyncio
async def test_revoked_flow_on_a_never_announced_item_still_tombstones(session):
    """Deletion differs from unbinding: the row is about to be GONE, so there is
    no later mutation that could ever announce this key. Emitting even for a
    never-announced item costs one message; skipping risks a consumer that
    learned the key out of band keeping it forever."""
    item = await _make_item(session, bound=False)

    await announce_info_item_revoked(session, item)

    (row,) = await _outbox_rows(session)
    assert row.payload["revoked"] is True
    assert row.payload["generation"] == 1


@pytest.mark.asyncio
async def test_concurrent_bumps_yield_distinct_generations(test_engine, committed_rows):
    """The bump is an atomic ``UPDATE … RETURNING``, never read-modify-write.

    Two overlapping transactions announcing one item must produce generations
    N+1 and N+2 — the read-modify-write implementation both read N, both write
    N+1, and every consumer discards the second announcement as a duplicate.
    Real connections and real commits: row-lock behaviour is only observable
    across independent transactions (hence ``committed_rows``, not the
    SAVEPOINT ``session`` fixture).
    """
    factory = async_sessionmaker(test_engine, expire_on_commit=False)

    async with factory() as setup:
        item = InfoItem(name="concurrent")
        source = InfoSource(url="https://example.test/concurrent", source_specs=_SPECS)
        setup.add_all([item, source])
        await setup.flush()
        binding = InfoItemSource(
            info_item_id=item.info_item_id, info_source_id=source.info_source_id
        )
        setup.add(binding)
        await setup.commit()
        item_id = item.info_item_id
        committed_rows.append((InfoItemSource, binding.id))
        committed_rows.append((InfoSource, source.info_source_id))
        committed_rows.append((InfoItem, item_id))

    generations: list[int] = []

    async def _announce_and_commit() -> None:
        async with factory() as s:
            await announce_info_item(s, item_id)
            await s.commit()

    await asyncio.gather(_announce_and_commit(), _announce_and_commit())

    async with factory() as check:
        payloads = (
            (
                await check.execute(
                    select(ChangesOutboxRow).where(
                        ChangesOutboxRow.topic == INFO_REGISTRY_TOPIC,
                    )
                )
            )
            .scalars()
            .all()
        )
        mine = [r for r in payloads if r.payload["info_item_id"] == str(item_id)]
        generations = sorted(r.payload["generation"] for r in mine)
        for r in mine:
            committed_rows.append((ChangesOutboxRow, r.id))

    assert generations == [1, 2]


# --- Domain suspension (archiver#360) ----------------------------------------
#
# A suspended host (inactive or archived Domain) resolves ``active=false`` on
# every item announced on it. ``NULL`` survives an active host: "no opinion yet"
# is not "active".


async def _make_item_on_host(
    session, host: str, *, watch_active: bool | None = True, domain: Domain | None = None
) -> InfoItem:
    if domain is not None:
        session.add(domain)
    item = InfoItem(name=f"on {host}", watch_active=watch_active)
    source = InfoSource(url=f"https://{host}/doc", source_specs=_SPECS, domain_name=host)
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()
    return item


@pytest.mark.parametrize(
    ("domain", "expected"),
    [
        (None, False),
        (Domain(name="h", is_active=True), False),
        (Domain(name="h", is_active=False), True),
        (Domain(name="h", is_active=True, archived_at=datetime(2026, 10, 24, tzinfo=UTC)), True),
        (Domain(name="h", is_active=False, archived_at=datetime(2026, 10, 24, tzinfo=UTC)), True),
    ],
)
def test_domain_suspended_is_inactive_or_archived_and_a_missing_row_is_not(domain, expected):
    assert domain_suspended(domain) is expected


@pytest.mark.parametrize(
    ("watch_active", "archived", "suspended", "expected"),
    [
        (True, False, False, True),
        (False, False, False, False),
        (None, False, False, None),
        (True, False, True, False),
        (False, False, True, False),
        (None, False, True, False),
        # archiver#361: an archived item is inactive whatever its own state,
        # and on either host.
        (True, True, False, False),
        (False, True, False, False),
        (None, True, False, False),
        (True, True, True, False),
    ],
)
def test_resolved_active_keeps_null_on_an_active_unarchived_item(
    watch_active, archived, suspended, expected
):
    assert resolved_active(watch_active, archived=archived, host_suspended=suspended) is expected


@pytest.mark.asyncio
@pytest.mark.parametrize("watch_active", [True, False, None])
async def test_an_archived_item_announces_inactive_and_keeps_its_own_state(session, watch_active):
    """archiver#361 D1: archive overrides ``watch_active`` on the wire and leaves
    the column alone, so restore returns the item to its own state."""
    item = await _make_item(session)
    item.watch_active = watch_active
    item.archived_at = datetime.now(UTC)
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["active"] is False
    assert item.watch_active is watch_active


@pytest.mark.asyncio
async def test_item_on_an_inactive_host_announces_inactive(session):
    item = await _make_item_on_host(
        session, "off.example.test", domain=Domain(name="off.example.test", is_active=False)
    )

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["active"] is False
    payload_from_dict(row.payload)


@pytest.mark.asyncio
async def test_item_on_an_archived_host_announces_inactive(session):
    item = await _make_item_on_host(
        session,
        "gone.example.test",
        domain=Domain(name="gone.example.test", archived_at=datetime.now(UTC)),
    )

    await announce_policy_change(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["active"] is False


@pytest.mark.asyncio
@pytest.mark.parametrize("watch_active", [True, None])
async def test_item_on_an_active_or_rowless_host_announces_its_own_state(session, watch_active):
    item = await _make_item_on_host(
        session,
        "on.example.test",
        watch_active=watch_active,
        domain=Domain(name="on.example.test"),
    )
    other = await _make_item_on_host(session, "norow.example.test", watch_active=watch_active)

    await announce_info_item(session, item.info_item_id)
    await announce_info_item(session, other.info_item_id)

    assert [r.payload["active"] for r in await _outbox_rows(session)] == [
        watch_active,
        watch_active,
    ]


@pytest.mark.asyncio
async def test_the_host_is_the_active_bindings_not_a_superseded_ones(session):
    """Which host counts: the source the item announces, not every source it had."""
    item = await _make_item_on_host(
        session, "old.example.test", domain=Domain(name="old.example.test", is_active=False)
    )
    old = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    old.deactivated_at = datetime.now(UTC)
    new_source = InfoSource(
        url="https://new.example.test/doc", source_specs=_SPECS, domain_name="new.example.test"
    )
    session.add(new_source)
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=new_source.info_source_id)
    )
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["active"] is True


@pytest.mark.asyncio
async def test_announce_policy_changes_counts_only_what_it_emitted(session):
    live = await _make_item_on_host(session, "count.example.test")
    unbound = await _make_item(session, name="unbound", bound=False)

    emitted = await announce_policy_changes(session, [live.info_item_id, unbound.info_item_id])

    assert emitted == 1


@pytest.mark.asyncio
async def test_an_announce_reads_the_domain_fresh_not_from_the_identity_map(
    test_engine, committed_rows
):
    """CR 1 (archiver#360): a Domain the session already loaded must be re-read.

    Every source-creation path loads the host's Domain first
    (``get_or_create_domain``). If the announce's share-locked read handed that
    object back unrefreshed, a suspension committed meanwhile would be ignored and
    the item announced active at a generation the snapshot can never correct.
    """
    host = "stale.example.test"
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as setup:
        domain = Domain(name=host)
        item = InfoItem(name="stale", watch_active=True)
        source = InfoSource(url=f"https://{host}/x", source_specs=_SPECS, domain_name=host)
        setup.add_all([domain, item, source])
        await setup.flush()
        binding = InfoItemSource(
            info_item_id=item.info_item_id, info_source_id=source.info_source_id
        )
        setup.add(binding)
        await setup.commit()
        committed_rows += [
            (Domain, domain.id),
            (InfoSource, source.info_source_id),
            (InfoItem, item.info_item_id),
            (InfoItemSource, binding.id),
        ]

    async with factory() as announcer:
        loaded = (await announcer.execute(select(Domain).where(Domain.name == host))).scalar_one()
        assert loaded.is_active is True
        async with factory() as operator:
            (
                await operator.execute(select(Domain).where(Domain.name == host))
            ).scalar_one().is_active = False
            await operator.commit()

        await announce_info_item(announcer, item.info_item_id)
        rows = await _outbox_rows(announcer)
        mine = [r for r in rows if r.payload["info_item_id"] == str(item.info_item_id)]
        await announcer.commit()
        committed_rows += [(ChangesOutboxRow, r.id) for r in mine]

    assert [r.payload["active"] for r in mine] == [False]


# --- Cadence resolution (archiver#364) ---------------------------------------

_SIX_HOURS = {"schema_version": 1, "interval": "6h"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("own", "domain_spec", "announced"),
    [
        ({"schema_version": 1}, _SIX_HOURS, {"schema_version": 1, "interval": "6h"}),
        (
            {"schema_version": 1, "interval": "1h"},
            _SIX_HOURS,
            {"schema_version": 1, "interval": "1h"},
        ),
        ({"schema_version": 1}, None, {"schema_version": 1}),
    ],
)
async def test_the_announcement_carries_the_resolved_watch_spec(
    session, own, domain_spec, announced
):
    """D1: the stored document stays the item's intent; the wire carries the winner."""
    host = "cadence.example.test"
    item = await _make_item_on_host(
        session, host, domain=Domain(name=host, default_watch_spec=domain_spec)
    )
    item.watch_spec = own
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["watch_spec"] == announced
    assert item.watch_spec == own
    payload_from_dict(row.payload)


@pytest.mark.asyncio
async def test_a_rowless_host_announces_the_items_own_document(session):
    item = await _make_item_on_host(session, "norow-cadence.example.test")

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["watch_spec"] == {"schema_version": 1}


@pytest.mark.asyncio
async def test_a_malformed_domain_default_neither_raises_nor_blocks_the_announce(session):
    """#360's CR 18: a hand-edited cell is skipped, and the announce goes out."""
    host = "badcadence.example.test"
    item = await _make_item_on_host(
        session, host, domain=Domain(name=host, default_watch_spec={"interval": "6h"})
    )

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["watch_spec"] == {"schema_version": 1}


@pytest.mark.asyncio
async def test_a_host_move_resolves_against_the_new_hosts_default(session):
    """A primary swap to a source on another host re-reads that host's Domain."""
    item = await _make_item_on_host(
        session,
        "from.example.test",
        domain=Domain(name="from.example.test", default_watch_spec=_SIX_HOURS),
    )
    session.add(
        Domain(name="to.example.test", default_watch_spec={"schema_version": 1, "interval": "1d"})
    )
    old = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    old.deactivated_at = datetime.now(UTC)
    new_source = InfoSource(
        url="https://to.example.test/doc", source_specs=_SPECS, domain_name="to.example.test"
    )
    session.add(new_source)
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=new_source.info_source_id)
    )
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["watch_spec"] == {"schema_version": 1, "interval": "1d"}


# --- The profile tier (archiver#365) -----------------------------------------


def _profile_for(item: InfoItem, resolved_interval: str | None) -> TemporalProfile:
    return TemporalProfile(
        info_item_id=item.info_item_id,
        profile_type="event",
        reference_date=date(2099, 1, 1),
        rules=[{"days_before": 7, "interval": "1h"}],
        post_action="deactivate",
        resolved_interval=resolved_interval,
        evaluated_on=date(2026, 10, 27),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("stored", "announced"),
    [
        ("1h", {"schema_version": 1, "interval": "1h"}),
        (None, {"schema_version": 1, "interval": "7d"}),
    ],
)
async def test_the_announcement_carries_the_profiles_stored_result(session, stored, announced):
    """The profile tier wins over the item's own interval and the host's default;
    a silent profile falls through to them (C-e)."""
    host = "profile.example.test"
    item = await _make_item_on_host(
        session, host, domain=Domain(name=host, default_watch_spec=_SIX_HOURS)
    )
    item.watch_spec = {"schema_version": 1, "interval": "7d"}
    session.add(_profile_for(item, stored))
    await session.flush()

    await announce_info_item(session, item.info_item_id)

    (row,) = await _outbox_rows(session)
    assert row.payload["watch_spec"] == announced


@pytest.mark.asyncio
async def test_a_fan_out_reads_each_items_own_profile(session):
    source = InfoSource(url="https://fan-profile.example.test/doc", source_specs=_SPECS)
    with_profile, without = InfoItem(name="with"), InfoItem(name="without")
    session.add_all([source, with_profile, without])
    await session.flush()
    for item in (with_profile, without):
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
    session.add(_profile_for(with_profile, "1h"))
    await session.flush()

    assert await announce_for_info_source(session, source.info_source_id) == 2

    by_item = {
        r.payload["info_item_id"]: r.payload["watch_spec"] for r in await _outbox_rows(session)
    }
    assert by_item == {
        str(with_profile.info_item_id): {"schema_version": 1, "interval": "1h"},
        str(without.info_item_id): {"schema_version": 1},
    }
