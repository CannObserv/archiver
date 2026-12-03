"""The Power Map org follower (archiver#305): one batch read per 100 linked orgs (#332).

``refresh_linked_orgs`` walks every ``pm_organizations`` row an item links and
applies Power Map's answer: 304 records the check, 200 goes through
``apply_org_snapshot`` (a rename moves paths without confirmation, logged per
assignment), a merge re-points the items at the winner, a gone org is marked
missing and keeps rendering. No answer changes nothing.
"""

import asyncio
import json
from collections import Counter
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
import respx
from sqlalchemy.ext.asyncio import async_sessionmaker
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    PmOrganization,
    RepSpec,
    SourceRevision,
)
from src.core.power_map import PowerMapUnavailableError
from src.core.power_map.snapshots import apply_org_snapshot
from src.core.services.replication_issuance import issue_for_revision
from src.core.status_checkin import CREDENTIAL_NAME, DEFAULT_STATUS_URL
from src.core.tools import refresh_orgs, set_rep_fields
from src.core.tools.refresh_orgs import (
    MERGED,
    MISSING,
    MONITOR_ID_ENV,
    NOT_MODIFIED,
    RENAMED,
    UNAVAILABLE,
    UNNAMED,
    UPDATED,
    Sweep,
    main,
    refresh_linked_orgs,
    verdict,
)
from src.core.tools.rep_fields_gate import lock_info_item
from tests.core._revision import REVISION_PATH, capture_revision, revision_path
from tests.core.power_map.fake import WSLCB_ID, WSLCB_NAME, FakePowerMap, org

WINNER_ID = "01JPM00000000000000000000W"
OTHER_ID = "01JPM00000000000000000000C"
T0 = datetime(2026, 10, 6, 12, tzinfo=UTC)
T1 = datetime(2026, 10, 7, 12, tzinfo=UTC)
_ORG_PATH = "organizations/{org.title_slug}/{source_revision.fingerprint}.html"


class _Spy:
    """Collects ``(message, extra)`` from a logger method: caplog misses once
    ``configure_logging()`` has stopped propagation."""

    def __init__(self) -> None:
        self.records: list[tuple[str, dict]] = []

    def __call__(self, message: str, *args, extra: dict | None = None, **kwargs) -> None:
        self.records.append((message, extra or {}))

    @property
    def messages(self) -> list[str]:
        return [m for m, _ in self.records]


class _Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


@pytest.fixture
def warnings(monkeypatch) -> _Spy:
    spy = _Spy()
    monkeypatch.setattr(refresh_orgs.logger, "warning", spy)
    return spy


@pytest.fixture
def move_warnings(monkeypatch) -> _Spy:
    spy = _Spy()
    monkeypatch.setattr(set_rep_fields.logger, "warning", spy)
    return spy


async def _linked_item(
    session, pm_org_id: str = WSLCB_ID, *, assigned: bool = False, path_template: str = _ORG_PATH
) -> InfoItem:
    item = InfoItem(name=f"linked-{ULID()}", rep_fields={}, pm_org_id=pm_org_id)
    session.add(item)
    await session.flush()
    if assigned:
        spec = RepSpec(
            provider="gcs",
            name=f"spec-{ULID()}",
            schema_version=1,
            document={
                "provider": "gcs",
                "credentials_alias": "gcs-cannobserv-prod",
                "path_template": path_template,
                "required_fields": ["org.title_slug"],
                "object_options": {"storage_class": "STANDARD"},
            },
        )
        session.add(spec)
        await session.flush()
        session.add(
            InfoItemRepSpec(
                info_item_id=item.info_item_id,
                rep_spec_id=spec.rep_spec_id,
                activated_at=datetime.now(UTC),
            )
        )
        await session.flush()
    return item


async def _snapshot(session, snapshot=None) -> None:
    await apply_org_snapshot(session, snapshot or org(), now=T0)


async def _sweep(session, pm: FakePowerMap, **kwargs) -> Sweep:
    kwargs.setdefault("pace_seconds", 0)
    return await refresh_linked_orgs(session, pm, **kwargs)


async def _refresh(session, pm: FakePowerMap, **kwargs) -> dict[str, str]:
    return (await _sweep(session, pm, **kwargs)).outcomes


async def _row(session, pm_org_id: str = WSLCB_ID) -> PmOrganization:
    row = await session.get(PmOrganization, pm_org_id, populate_existing=True)
    assert row is not None
    return row


def test_the_logger_is_named_for_the_module_not_main():
    """A journald filter key: ``python -m`` would otherwise name it ``__main__`` (archiver#327)."""
    assert refresh_orgs.logger.name == "src.core.tools.refresh_orgs"


# ---------------------------------------------------------------------------
# One test per outcome
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_not_modified_records_the_check(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(org())

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: NOT_MODIFIED}
    assert pm.calls == [("batch_get_orgs", {WSLCB_ID: '"v1"'})]
    row = await _row(session)
    assert row.checked_at > T0
    assert row.name == WSLCB_NAME


@pytest.mark.asyncio
async def test_a_200_mirrors_the_non_name_fields(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(
        org(
            active=False,
            archived_at=T1,
            succeeded_by=OTHER_ID,
            pm_updated_at=T1,
            etag='"v2"',
        )
    )

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: UPDATED}
    row = await _row(session)
    assert (row.active, row.archived_at, row.succeeded_by, row.etag) == (
        False,
        T1,
        OTHER_ID,
        '"v2"',
    )
    assert row.renamed_from is None


