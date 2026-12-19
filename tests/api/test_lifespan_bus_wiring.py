"""The lifespan's bus wiring — publisher and consumer start conditions.

`consumer_enabled` is unit-tested in isolation, but the gate it feeds is the
safety control (`AGENTS.md`, "Four variables carry safety rules"), and an
untested safety control is an assertion about behaviour rather than a guarantee
of it (CR round 1, finding 8).

Covers:
1. No `ARCHIVER_REDIS_URL` → neither publisher nor consumer
2. Redis but no gate → publisher runs, consumer does not
3. Redis + gate → both run
4. Gate set but Redis absent → still no consumer (the gate is not its own switch)
5. Both tasks stop on shutdown
6. A consumer that cannot start leaves the publisher running
7. The registry-snapshot task starts and stops with the publisher, and its
   task/trigger handles are nulled on the dormant path (archiver#141)
8. The client is built with its connection policy, not bare (archiver#193)
"""

from __future__ import annotations

from unittest.mock import patch

import pytest
from fakeredis import aioredis as fakeredis_aio
from redis.exceptions import ConnectionError as RedisConnectionError

from src.api import main
from src.api.main import app, lifespan
from src.core.changes import bus_client
from src.core.changes.outbox_prune import DEFAULT_RETENTION_DAYS
from src.core.services import fetch_policy

FAKE_REDIS_URL = "redis://localhost:6379/15"


async def _noop(**_kwargs):
    """Stand-in for a full-set task whose cap would race an assertion."""


@pytest.fixture
def bus_client_calls():
    """Make the lifespan's ``from_url`` hand back a FakeRedis, recording the call.

    **Patched where the call is, not where the name used to be** (CR finding 2).
    The lifespan builds its client through ``bus_client.build_bus_client`` since
    archiver#193 Phase 1, so a patch aimed at ``src.api.main.RedisAsync`` named a
    path the code no longer takes. It kept working only because ``patch`` mutates
    the attribute on the shared ``redis.asyncio.Redis`` class, which every module
    sees - so the target string was documentation that had gone quietly wrong,
    and the day ``bus_client`` imported ``Redis`` some other way, eighteen tests
    would have started reaching for a real broker. On this VM that is the
    production one.

    **Yields the recorded ``kwargs`` of each call, not the clients** - hence the
    name (CR round 2, finding 14). It was ``bus_client_calls`` while it
    yielded a client list nothing read; once round 1 made the connection policy
    assertable, the old name promised the wrong thing.
    """
    calls: list[dict] = []

    def _from_url(*_args, **kwargs):
        calls.append(kwargs)
        return fakeredis_aio.FakeRedis()

    with patch("src.core.changes.bus_client.RedisAsync.from_url", side_effect=_from_url):
        yield calls


@pytest.fixture
def bus_env(monkeypatch):
    """Start from a known-clean bus environment for each case."""
    monkeypatch.delenv("ARCHIVER_REDIS_URL", raising=False)
    monkeypatch.delenv("ARCHIVER_BUS_CONSUMER", raising=False)
    return monkeypatch


@pytest.mark.asyncio
async def test_no_redis_url_starts_neither(bus_env, test_engine):
    async with lifespan(app):
        assert app.state.redis_client is None
        assert app.state.revisions_consumer_task is None
        # Dormant nulls both snapshot handles too — the republish route's 409
        # hangs off registry_snapshot_trigger being None (CR round 3, #12).
        assert app.state.registry_snapshot_task is None
        assert app.state.registry_snapshot_trigger is None