@pytest.mark.asyncio
async def test_a_succeeded_by_is_mirrored_never_followed(session):
    await _snapshot(session)
    item = await _linked_item(session)
    pm = FakePowerMap(org(succeeded_by=OTHER_ID, pm_updated_at=T1, etag='"v2"'))

    await _refresh(session, pm)

    await session.refresh(item)
    assert item.pm_org_id == WSLCB_ID
    assert pm.calls == [("batch_get_orgs", {WSLCB_ID: '"v1"'})]


@pytest.mark.asyncio
async def test_a_rename_records_renamed_from_and_logs_each_move(session, move_warnings):
    await _snapshot(session)
    item = await _linked_item(session, assigned=True)
    pm = FakePowerMap(org(name="WA Cannabis Board", pm_updated_at=T1, etag='"v2"'))

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: RENAMED}
    row = await _row(session)
    assert row.name == "WA Cannabis Board"
    assert row.renamed_from == WSLCB_NAME
    assert row.renamed_at is not None
    ((message, extra),) = move_warnings.records
    assert "rename" in message
    assert extra["info_item_id"] == str(item.info_item_id)
    (move,) = extra["moves"]
    assert move["before"].startswith("organizations/washington_state_liquor_and_cannabis_board/")
    assert move["after"].startswith("organizations/wa_cannabis_board/")


@pytest.mark.asyncio
async def test_a_renames_logged_moves_render_against_the_latest_revision(session, move_warnings):
    """archiver#333: the logged paths are the ones the next replication writes."""
    await _snapshot(session)
    item = await _linked_item(session, assigned=True, path_template=REVISION_PATH)
    revision = await capture_revision(session, item)
    pm = FakePowerMap(org(name="WA Cannabis Board", pm_updated_at=T1, etag='"v2"'))

    assert await _refresh(session, pm) == {WSLCB_ID: RENAMED}

    ((_, extra),) = move_warnings.records
    (move,) = extra["moves"]
    assert move["before"] == revision_path("washington_state_liquor_and_cannabis_board", revision)
    assert move["after"] == revision_path("wa_cannabis_board", revision)


@pytest.mark.asyncio
async def test_a_rename_that_cannot_render_still_applies_and_warns(session, warnings):
    """CR 5: applied without confirmation (Q4), but said out loud now rather
    than at the next occasion's skip - and never a crash of the sweep."""
    await _snapshot(session)
    item = await _linked_item(session, assigned=True)
    pm = FakePowerMap(org(name="!!!", pm_updated_at=T1, etag='"v2"'))

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: RENAMED}
    assert (await _row(session)).name == "!!!"
    (extra,) = [e for m, e in warnings.records if "cannot render" in m]
    assert extra["info_item_id"] == str(item.info_item_id)
    (refusal,) = extra["refusals"]
    assert refusal["code"] == "rep_fields_unrenderable"


@pytest.mark.asyncio
async def test_an_assignment_broken_before_the_change_is_not_blamed_on_it(session, warnings):
    """CR 10: only an assignment the org change broke is warned about."""
    await _snapshot(session)
    item = await _linked_item(session, assigned=True)
    item.rep_fields = {"info_item": {"name": "!!!"}}
    ((_, spec),) = await set_rep_fields.active_assignments(session, item.info_item_id)
    spec.document = {**spec.document, "required_fields": ["org.title_slug", "info_item.name_slug"]}
    await session.flush()
    pm = FakePowerMap(org(name="WA Cannabis Board", pm_updated_at=T1, etag='"v2"'))

    assert await _refresh(session, pm) == {WSLCB_ID: RENAMED}

    assert not [m for m in warnings.messages if "cannot render" in m]


@pytest.mark.asyncio
async def test_a_merge_repoints_items_and_keeps_the_loser(session, warnings, move_warnings):
    await _snapshot(session)
    first = await _linked_item(session, assigned=True)
    second = await _linked_item(session)
    pm = FakePowerMap(org(WINNER_ID, name="WA Cannabis Board", etag='"w1"'))
    pm.merged[WSLCB_ID] = WINNER_ID

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: MERGED}
    for item in (first, second):
        await session.refresh(item)
        assert item.pm_org_id == WINNER_ID
    loser = await _row(session)
    assert loser.merged_into == WINNER_ID
    assert loser.name == WSLCB_NAME
    winner = await _row(session, WINNER_ID)
    assert winner.name == "WA Cannabis Board"
    assert winner.etag == '"w1"'
    assert "pm_org_merged" in warnings.messages
    ((_, extra),) = move_warnings.records
    assert extra["info_item_id"] == str(first.info_item_id)


@pytest.mark.asyncio
async def test_a_merge_whose_winner_is_gone_reads_as_missing(session):
    await _snapshot(session)
    item = await _linked_item(session)
    pm = FakePowerMap()
    pm.merged[WSLCB_ID] = WINNER_ID

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: MISSING}
    await session.refresh(item)
    assert item.pm_org_id == WSLCB_ID
    row = await _row(session)
    assert row.missing_since is not None
    assert row.merged_into is None


@pytest.mark.asyncio
async def test_a_gone_org_is_missing_and_keeps_its_snapshot(session, warnings):
    await _snapshot(session)
    await _linked_item(session)

    outcomes = await _refresh(session, FakePowerMap())

    assert outcomes == {WSLCB_ID: MISSING}
    row = await _row(session)
    assert row.missing_since is not None
    assert row.name == WSLCB_NAME
    assert row.etag == '"v1"'
    assert "pm_org_missing" in warnings.messages
    (extra,) = [e for m, e in warnings.records if m == "pm_org_missing"]
    assert extra == {"pm_org_id": WSLCB_ID, "org_name": WSLCB_NAME}


@pytest.mark.asyncio
async def test_a_missing_org_logs_through_a_real_logger(session):
    """No spy: ``extra`` must not collide with a ``LogRecord`` attribute (``name``),
    which raises ``KeyError`` and ends the sweep (archiver#327)."""
    await _snapshot(session)
    await _linked_item(session)

    outcomes = await _refresh(session, FakePowerMap())

    assert outcomes == {WSLCB_ID: MISSING}


@pytest.mark.asyncio
async def test_missing_since_keeps_the_first_miss(session, warnings):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap()

    await _refresh(session, pm)
    first = (await _row(session)).missing_since
    await _refresh(session, pm)

    assert (await _row(session)).missing_since == first
    assert warnings.messages.count("pm_org_missing") == 1


@pytest.mark.asyncio
async def test_a_missing_org_that_answers_again_clears_missing_since(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap()
    await _refresh(session, pm)

    pm.plant(org(pm_updated_at=T1, etag='"v2"'))
    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: UPDATED}
    assert (await _row(session)).missing_since is None


@pytest.mark.asyncio
async def test_unavailable_changes_nothing(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(org(name="Renamed", pm_updated_at=T1, etag='"v2"'))
    pm.unavailable = PowerMapUnavailableError("unexpected HTTP 503")

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: UNAVAILABLE}
    row = await _row(session)
    assert (row.name, row.checked_at, row.missing_since) == (WSLCB_NAME, T0, None)


@pytest.mark.asyncio
async def test_an_unnamed_org_writes_nothing(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(org(name=None, pm_updated_at=T1, etag='"v2"'))

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: UNNAMED}
    row = await _row(session)
    assert (row.name, row.etag, row.checked_at) == (WSLCB_NAME, '"v1"', T0)


# ---------------------------------------------------------------------------
# The sweep
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_two_runs_are_idempotent(session):
    await _snapshot(session)
    item = await _linked_item(session, assigned=True)
    pm = FakePowerMap(org(name="WA Cannabis Board", pm_updated_at=T1, etag='"v2"'))

    assert await _refresh(session, pm) == {WSLCB_ID: RENAMED}
    renamed_at = (await _row(session)).renamed_at
    assert await _refresh(session, pm) == {WSLCB_ID: NOT_MODIFIED}

    row = await _row(session)
    assert (row.name, row.renamed_from, row.renamed_at) == (
        "WA Cannabis Board",
        WSLCB_NAME,
        renamed_at,
    )
    await session.refresh(item)
    assert item.pm_org_id == WSLCB_ID


@pytest.mark.asyncio
async def test_a_merge_is_idempotent(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(org(WINNER_ID, name="WA Cannabis Board", etag='"w1"'))
    pm.merged[WSLCB_ID] = WINNER_ID

    await _refresh(session, pm)
    assert await _refresh(session, pm) == {WINNER_ID: NOT_MODIFIED}


@pytest.mark.asyncio
async def test_only_orgs_an_item_links_are_checked(session):
    await _snapshot(session)
    await _snapshot(session, org(OTHER_ID, name="Unlinked"))
    await _linked_item(session)
    pm = FakePowerMap(org())

    await _refresh(session, pm)

    assert pm.calls == [("batch_get_orgs", {WSLCB_ID: '"v1"'})]


@pytest.mark.asyncio
async def test_a_429_backs_off_for_retry_after_then_retries(session):
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(org())
    pm.failures.append(PowerMapUnavailableError("rate limited (HTTP 429)", retry_after=7))
    sleeps = _Sleeps()

    outcomes = await _refresh(session, pm, sleep=sleeps)

    assert outcomes == {WSLCB_ID: NOT_MODIFIED}
    assert sleeps.calls == [7]
    assert len(pm.calls) == 2


@pytest.mark.asyncio
async def test_calls_are_paced_for_the_read_bucket(session):
    """One batch is one token; the pace sits between calls, not between orgs."""
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    sleeps = _Sleeps()

    await _refresh(session, pm, pace_seconds=0.5, sleep=sleeps, batch_size=1)

    assert sleeps.calls == [0.5]


@pytest.mark.asyncio
async def test_one_chunk_is_never_paced(session):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    sleeps = _Sleeps()

    await _refresh(session, pm, pace_seconds=0.5, sleep=sleeps)

    assert sleeps.calls == []


@pytest.mark.asyncio
async def test_a_retry_after_too_long_to_wait_ends_the_sweep(session):
    """CR 4: Power Map asked for a long pause; the next hour is the retry."""
    for pm_org_id in (WSLCB_ID, OTHER_ID, WINNER_ID):
        await _snapshot(session, org(pm_org_id, name=pm_org_id))
        await _linked_item(session, pm_org_id)
    pm = FakePowerMap()
    pm.unavailable = PowerMapUnavailableError("rate limited (HTTP 429)", retry_after=600)
    sleeps = _Sleeps()

    outcomes = await _refresh(session, pm, sleep=sleeps)

    assert list(outcomes.values()) == [UNAVAILABLE] * 3
    assert len(pm.calls) == 1
    assert sleeps.calls == []


@pytest.mark.asyncio
async def test_a_long_retry_after_on_the_retry_still_ends_the_sweep(session):
    """CR 12: the retry goes through the same rule as the first attempt."""
    for pm_org_id in (WSLCB_ID, OTHER_ID, WINNER_ID):
        await _snapshot(session, org(pm_org_id, name=pm_org_id))
        await _linked_item(session, pm_org_id)
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID), org(WINNER_ID, name=WINNER_ID))
    pm.failures += [
        PowerMapUnavailableError("rate limited (HTTP 429)", retry_after=5),
        PowerMapUnavailableError("rate limited (HTTP 429)", retry_after=600),
    ]
    sleeps = _Sleeps()

    outcomes = await _refresh(session, pm, sleep=sleeps)

    assert list(outcomes.values()) == [UNAVAILABLE] * 3
    assert len(pm.calls) == 2
    assert sleeps.calls == [5]