@pytest.mark.asyncio
async def test_redis_without_the_gate_starts_publisher_only(bus_env, bus_client_calls, test_engine):
    """Presence of a Redis URL is not authority to join a production group."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        assert app.state.redis_client is not None
        assert app.state.publisher_task is not None
        assert app.state.revisions_consumer_task is None
        # The snapshot task rides the publisher's gate, not the consumer's.
        assert app.state.registry_snapshot_task is not None
        assert not app.state.registry_snapshot_task.done()
        assert app.state.registry_snapshot_trigger is not None


@pytest.mark.asyncio
async def test_gate_without_redis_starts_neither(bus_env, test_engine):
    """The gate is a second condition, not an alternative one."""
    bus_env.setenv("ARCHIVER_BUS_CONSUMER", "1")

    async with lifespan(app):
        assert app.state.redis_client is None
        assert app.state.revisions_consumer_task is None


@pytest.mark.asyncio
async def test_redis_and_gate_start_both(bus_env, bus_client_calls, test_engine):
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    bus_env.setenv("ARCHIVER_BUS_CONSUMER", "1")

    async with lifespan(app):
        assert app.state.publisher_task is not None
        assert app.state.revisions_consumer_task is not None
        assert not app.state.revisions_consumer_task.done()


@pytest.mark.asyncio
async def test_both_tasks_stop_on_shutdown(bus_env, bus_client_calls, test_engine):
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    bus_env.setenv("ARCHIVER_BUS_CONSUMER", "1")

    async with lifespan(app):
        publisher_task = app.state.publisher_task
        consumer_task = app.state.revisions_consumer_task
        snapshot_task = app.state.registry_snapshot_task

    assert publisher_task.done()
    assert consumer_task.done()
    assert snapshot_task.done()


@pytest.mark.asyncio
async def test_consumer_failure_leaves_the_publisher_running(
    bus_env, bus_client_calls, test_engine
):
    """The two are gated and constructed separately for exactly this reason."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    bus_env.setenv("ARCHIVER_BUS_CONSUMER", "1")

    with patch(
        "src.core.changes.consumer.build_consumer", side_effect=RuntimeError("no consumer for you")
    ):
        async with lifespan(app):
            assert app.state.publisher_task is not None
            assert not app.state.publisher_task.done()
            assert app.state.revisions_consumer_task is None