@pytest.mark.asyncio
async def test_the_order_is_shuffled_each_run(session, monkeypatch):
    """CR 1, re-read for #332: the shuffle decides which chunk an org lands in, so
    a chunk Power Map refuses whole (a 422, power-map#663) does not fail the same
    orgs, or keep the same later chunks unreached, every hour."""
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    monkeypatch.setattr(refresh_orgs, "_shuffle", lambda rows: rows.reverse())

    await _refresh(session, pm)

    ((_, etags),) = pm.calls
    assert list(etags) == sorted([WSLCB_ID, OTHER_ID], reverse=True)


@pytest.mark.asyncio
async def test_a_failed_call_stops_the_sweep(session):
    """No answer for one chunk means Power Map is down (or refusing the key):
    stop rather than time out on every chunk. The next hour retries."""
    ids = [f"01JPM0000000000000000000{n:02d}" for n in range(5)]
    await _link_many(session, ids)
    pm = FakePowerMap()
    pm.unavailable = PowerMapUnavailableError("request timed out")

    sweep = await _sweep(session, pm, batch_size=2)

    assert len(pm.calls) == 1
    assert list(sweep.outcomes.values()) == [UNAVAILABLE] * 2
    assert (sweep.linked, sweep.unanswered) == (5, 5)


# ---------------------------------------------------------------------------
# What the sweep reports to the check-in (archiver#476)
# ---------------------------------------------------------------------------


async def _link_many(session, ids: list[str]) -> None:
    for pm_org_id in ids:
        await _snapshot(session, org(pm_org_id, name=pm_org_id))
        await _linked_item(session, pm_org_id)


@pytest.mark.asyncio
async def test_a_sweep_where_every_org_answered_has_none_unanswered(session):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))

    sweep = await _sweep(session, pm)

    assert (sweep.linked, sweep.unanswered, sweep.first_error) == (2, 0, None)


@pytest.mark.asyncio
async def test_a_sweep_keeps_the_first_errors_reason(session):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    pm.failures += [
        PowerMapUnavailableError("unexpected HTTP 503"),
        PowerMapUnavailableError("request timed out"),
    ]

    sweep = await _sweep(session, pm)

    assert (sweep.linked, sweep.unanswered, sweep.first_error) == (2, 2, "unexpected HTTP 503")


@pytest.mark.asyncio
async def test_orgs_a_stopped_sweep_never_reached_count_as_unanswered(session):
    """Chunk one answered; chunk two failed and ended the sweep; chunk three was never asked."""
    ids = [f"01JPM0000000000000000000{n:02d}" for n in range(5)]
    await _link_many(session, ids)
    pm = FakePowerMap(*(org(i, name=i) for i in ids))
    pm.failures += [None, PowerMapUnavailableError("request timed out")]

    sweep = await _sweep(session, pm, batch_size=2)

    assert len(pm.calls) == 2
    assert Counter(sweep.outcomes.values()) == {NOT_MODIFIED: 2, UNAVAILABLE: 2}
    assert (sweep.linked, sweep.unanswered, sweep.first_error) == (5, 3, "request timed out")


@pytest.mark.asyncio
async def test_a_sweep_halted_by_a_long_retry_after_counts_every_org(session):
    await _link_many(session, [WSLCB_ID, OTHER_ID, WINNER_ID])
    pm = FakePowerMap()
    pm.unavailable = PowerMapUnavailableError("rate limited (HTTP 429)", retry_after=600)

    sweep = await _sweep(session, pm, sleep=_Sleeps())

    assert (sweep.unanswered, sweep.first_error) == (3, "rate limited (HTTP 429)")


@pytest.mark.asyncio
async def test_an_unnamed_org_is_an_answer(session):
    """A 200 with no canonical name is a data problem, logged at ERROR, not an outage."""
    await _snapshot(session)
    await _linked_item(session)
    pm = FakePowerMap(org(name=None, pm_updated_at=T1, etag='"v2"'))

    sweep = await _sweep(session, pm)

    assert (sweep.outcomes, sweep.unanswered) == ({WSLCB_ID: UNNAMED}, 0)


@pytest.mark.asyncio
async def test_a_sweep_with_no_linked_orgs_reports_zero(session):
    sweep = await _sweep(session, FakePowerMap())

    assert (sweep.linked, sweep.unanswered, sweep.first_error) == (0, 0, None)


@pytest.mark.asyncio
async def test_a_rename_waits_for_the_info_item_row_lock(test_engine, committed_rows):
    """#302: the follower's write serializes with assign, save and link."""
    make_session = async_sessionmaker(test_engine, expire_on_commit=False)
    async with make_session() as setup:
        await _snapshot(setup)
        item = InfoItem(name="follower race item", rep_fields={}, pm_org_id=WSLCB_ID)
        setup.add(item)
        await setup.commit()
    committed_rows.extend([(PmOrganization, WSLCB_ID), (InfoItem, item.info_item_id)])
    pm = FakePowerMap(org(name="WA Cannabis Board", pm_updated_at=T1, etag='"v2"'))

    async with make_session() as holder, make_session() as sweeper:
        await lock_info_item(holder, item.info_item_id)
        task = asyncio.create_task(refresh_linked_orgs(sweeper, pm, pace_seconds=0))
        done, _ = await asyncio.wait({task}, timeout=1.0)
        assert not done, "the follower renamed while another writer held the InfoItem row"

        await holder.commit()
        assert (await asyncio.wait_for(task, timeout=10.0)).outcomes == {WSLCB_ID: RENAMED}


# ---------------------------------------------------------------------------
# End to end: the next occasion renders the new path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_an_occasion_issued_after_a_rename_renders_the_new_path(session):
    await _snapshot(session)
    item = await _linked_item(session, assigned=True)
    source = InfoSource(
        url="https://example.com/pm-follower",
        source_specs=[
            {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
        ],
    )
    session.add(source)
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()

    pm = FakePowerMap(org(name="WA Cannabis Board", pm_updated_at=T1, etag='"v2"'))
    assert await _refresh(session, pm) == {WSLCB_ID: RENAMED}
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + "c" * 64,
        captured_at=T1,
        content_cache_uri="file:///var/lib/replicator/blobs/cc.bin",
        source_media_type="text/html",
    )
    session.add(revision)
    await session.flush()

    (command,) = await issue_for_revision(session, revision)

    assert command.destination.startswith("organizations/wa_cannabis_board/")


# ---------------------------------------------------------------------------
# The timer entrypoint
# ---------------------------------------------------------------------------


@pytest.fixture
def stub_main_deps(monkeypatch):
    """Neutralise everything ``main`` touches outside the sweep (CR 2); hand back
    the spies its contracts are asserted on."""
    monkeypatch.setattr(refresh_orgs, "configure_logging", lambda: None)
    monkeypatch.setattr(refresh_orgs, "get_database_url", lambda: "postgresql://db/archiver")
    gate = MagicMock()
    monkeypatch.setattr(refresh_orgs, "assert_production_db_allowed", gate)
    client = SimpleNamespace(aclose=AsyncMock())
    monkeypatch.setattr(refresh_orgs, "power_map_from_env", lambda: client)
    session = object()

    @asynccontextmanager
    async def _session():
        yield session

    monkeypatch.setattr(refresh_orgs, "get_session_factory", lambda: _session)
    engine = AsyncMock()
    monkeypatch.setattr(refresh_orgs, "get_engine", MagicMock(return_value=engine))
    sweep = AsyncMock(return_value=Sweep(linked=0, outcomes={}))
    monkeypatch.setattr(refresh_orgs, "refresh_linked_orgs", sweep)
    return SimpleNamespace(gate=gate, client=client, session=session, engine=engine, sweep=sweep)


@pytest.fixture
def status():
    """Every POST anywhere, answered 202: Status, stubbed (status#32)."""
    with respx.mock(assert_all_called=False) as mock:
        yield mock.post(url__regex=r".*").mock(return_value=httpx.Response(202))


def test_main_sweeps_then_releases_the_client_and_engine(stub_main_deps):
    assert main([]) == 0

    stub_main_deps.sweep.assert_awaited_once_with(stub_main_deps.session, stub_main_deps.client)
    stub_main_deps.client.aclose.assert_awaited_once()
    stub_main_deps.engine.dispose.assert_awaited_once()


def test_main_releases_both_when_the_sweep_crashes(stub_main_deps):
    stub_main_deps.sweep.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        main([])

    stub_main_deps.client.aclose.assert_awaited_once()
    stub_main_deps.engine.dispose.assert_awaited_once()


def test_main_gates_the_production_database_on_the_units_flag(stub_main_deps, monkeypatch):
    monkeypatch.setenv("ARCHIVER_ALLOW_PRODUCTION_DB", "1")

    main([])

    stub_main_deps.gate.assert_called_once_with("postgresql://db/archiver", allow_flag="1")


def test_main_is_dormant_without_a_key(stub_main_deps, monkeypatch):
    monkeypatch.setattr(refresh_orgs, "power_map_from_env", lambda: None)

    def _no_database(*_args, **_kwargs):
        raise AssertionError("a dormant follower must not touch the database")

    monkeypatch.setattr(refresh_orgs, "get_database_url", _no_database)
    monkeypatch.setattr(refresh_orgs, "assert_production_db_allowed", _no_database)

    assert main([]) == 0
    stub_main_deps.sweep.assert_not_awaited()


def test_main_sends_no_check_in_when_dormant(stub_main_deps, monkeypatch, status):
    monkeypatch.setattr(refresh_orgs, "power_map_from_env", lambda: None)

    assert main([]) == 0
    assert not status.called


def test_main_sends_no_check_in_when_the_sweep_crashes(stub_main_deps, status):
    """A crash is a failed unit; its silence is what the monitor's grace turns ``missing``."""
    stub_main_deps.sweep.side_effect = RuntimeError("boom")

    with pytest.raises(RuntimeError):
        main([])
    assert not status.called


# ---------------------------------------------------------------------------
# The verdict (archiver#476): what co-archiver-pm-org-refresh is told
# ---------------------------------------------------------------------------