@pytest.mark.asyncio
async def test_watch_status_tail_runs_without_the_gate(bus_env, bus_client_calls, test_engine):
    """The tail is gated on the Redis URL alone (archiver#151): groupless, it
    removes nothing from a production PEL, so ``ARCHIVER_BUS_CONSUMER`` —
    whose whole point is group membership — deliberately does not apply."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        assert app.state.watch_status_task is not None
        assert not app.state.watch_status_task.done()
        assert app.state.revisions_consumer_task is None  # the gate still holds there


@pytest.mark.asyncio
async def test_watch_status_tail_dormant_without_redis(bus_env, test_engine):
    async with lifespan(app):
        assert app.state.watch_status_task is None


@pytest.mark.asyncio
async def test_watch_status_tail_stops_on_shutdown(bus_env, bus_client_calls, test_engine):
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        tail_task = app.state.watch_status_task

    assert tail_task.done()


@pytest.mark.asyncio
async def test_watch_status_failure_leaves_other_bus_tasks_running(
    bus_env, bus_client_calls, test_engine
):
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    with patch(
        "src.core.changes.watch_status_consumer.resolve_start_id",
        side_effect=RuntimeError("no cursor for you"),
    ):
        async with lifespan(app):
            assert app.state.publisher_task is not None
            assert not app.state.publisher_task.done()
            assert app.state.watch_status_task is None


@pytest.mark.asyncio
async def test_trim_allowlist_is_info_changes_only(bus_env, bus_client_calls, test_engine):
    """The drain loop trims info.changes and nothing else (archiver#239).

    content.replicate must never be XTRIMmed (archiver#169): trimming a
    *command* stream deletes commands nobody delivered and orphans the PEL
    entries pointing at them. info.registry's retention rides the publish
    (archiver#141). Pinned as a literal so widening it is deliberate.

    One decision with broker's ``+xtrim`` grant, whose half is pinned by
    CannObserv/broker's
    ``tests/deploy/test_redis_acl.py::test_archiver_trim_grant_is_its_trim_allowlist``
    (broker#55): widen both or neither. The two DLQs broker assigns archiver
    to drain are outside it since CannObserv/broker#59 - the drainer's
    (archiver#238), which disposes with ``XDEL`` and issues no ``XTRIM``;
    they never join this set. Broker's test cites this one by name: renaming
    it breaks that citation.
    """
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    captured: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    with patch("src.core.changes.publisher.run", side_effect=_capture):
        async with lifespan(app):
            pass

    assert captured["trim_topics"] == frozenset({"info.changes"})


@pytest.mark.asyncio
async def test_per_publish_caps_start_empty(bus_env, bus_client_calls, test_engine):
    """The lifespan seeds no per-publish cap; full-set tasks fill their own topic.

    The publish-side half of content.replicate's "never capped" (archiver#169,
    archiver#267), and the half broker cannot hold: the
    ``+xadd ~content.replicate`` grant admits ``XADD ... MAXLEN``, and an ACL
    cannot tell a capped ``XADD`` from a plain one. Pinned as the empty set so
    a command stream seeded into this map is a failing test, not a silent cap.

    Empty since archiver#373 item 4: info.registry's cap comes from its first
    full set, as content.fetch-policy's does (CR 4, archiver#366), so no delta
    drained before a complete set can trim the stream below its floor.
    """
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    seeded: dict = {}

    async def _capture(**kwargs):
        seeded["topics"] = set(kwargs["topic_maxlen"])

    with (
        patch("src.core.changes.publisher.run", side_effect=_capture),
        patch("src.core.changes.registry_snapshot.run", side_effect=_noop),
    ):
        async with lifespan(app):
            pass

    assert seeded["topics"] == set()


@pytest.mark.asyncio
async def test_the_registry_snapshot_fills_the_drains_cap_map(
    bus_env, bus_client_calls, test_engine
):
    """archiver#373 item 4: the snapshot computes info.registry's floored cap and
    hands it to the drain through the very mapping the drain reads per row."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    captured: dict = {}
    handed: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    async def _snapshot(**kwargs):
        handed.update(kwargs)

    with (
        patch("src.core.changes.publisher.run", side_effect=_capture),
        patch("src.core.changes.registry_snapshot.run", side_effect=_snapshot),
    ):
        async with lifespan(app):
            pass

    assert handed["topic_maxlen"] is captured["topic_maxlen"]
    assert "maxlen" not in handed
    # The drain's trim guard cannot read an empty map: the retained topics are
    # declared up front instead (archiver#141, #366).
    assert captured["retained_topics"] == frozenset({"info.registry", "content.fetch-policy"})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "topic", ["info.watch-check", "content.capture", "content.media", "content.process"]
)
async def test_command_streams_are_neither_trimmed_nor_capped(
    bus_env, bus_client_calls, test_engine, topic
):
    """info.watch-check (archiver#370) and content.capture (archiver#380) are
    command streams Archiver issues.

    Named explicitly beside the two literal pins above: neither the XTRIM
    allowlist nor the per-publish cap may ever name them (broker STREAMS.md,
    "never XTRIMmed"), whatever else joins them.
    """
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    captured: dict = {}
    seeded: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)
        seeded["topics"] = set(kwargs["topic_maxlen"])

    with patch("src.core.changes.publisher.run", side_effect=_capture):
        async with lifespan(app):
            pass

    assert topic not in captured["trim_topics"]
    assert topic not in captured["topic_maxlen"]
    assert topic not in seeded["topics"]


@pytest.mark.asyncio
async def test_artifacts_consumer_and_reaper_start_behind_the_gate(
    bus_env, bus_client_calls, test_engine
):
    """Same gate as the revisions consumer: joining a group removes messages
    from it, and the reaper closes the same commands that consumer would."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    bus_env.setenv("ARCHIVER_BUS_CONSUMER", "1")

    async with lifespan(app):
        assert app.state.artifacts_consumer_task is not None
        assert app.state.derived_consumer_task is not None
        assert app.state.replication_reaper_task is not None


@pytest.mark.asyncio
async def test_redis_without_the_gate_starts_neither_artifacts_nor_reaper(
    bus_env, bus_client_calls, test_engine
):
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        assert app.state.artifacts_consumer_task is None
        assert app.state.derived_consumer_task is None
        assert app.state.replication_reaper_task is None


@pytest.mark.asyncio
async def test_no_redis_url_nulls_every_handle(bus_env, test_engine):
    """A dormant path nulls every handle, so a stale value from a previous
    lifespan cannot satisfy an assertion (CR round 2, finding 15).

    **Poisons the handles first** (CR round 4, finding 23). ``app`` is a
    module-level singleton, so ``app.state`` outlives any one lifespan; asserting
    ``is None`` against state nothing ever set passes for the wrong reason and
    proves nothing about the nulling. Seeding a sentinel is what makes each
    assertion a statement about *this* lifespan.

    ``bus_reachability_task`` joins them here because it is now read by two
    tests below, which makes it exactly the kind of handle finding 15 was about:
    left stale, ``await app.state.bus_reachability_task`` would await a previous
    test's completed task and pass.
    """
    for handle in (
        "artifacts_consumer_task",
        "derived_consumer_task",
        "replication_reaper_task",
        "bus_reachability_task",
    ):
        setattr(app.state, handle, "stale-from-a-previous-lifespan")

    async with lifespan(app):
        assert app.state.artifacts_consumer_task is None
        assert app.state.derived_consumer_task is None
        assert app.state.replication_reaper_task is None
        assert app.state.bus_reachability_task is None


@pytest.mark.asyncio
async def test_reaper_runs_without_a_redis_url(bus_env, test_engine):
    """The reaper touches no broker (CR #22).

    It is a database-only safety net, and the case where the bus is
    misconfigured is arguably when stale `requested` rows are most likely — so
    its availability must not depend on ARCHIVER_REDIS_URL.
    """
    bus_env.setenv("ARCHIVER_BUS_CONSUMER", "1")

    async with lifespan(app):
        assert app.state.redis_client is None
        assert app.state.replication_reaper_task is not None


@pytest.mark.asyncio
async def test_reaper_stays_gated_on_the_consumer_flag(bus_env, test_engine):
    """Two sweepers would race to close the same commands."""
    async with lifespan(app):
        assert app.state.replication_reaper_task is None


@pytest.mark.asyncio
async def test_publisher_carries_the_resolved_retention_window(
    bus_env, bus_client_calls, test_engine
):
    """The archiver#189 pruner rides the drain loop, so the knob has to reach
    ``publisher.run``. Unset means the default window, not disabled - an
    unbounded outbox is the failure mode this exists to close."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    bus_env.delenv("ARCHIVER_OUTBOX_RETENTION_DAYS", raising=False)
    captured: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    with patch("src.core.changes.publisher.run", side_effect=_capture):
        async with lifespan(app):
            pass

    assert captured["retention_days"] == DEFAULT_RETENTION_DAYS


@pytest.mark.asyncio
async def test_retention_knob_can_disable_the_pruner(bus_env, bus_client_calls, test_engine):
    """An operator holding rows for a forensic window keeps the publisher."""
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    bus_env.setenv("ARCHIVER_OUTBOX_RETENTION_DAYS", "0")
    captured: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    with patch("src.core.changes.publisher.run", side_effect=_capture):
        async with lifespan(app):
            pass

    assert captured["retention_days"] is None


@pytest.mark.asyncio
async def test_lifespan_builds_its_client_with_the_connection_policy(
    bus_env, bus_client_calls, test_engine
):
    """The policy must reach the real client, not just exist in a module.

    CR finding 1. Every other test here asserts which *tasks* start; none
    asserted how the client they share is *built*. Reverting
    ``bus_client.build_bus_client(redis_url)`` to a bare
    ``RedisAsync.from_url(redis_url)`` left 284 tests green - the whole of
    archiver#193 Phase 1 could be undone without a single failure, which is the
    same defect class as archiver#194's CR round 2 (a guard that reads as
    coverage and cannot fail).

    This is the seam that matters: the module is thoroughly tested in isolation,
    so the only thing left to get wrong is whether production goes through it.
    """
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        pass

    assert bus_client_calls, "the lifespan never built a bus client"
    kwargs = bus_client_calls[0]
    assert kwargs["socket_timeout"] == bus_client.SOCKET_TIMEOUT_SECONDS
    assert kwargs["socket_connect_timeout"] == bus_client.SOCKET_CONNECT_TIMEOUT_SECONDS
    assert kwargs["health_check_interval"] == bus_client.HEALTH_CHECK_INTERVAL_SECONDS
    # redis-py exposes no public accessor for either, so both this file and
    # tests/core/changes/test_bus_client.py read the privates (CR round 2,
    # finding 15). A rename upstream breaks two files, not one.
    assert kwargs["retry"]._retries == bus_client.BUS_RETRIES


@pytest.mark.asyncio
async def test_lifespan_stays_dormant_without_a_url_and_builds_no_client(
    bus_env, bus_client_calls, test_engine
):
    """Dormancy must not construct a client pointed at the default host.

    ``build_bus_client`` refuses an empty URL, but the branch that decides never
    to call it is the lifespan's. Worth pinning from this side too: on the shared
    VM the default host is the production broker, so the cost of the guard being
    the *other* function's job is not recoverable.
    """
    async with lifespan(app):
        pass

    assert bus_client_calls == []


@pytest.mark.asyncio
async def test_client_is_closed_even_when_publisher_init_fails(bus_env, test_engine, monkeypatch):
    """A failure partway through bus init must still close the client.

    Deliberately does **not** take ``bus_client_calls``: it patches the same
    ``from_url`` itself, and stacking ``monkeypatch`` on top of that fixture's
    ``patch`` leaves the mock installed for the rest of the session, because the
    two teardowns are not guaranteed to unwind in the order that requires. That
    escaped a targeted run of this file and only surfaced in the full suite, as
    an unrelated failure in ``test_bus_client.py``.

    CR finding 7. The ``except`` sets ``redis_client = None`` to mean "no
    publisher", and the shutdown close used to key off that same name - so this
    path leaked. It was invisible while ``from_url`` was lazy and nothing had
    connected; the reachability PING added in Phase 1 means a connection may now
    be open when init fails, which is what turns a tidy-looking alias into a real
    leak.
    """
    closed: list[bool] = []

    class _TrackingRedis(fakeredis_aio.FakeRedis):
        async def aclose(self, *a, **k):
            closed.append(True)
            return await super().aclose(*a, **k)

    monkeypatch.setattr(
        "src.core.changes.bus_client.RedisAsync.from_url",
        lambda *_a, **_k: _TrackingRedis(),
    )
    # Fail *after* the client exists, which is the window that leaked.
    monkeypatch.setattr(
        "src.core.changes.publisher.resolve_stream_maxlen",
        lambda _v: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        # Init failed, so the publisher is disowned...
        assert app.state.publisher_task is None

    # ...but the client it had already built is still closed.
    assert closed == [True]


@pytest.mark.asyncio
async def test_unreachable_broker_is_reported_at_error_by_the_lifespan(
    bus_env, test_engine, monkeypatch
):
    """A configured-but-unreachable broker must be loud, end to end.

    CR round 2, finding 11. Round 1 closed the *client policy* half of this
    wiring and left this half open: deleting the
    ``asyncio.create_task(probe_bus_reachable(...))`` line left 592 tests green.
    ``probe_bus_reachable`` is exhaustively covered in isolation, and nothing
    asserted the lifespan ever calls it - so the epic's item 3 could be removed
    whole, and the only symptom would be the silence it exists to prevent.

    Drives it from the outside for that reason: a broker whose ``ping`` fails,
    through the real lifespan, must produce the ERROR line. That covers the
    wiring and the contract together, which testing the function alone cannot.
    """
    errors: list[dict] = []
    monkeypatch.setattr(
        bus_client.logger,
        "error",
        lambda _msg, *a, **k: errors.append(k.get("extra", {})),
    )

    class _UnreachableRedis(fakeredis_aio.FakeRedis):
        async def ping(self, *a, **k):
            raise RedisConnectionError("Error 111 connecting to broker:6379.")

    monkeypatch.setattr(
        "src.core.changes.bus_client.RedisAsync.from_url",
        lambda *_a, **_k: _UnreachableRedis(),
    )
    bus_env.setenv("ARCHIVER_REDIS_URL", "redis://:hunter2@broker:6379/0")

    async with lifespan(app):
        # Await the handle rather than yielding and hoping (CR round 3,
        # finding 18). ``asyncio.sleep(0)`` happened to suffice only because
        # this double's ``ping`` raises without suspending.
        await app.state.bus_reachability_task

    assert len(errors) == 1, "an unreachable broker produced no ERROR line"
    # Redacted at the boundary the operator actually reads (journald).
    assert errors[0]["redis_url"] == "redis://:***@broker:6379/0"
    assert "hunter2" not in repr(errors)


@pytest.mark.asyncio
async def test_reachable_broker_is_reported_at_info_and_not_at_error(
    bus_env, test_engine, monkeypatch
):
    """The other edge: a healthy broker reports success, and does not cry wolf.

    Asserts the INFO line **positively** (CR round 3, finding 17). The first
    version only asserted the absence of an ERROR, which a deleted probe
    satisfies perfectly - verified: with the ``create_task`` line removed, this
    test passed while its failure-side twin failed. An absence is not evidence
    the thing ran, and it was added precisely to be the evidence that the ERROR
    assertion is not satisfiable by a logger that fires unconditionally.
    """
    errors: list[dict] = []
    infos: list[dict] = []
    monkeypatch.setattr(bus_client.logger, "error", lambda *a, **k: errors.append(k))
    monkeypatch.setattr(
        bus_client.logger, "info", lambda _m, *a, **k: infos.append(k.get("extra", {}))
    )
    monkeypatch.setattr(
        "src.core.changes.bus_client.RedisAsync.from_url",
        lambda *_a, **_k: fakeredis_aio.FakeRedis(),
    )
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        assert await app.state.bus_reachability_task is True

    reachable = [i for i in infos if "rtt_ms" in i]
    assert len(reachable) == 1, "a reachable broker produced no INFO line"
    assert reachable[0]["redis_url"] == FAKE_REDIS_URL
    assert errors == []


@pytest.mark.asyncio
async def test_publisher_init_failure_disowns_the_reachability_handle(
    bus_env, test_engine, monkeypatch
):
    """The disown path nulls the probe handle like every other one.

    CR round 4, finding 23: both nullings of this handle were unguarded -
    removing them left 324 tests green. Poisoned first for the reason given on
    the dormant test.

    The *task* is deliberately left running: a broker that is down is worth
    reporting whether or not publisher init also failed, and the two have no
    causal link. Only the handle is disowned, matching its siblings on this path.
    """
    app.state.bus_reachability_task = "stale-from-a-previous-lifespan"

    monkeypatch.setattr(
        "src.core.changes.bus_client.RedisAsync.from_url",
        lambda *_a, **_k: fakeredis_aio.FakeRedis(),
    )
    monkeypatch.setattr(
        "src.core.changes.publisher.resolve_stream_maxlen",
        lambda _v: (_ for _ in ()).throw(RuntimeError("boom")),
    )
    bus_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)

    async with lifespan(app):
        assert app.state.publisher_task is None
        assert app.state.bus_reachability_task is None


@pytest.mark.asyncio
async def test_publisher_start_line_redacts_the_broker_credential(
    bus_env, bus_client_calls, test_engine, monkeypatch
):
    """The publisher's start line must not put the broker password in journald.

    archiver#251. ``bus_client`` redacts on both of its lines; the lifespan's
    own "Outbox publisher started" logged ``redis_url`` raw, so every service
    start wrote the credential to the journal in cleartext - where it stays for
    the whole retention window, readable by anyone who can run ``journalctl``.

    Asserts the redacted value exactly rather than only the password's absence:
    a line that dropped the field entirely would satisfy a bare ``not in``, and
    the field is what names *which* broker the publisher attached to.
    """
    infos: list[dict] = []
    monkeypatch.setattr(main.logger, "info", lambda _m, *a, **k: infos.append(k.get("extra", {})))
    bus_env.setenv("ARCHIVER_REDIS_URL", "redis://archiver:hunter2@broker:6379/0")

    async with lifespan(app):
        pass

    start_lines = [i for i in infos if "redis_url" in i]
    assert len(start_lines) == 1, "the publisher start line did not report a broker"
    assert start_lines[0]["redis_url"] == "redis://archiver:***@broker:6379/0"
    assert "hunter2" not in repr(infos)


# --- content.fetch-policy, unit-only (archiver#366, live since F1 #438) ------


@pytest.fixture
def fp_env(bus_env):
    bus_env.delenv(fetch_policy.PRODUCER_ENV, raising=False)
    return bus_env


@pytest.mark.asyncio
async def test_fetch_policy_stays_dark_without_the_flag(
    fp_env, bus_client_calls, test_engine, caplog
):
    """Redis alone is not authority to produce: only ``archiver.service`` holds
    the flag, and no ACL refuses a second writer (CannObserv/broker#93)."""
    fp_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    app.state.fetch_policy_task = "stale-from-a-previous-lifespan"
    captured: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    with (
        caplog.at_level("INFO"),
        patch("src.core.changes.publisher.run", side_effect=_capture),
        patch("src.core.changes.registry_snapshot.run", side_effect=_noop),
    ):
        async with lifespan(app):
            assert app.state.fetch_policy_task is None

    assert set(captured["topic_maxlen"]) == set()
    assert "content.fetch-policy producer is dark" in caplog.text
    # Since F1 (#438) Watcher produces nowhere; a dev server must not claim it does.
    assert "Watcher" not in caplog.text


@pytest.mark.asyncio
async def test_fetch_policy_flag_starts_the_full_set_and_caps_the_deltas(
    fp_env, bus_client_calls, test_engine
):
    fp_env.setenv("ARCHIVER_REDIS_URL", FAKE_REDIS_URL)
    fp_env.setenv(fetch_policy.PRODUCER_ENV, "1")
    captured: dict = {}
    handed: dict = {}

    async def _capture(**kwargs):
        captured.update(kwargs)

    async def _full_set(**kwargs):
        handed.update(kwargs)

    with (
        patch("src.core.changes.publisher.run", side_effect=_capture),
        patch("src.core.changes.registry_snapshot.run", side_effect=_noop),
        patch("src.core.changes.fetch_policy_snapshot.run", side_effect=_full_set),
    ):
        async with lifespan(app):
            assert app.state.fetch_policy_task is not None

    # Retention rides the XADD; the +xadd-only grant forbids XTRIM (broker#93).
    assert captured["trim_topics"] == frozenset({"info.changes"})
    # CR 4: no cap until a complete set computes one. A delta drained before
    # the first set carries no MAXLEN, so it can never trim below the floor;
    # the full-set task fills the very mapping the drain reads.
    assert set(captured["topic_maxlen"]) == set()
    assert handed["topic_maxlen"] is captured["topic_maxlen"]


@pytest.mark.asyncio
async def test_fetch_policy_flag_without_a_bus_is_an_error(fp_env, test_engine, caplog):
    """No bus, no tick: say it once, loudly, at startup."""
    fp_env.setenv(fetch_policy.PRODUCER_ENV, "1")
    app.state.fetch_policy_task = "stale-from-a-previous-lifespan"

    async with lifespan(app):
        assert app.state.fetch_policy_task is None

    errors = [
        r for r in caplog.records if r.levelname == "ERROR" and "content.fetch-policy" in r.message
    ]
    assert len(errors) == 1