#: The variables every check-in carries, so the monitor's template always renders.
_VARIABLES = {"kind", "linked", "unanswered", "error", "body"}


@pytest.mark.parametrize(
    "outcomes",
    [
        {WSLCB_ID: NOT_MODIFIED, OTHER_ID: UPDATED},
        {WSLCB_ID: RENAMED, OTHER_ID: MERGED},
        {WSLCB_ID: MISSING, OTHER_ID: UNNAMED},
    ],
    ids=["304-200", "rename-merge", "gone-unnamed"],
)
def test_every_org_answered_is_ok(outcomes):
    v = verdict(Sweep(linked=2, outcomes=outcomes))

    assert v.status == "ok"
    assert v.metadata() is None
    variables = v.variables()
    assert set(variables) == _VARIABLES
    assert (variables["kind"], variables["linked"], variables["unanswered"]) == ("ok", "2", "0")
    assert variables["error"] == ""


def test_the_ok_body_counts_one_org_in_the_singular():
    body = verdict(Sweep(linked=1, outcomes={WSLCB_ID: NOT_MODIFIED})).variables()["body"]

    assert "the 1 linked org answered" in body


def test_a_quiet_host_is_ok_so_the_monitor_never_goes_missing_for_it():
    v = verdict(Sweep(linked=0, outcomes={}))

    assert (v.status, v.variables()["linked"]) == ("ok", "0")


def test_one_org_without_an_answer_alerts_on_the_first_run():
    """D1: no N-in-a-row state; co-status's grace and renotify damp noise."""
    sweep = Sweep(
        linked=2,
        outcomes={WSLCB_ID: NOT_MODIFIED, OTHER_ID: UNAVAILABLE},
        first_error="unexpected HTTP 503",
    )

    v = verdict(sweep)

    assert v.status == "alert"
    assert v.metadata() == {"fault": "unreachable"}
    variables = v.variables()
    assert set(variables) == _VARIABLES
    assert (variables["kind"], variables["unanswered"], variables["error"]) == (
        "unreachable",
        "1",
        "unexpected HTTP 503",
    )
    assert "1 of 2" in variables["body"]
    assert "unexpected HTTP 503" in variables["body"]


def test_the_alert_says_it_reports_archivers_view_not_power_maps_health():
    """D2: Power Map's own /ready monitor is co-power-map's; this is the proxy-side view."""
    body = verdict(Sweep(linked=1, outcomes={}, first_error="request timed out")).variables()[
        "body"
    ]

    assert "Archiver's view" in body
    assert "co-power-map" in body


# ---------------------------------------------------------------------------
# The check-in from main (archiver#476)
# ---------------------------------------------------------------------------

MONITOR_ID = "01M4KMDDN3XWJR0GCECTAYMV00"
CHECKIN_URL = f"{DEFAULT_STATUS_URL}/api/v1/monitors/{MONITOR_ID}/checkin"
KEY = "sk_pm_refresh"


def _credentials(tmp_path: Path, key: str | None = KEY) -> Path:
    """A ``$CREDENTIALS_DIRECTORY`` as the unit hands it over."""
    directory = tmp_path / "credentials"
    directory.mkdir(exist_ok=True)
    if key is not None:
        (directory / CREDENTIAL_NAME).write_text(f"{key}\n")
    return directory


@pytest.fixture
def unit_env(monkeypatch, tmp_path) -> None:
    """What the unit hands ``main``: the monitor id and the key credential."""
    monkeypatch.setenv(MONITOR_ID_ENV, MONITOR_ID)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(_credentials(tmp_path)))


@pytest.fixture
def errors(monkeypatch) -> _Spy:
    spy = _Spy()
    monkeypatch.setattr(refresh_orgs.logger, "error", spy)
    return spy


def _body(route) -> dict:
    (call,) = route.calls
    return json.loads(call.request.content)


def test_main_checks_in_ok_when_every_org_answered(stub_main_deps, unit_env, status):
    stub_main_deps.sweep.return_value = Sweep(linked=1, outcomes={WSLCB_ID: NOT_MODIFIED})

    assert main([]) == 0

    (call,) = status.calls
    assert call.request.headers["X-API-Key"] == KEY
    body = json.loads(call.request.content)
    assert body["status"] == "ok"
    assert body["variables"]["kind"] == "ok"
    assert "metadata" not in body


def test_main_alerts_and_still_exits_0_when_power_map_did_not_answer(
    stub_main_deps, unit_env, status
):
    """The exit code stays as it was: an unreachable Power Map is never a failed unit."""
    stub_main_deps.sweep.return_value = Sweep(
        linked=2, outcomes={WSLCB_ID: UNAVAILABLE}, first_error="unexpected HTTP 503"
    )

    assert main([]) == 0

    body = _body(status)
    assert body["status"] == "alert"
    assert body["metadata"] == {"fault": "unreachable"}
    assert body["variables"]["unanswered"] == "2"
    assert body["variables"]["error"] == "unexpected HTTP 503"


def test_main_checks_in_from_a_host_with_no_linked_orgs(stub_main_deps, unit_env, status):
    stub_main_deps.sweep.return_value = Sweep(linked=0, outcomes={})

    assert main([]) == 0

    assert _body(status)["status"] == "ok"


def test_main_without_a_monitor_id_warns_sends_nothing_and_exits_0(
    stub_main_deps, monkeypatch, tmp_path, status, warnings
):
    """Until Status provisions the monitor, the unit ships without its id."""
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(_credentials(tmp_path)))
    stub_main_deps.sweep.return_value = Sweep(linked=1, outcomes={WSLCB_ID: UNAVAILABLE})

    assert main([]) == 0

    assert not status.called
    assert any(MONITOR_ID_ENV in m for m in warnings.messages)


def test_main_with_a_monitor_id_that_is_not_a_ulid_sends_nothing(
    stub_main_deps, unit_env, monkeypatch, status, errors
):
    monkeypatch.setenv(MONITOR_ID_ENV, "../x")
    stub_main_deps.sweep.return_value = Sweep(linked=0, outcomes={})

    assert main([]) == 0

    assert not status.called
    assert errors.messages


@pytest.mark.parametrize("key", [None, ""], ids=["absent", "the-empty-fallback"])
def test_main_without_a_key_sends_nothing_and_exits_0(
    stub_main_deps, monkeypatch, tmp_path, status, errors, key
):
    monkeypatch.setenv(MONITOR_ID_ENV, MONITOR_ID)
    monkeypatch.setenv("CREDENTIALS_DIRECTORY", str(_credentials(tmp_path, key)))
    stub_main_deps.sweep.return_value = Sweep(linked=0, outcomes={})

    assert main([]) == 0

    assert not status.called
    assert any(CREDENTIAL_NAME in m for m in errors.messages)


@pytest.mark.parametrize(
    "answer",
    [httpx.Response(401, json={"detail": "bad key"}), httpx.ConnectError("refused")],
    ids=["refused", "unreachable"],
)
def test_a_check_in_status_does_not_take_never_changes_the_exit_code(
    stub_main_deps, unit_env, errors, answer
):
    """BACKUP.md's rule: a failed check-in is logged, and the monitor's silence is the alarm."""
    stub_main_deps.sweep.return_value = Sweep(linked=0, outcomes={})
    with respx.mock:
        respx.post(CHECKIN_URL).mock(side_effect=[answer])

        assert main([]) == 0

    assert errors.records
    assert KEY not in repr(errors.records)


def test_test_alert_asks_power_map_nothing_and_opens_no_database(
    stub_main_deps, unit_env, monkeypatch, status
):
    """The operator's post-provisioning step: proves the channels, as drift's does."""

    def _untouched(*_args, **_kwargs):
        raise AssertionError("--test-alert must not reach Power Map or the database")

    monkeypatch.setattr(refresh_orgs, "power_map_from_env", _untouched)
    monkeypatch.setattr(refresh_orgs, "get_database_url", _untouched)

    assert main(["--test-alert"]) == 0

    body = _body(status)
    assert body["status"] == "alert"
    assert body["metadata"] == {"fault": "test"}
    assert set(body["variables"]) == _VARIABLES
    assert body["variables"]["kind"] == "test"


def test_test_alert_exits_1_when_status_does_not_take_it(stub_main_deps, unit_env):
    """A hand run: the operator needs to know the alert never landed."""
    with respx.mock:
        respx.post(CHECKIN_URL).mock(return_value=httpx.Response(503))

        assert main(["--test-alert"]) == 1


# ---------------------------------------------------------------------------
# The batch read (archiver#332)
# ---------------------------------------------------------------------------


def _ids(n: int) -> list[str]:
    return [f"01JPM{n:021d}" for n in range(n)]


@pytest.mark.asyncio
async def test_up_to_100_linked_orgs_take_one_call_with_their_stored_etags(session):
    ids = _ids(100)
    await _link_many(session, ids)
    pm = FakePowerMap(*(org(i, name=i) for i in ids))

    sweep = await _sweep(session, pm)

    assert pm.calls == [("batch_get_orgs", {i: '"v1"' for i in ids})]
    assert Counter(sweep.outcomes.values()) == {NOT_MODIFIED: 100}


@pytest.mark.asyncio
async def test_101_linked_orgs_take_two_calls(session):
    ids = _ids(101)
    await _link_many(session, ids)
    pm = FakePowerMap(*(org(i, name=i) for i in ids))

    sweep = await _sweep(session, pm)

    assert [len(etags) for _, etags in pm.calls] == [100, 1]
    assert sorted(i for _, etags in pm.calls for i in etags) == ids
    assert (sweep.linked, sweep.unanswered) == (101, 0)


@pytest.mark.asyncio
async def test_a_merge_fetches_the_winner_in_one_follow_up_call(session):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(OTHER_ID, name=OTHER_ID), org(WINNER_ID, name="Winner", etag='"w1"'))
    pm.merged[WSLCB_ID] = WINNER_ID

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: MERGED, OTHER_ID: NOT_MODIFIED}
    assert pm.calls[1] == ("batch_get_orgs", {WINNER_ID: None})
    assert len(pm.calls) == 2
    assert (await _row(session, WINNER_ID)).etag == '"w1"'


@pytest.mark.asyncio
async def test_two_merges_into_one_winner_ask_for_it_once(session):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(WINNER_ID, name="Winner", etag='"w1"'))
    pm.merged.update({WSLCB_ID: WINNER_ID, OTHER_ID: WINNER_ID})

    outcomes = await _refresh(session, pm)

    assert outcomes == {WSLCB_ID: MERGED, OTHER_ID: MERGED}
    assert pm.calls[1:] == [("batch_get_orgs", {WINNER_ID: None})]


@pytest.fixture
def in_id_order(monkeypatch) -> None:
    """Chunks in ``pm_org_id`` order, so a test can say which orgs share one."""
    monkeypatch.setattr(refresh_orgs, "_shuffle", lambda rows: None)


@pytest.mark.asyncio
async def test_a_failed_winner_call_leaves_the_merge_unanswered_applies_the_rest_and_stops(
    session, in_id_order
):
    ids = [WSLCB_ID, OTHER_ID, "01JPM00000000000000000000D", "01JPM00000000000000000000E"]
    await _link_many(session, ids)
    pm = FakePowerMap(*(org(i, name=i) for i in ids[1:]))
    pm.merged[WSLCB_ID] = WINNER_ID
    pm.failures += [None, PowerMapUnavailableError("unexpected HTTP 502")]

    sweep = await _sweep(session, pm, batch_size=2)

    assert len(pm.calls) == 2  # the chunk and its winners; the second chunk never asked
    assert sweep.outcomes == {WSLCB_ID: UNAVAILABLE, OTHER_ID: NOT_MODIFIED}
    assert (sweep.unanswered, sweep.first_error) == (3, "unexpected HTTP 502")
    loser = await _row(session)
    assert (loser.merged_into, loser.checked_at) == (None, T0)


@pytest.mark.asyncio
async def test_a_winner_left_out_of_the_answer_is_unanswered(session):
    await _link_many(session, [WSLCB_ID])
    pm = FakePowerMap(org(WINNER_ID, name="Winner"))
    pm.merged[WSLCB_ID] = WINNER_ID
    pm.dropped.add(WINNER_ID)

    sweep = await _sweep(session, pm)

    assert sweep.outcomes == {WSLCB_ID: UNAVAILABLE}
    assert sweep.first_error == refresh_orgs.LEFT_OUT


@pytest.mark.asyncio
async def test_an_org_left_out_of_the_answer_is_unanswered_and_the_rest_apply(session):
    """Don't trust the count: an asked id with no result got no answer."""
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    pm.dropped.add(OTHER_ID)

    sweep = await _sweep(session, pm)

    assert sweep.outcomes == {WSLCB_ID: NOT_MODIFIED, OTHER_ID: UNAVAILABLE}
    assert sweep.first_error == "no result in the batch response"
    assert verdict(sweep).kind == "unreachable"
    assert (await _row(session, OTHER_ID)).checked_at == T0


@pytest.mark.parametrize(
    "reason",
    [
        "request timed out",
        "unexpected HTTP 503",
        "Power Map rejected archiver's API key (HTTP 401)",
        # An outcome the SDK cannot parse fails the whole response (power-map#654).
        "unreadable response (ValueError)",
    ],
)
@pytest.mark.asyncio
async def test_a_failed_call_leaves_every_org_in_it_unanswered_and_alerts(session, reason):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(name="Renamed", etag='"v2"'), org(OTHER_ID, name=OTHER_ID))
    pm.unavailable = PowerMapUnavailableError(reason)

    sweep = await _sweep(session, pm)

    assert sweep.outcomes == {WSLCB_ID: UNAVAILABLE, OTHER_ID: UNAVAILABLE}
    v = verdict(sweep)
    assert (v.kind, v.unanswered, v.error) == ("unreachable", 2, reason)
    row = await _row(session)
    assert (row.name, row.checked_at) == (WSLCB_ID, T0)


@pytest.mark.asyncio
async def test_power_map_is_asked_outside_any_transaction(session):
    """No row lock is held across the round trip (#302)."""
    held: list[bool] = []

    class _Watching(FakePowerMap):
        async def batch_get_orgs(self, etags):
            held.append(session.in_transaction())
            return await super().batch_get_orgs(etags)

    await _link_many(session, [WSLCB_ID])
    await session.commit()
    pm = _Watching(org(WINNER_ID, name="Winner"))
    pm.merged[WSLCB_ID] = WINNER_ID

    await _refresh(session, pm)

    assert held == [False, False]


@pytest.mark.asyncio
async def test_the_finished_line_counts_the_calls(session, monkeypatch):
    infos = _Spy()
    monkeypatch.setattr(refresh_orgs.logger, "info", infos)
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    pm.failures.append(PowerMapUnavailableError("rate limited (HTTP 429)", retry_after=1))

    await _refresh(session, pm, sleep=_Sleeps())

    (extra,) = [e for m, e in infos.records if m == "Power Map org refresh finished"]
    assert extra == {"linked": 2, "calls": 2, "outcomes": {NOT_MODIFIED: 2}}


@pytest.mark.asyncio
@pytest.mark.parametrize("batch_size", [0, 101])
async def test_a_batch_size_outside_1_to_100_is_refused_before_any_read(session, batch_size):
    """Refused up front, not mid-sweep: a crash there would send no check-in."""
    pm = FakePowerMap()

    with pytest.raises(ValueError, match="batch_size"):
        await _sweep(session, pm, batch_size=batch_size)

    assert pm.calls == []


@pytest.mark.asyncio
async def test_a_failed_call_names_the_orgs_it_left_unrefreshed(session, warnings, in_id_order):
    await _link_many(session, [WSLCB_ID, OTHER_ID])
    pm = FakePowerMap(org(), org(OTHER_ID, name=OTHER_ID))
    pm.unavailable = PowerMapUnavailableError("request timed out")

    await _sweep(session, pm)

    (extra,) = [e for m, e in warnings.records if m == "Power Map orgs not refreshed"]
    assert extra == {
        "orgs": 2,
        "pm_org_ids": sorted([WSLCB_ID, OTHER_ID]),
        "reason": "request timed out",
    }
