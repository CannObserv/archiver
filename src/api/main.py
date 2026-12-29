"""Archiver service — FastAPI application entry point."""

import asyncio
import os
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from importlib.metadata import version as _package_version

from co_core_aio.bus import AsyncBusPublisher
from co_core_aio.fetch import AsyncFetchDriver
from fastapi import APIRouter, Depends, FastAPI
from redis.asyncio import Redis as RedisAsync
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.api.deps import require_api_key
from src.api.errors import EnvelopeResponse, register_error_handlers
from src.api.routes.domains import router as domains_router
from src.api.routes.health import router as health_router
from src.api.routes.identifier_types import router as identifier_types_router
from src.api.routes.info_items import router as info_items_router
from src.api.routes.info_sources import router as info_sources_router
from src.api.routes.media_preservations import router as media_preservations_router
from src.api.routes.notification_subscriptions import router as notification_subscriptions_router
from src.api.routes.processing_requests import router as processing_requests_router
from src.api.routes.rep_specs import router as rep_specs_router
from src.api.routes.replication import router as replication_router
from src.api.routes.retrievals import router as retrievals_router
from src.api.routes.source_revisions import router as source_revisions_router
from src.api.routes.temporal_profiles import router as temporal_profiles_router
from src.api.routes.tools import router as tools_router
from src.core import alignment_reader, capture_reader, liveness
from src.core.alignment_reader import announced_alignment_reader
from src.core.build import build_id
from src.core.capture_reader import announced_capture_reader
from src.core.changes import (
    artifacts_consumer,
    bus_client,
    derived_consumer,
    fetch_policy_snapshot,
    outbox_prune,
    registry_snapshot,
    replication_reaper,
    watch_events_consumer,
    watch_status_consumer,
)
from src.core.changes import consumer as revisions_consumer
from src.core.changes import publisher as outbox_publisher
from src.core.database import get_engine
from src.core.db_safety import (
    ALLOW_PRODUCTION_DB_ENV,
    ProductionDatabaseRefused,
    assert_production_db_allowed,
)
from src.core.logging import configure_logging, get_logger
from src.core.notifications import drain as notification_drain
from src.core.notifications import reminders as notification_reminders
from src.core.notifications.cutover import CutoverRefused, announce_cutover, resolve_cutover
from src.core.notifications.diff_loader import announced_text_reader
from src.core.notifications.reminders import NOTIFY_RETENTION_ENV, RENOTIFY_INTERVAL_ENV
from src.core.notifier.client import Notifier, announce
from src.core.notifier.gate import NotifierRefused, resolve
from src.core.power_map import power_map_from_env
from src.core.public_base_url import PUBLIC_BASE_URL_ENV, public_base_url
from src.core.services import fetch_policy
from src.dashboard.main import register_dashboard

configure_logging()
logger = get_logger(__name__)


def _bus_task_exit_logger(label: str, stop_event: asyncio.Event) -> Callable[[asyncio.Task], None]:
    """Build a done-callback that reports a bus task ending on its own.

    Without one, a task that dies on its first tick is silent: nothing awaits it
    until the lifespan's shutdown handler, which swallows the exception, so the
    service runs to completion looking healthy while nothing is publishing or
    consuming (CR round 1, finding 1).

    ``stop_event`` is what separates "we asked it to stop" from "it stopped".
    Cancellation covers the usual shutdown, but a loop that observes the stop
    event and returns cleanly is *also* an expected exit — and deciding that from
    the task alone would depend on there being no ``await`` between
    ``stop_event.set()`` and ``task.cancel()`` below, which is far too subtle a
    thing for a future edit to preserve by accident (CR round 2, finding 18).
    """

    def _log(task: asyncio.Task) -> None:
        if task.cancelled():
            return
        exc = task.exception()
        if exc is not None:
            logger.error("Bus task exited with an error", extra={"task": label}, exc_info=exc)
        elif stop_event.is_set():
            logger.info("Bus task stopped", extra={"task": label})
        else:
            logger.warning("Bus task exited unexpectedly", extra={"task": label})

    return _log


#: The continuous bus loops the liveness heartbeat reads progress from
#: (archiver#297). Which of them a process expects is decided in the lifespan.
_LIVENESS_LOOPS = (
    "publisher",
    "revisions_consumer",
    "artifacts_consumer",
    "derived_consumer",
    "watch_events_consumer",
    "watch_status_tail",
)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Set up shared resources for the process lifetime.

    - Refuses to serve a production database unless the caller opted in via
      ``ARCHIVER_ALLOW_PRODUCTION_DB=1`` (only ``deploy/archiver.service``
      does).  Launch-path-independent backstop for the 2026-07-18 incident —
      see ``src.core.db_safety``.
    - Builds a single shared ``AsyncFetchDriver`` (shared ``httpx.AsyncClient``
      connection pool) for tool routes.
    - Optionally starts the outbox publisher background task when
      ``ARCHIVER_REDIS_URL`` is set in the environment.  When the variable is
      absent the publisher is skipped silently so the service starts without a
      Redis dependency in dev/test environments.
    - Optionally starts the ``content.revisions`` consumer, which additionally
      requires ``ARCHIVER_BUS_CONSUMER=1``.  Producing from a stray process is
      noisy; consuming *removes* messages from a production consumer group, so
      that one gets an explicit opt-in only ``deploy/archiver.service`` sets
      (archiver#139).
    - Optionally starts the ``info.watch-status`` tail (archiver#151), gated on
      the Redis URL alone — deliberately **not** on ``ARCHIVER_BUS_CONSUMER``.
      That gate exists because a group consumer removes messages from
      production's PEL; a groupless tail removes nothing, so a stray tail is
      harmless.
    - Optionally starts the ``content.fetch-policy`` full set (archiver#366)
      when ``ARCHIVER_FETCH_POLICY_PRODUCER`` is also set, which only
      ``deploy/archiver.service`` does (since flip F1, archiver#438): a second
      producer is nothing an ACL refuses.
    - Optionally starts the liveness heartbeat (archiver#297) when
      ``CO_ARCHIVER_LIVE_MONITOR_ID`` and the ``status-checkin-key`` credential
      are both present, which only ``deploy/archiver.service`` provides. It
      checks in to Status only while every expected bus loop is progressing.
    - Builds the one Notifier client (archiver#368) when the gate allows, and
      refuses to start on any half-configuration. See ``src.core.notifier.gate``.
    - Notifications (archiver#369): resolves the cutover instant T
      (``ARCHIVER_NOTIFY_CUTOVER_AT``; unset is shadow, and T without Notifier
      refuses startup), then starts the ``archiver.watch-events`` consumer
      (Redis + ``ARCHIVER_BUS_CONSUMER``), the error-reminder timer
      (``ARCHIVER_BUS_CONSUMER``, the reaper's rule) and the drain (a Notifier
      client). All three start last, after T and the text reader are bound.
    """
    # Before any resource is built or any request is served.
    try:
        assert_production_db_allowed(
            os.environ.get("ARCHIVER_DATABASE_URL") or os.environ.get("DATABASE_URL") or "",
            allow_flag=os.environ.get(ALLOW_PRODUCTION_DB_ENV),
        )
    except ProductionDatabaseRefused as e:
        # Log before re-raising: under systemd the bare exception surfaces in
        # journalctl as a lifespan traceback, burying the actionable text.
        logger.critical("Refusing to start: %s", e)
        raise

    # --- The Notifier gate (archiver#368) ---
    # Also before any resource is built: a URL without ARCHIVER_NOTIFIER_ENABLED=1,
    # or the flag without a URL or key, refuses startup. Neither is dormant. The
    # client itself is built last, just before serving, so a failure in between
    # leaves no pool open (CR 5). No Notifier call: an outage must not stop the
    # registry.
    try:
        notifier_config = resolve(os.environ)
    except NotifierRefused as e:
        logger.critical("Notifier: %s", e)
        raise
    announce(notifier_config)
    # The cutover instant (archiver#369 D3), judged beside the gate it needs.
    try:
        cutover = resolve_cutover(os.environ, notifier_configured=notifier_config is not None)
    except CutoverRefused as e:
        logger.critical("Notify cutover: %s", e)
        raise
    announce_cutover(cutover)

    app.state.fetch_driver = AsyncFetchDriver()

    # --- Optional Power Map client (archiver#304) ---
    # ARCHIVER_POWER_MAP_API_KEY unset means dormant: linking an org answers
    # 503 "Power Map not configured" and rendering is unaffected, since it reads
    # only the local pm_organizations snapshot.
    app.state.power_map = power_map_from_env()
    logger.info(
        "Power Map %s",
        f"configured at {app.state.power_map.base_url}"
        if app.state.power_map
        else "not configured",
    )

    # --- Optional liveness heartbeat (archiver#297), part 1 ---
    # Resolved before the bus loops so each can be handed the progress it
    # stamps. ``None`` everywhere but the unit, and then no loop stamps at all.
    liveness_post = liveness.poster_from_env(os.environ)
    stamps: dict[str, liveness.LoopProgress] = (
        {name: liveness.LoopProgress() for name in _LIVENESS_LOOPS} if liveness_post else {}
    )
    liveness_task: asyncio.Task | None = None

    # --- Optional outbox publisher ---
    redis_url = os.environ.get("ARCHIVER_REDIS_URL")
    redis_client: RedisAsync | None = None
    client_to_close: RedisAsync | None = None
    # The client to close at shutdown, tracked separately from the one the bus
    # tasks use (CR finding 7). The ``except`` below sets ``redis_client = None``
    # to signal "no publisher", and the close in ``finally`` used to key off that
    # same name - so a failure partway through init leaked the client. Harmless
    # while ``from_url`` was lazy and nothing had connected; the reachability
    # PING now means something has.
    stop_event: asyncio.Event | None = None
    pub_task: asyncio.Task | None = None
    consumer_task: asyncio.Task | None = None
    artifacts_task: asyncio.Task | None = None
    derived_task: asyncio.Task | None = None
    reaper_task: asyncio.Task | None = None
    reaper_stop_event: asyncio.Event | None = None
    snapshot_task: asyncio.Task | None = None
    fetch_policy_task: asyncio.Task | None = None
    fetch_policy_on = fetch_policy.producer_enabled()
    watch_status_task: asyncio.Task | None = None
    reachability_task: asyncio.Task | None = None

    if redis_url:
        try:
            # Explicit connection policy (archiver#193 Phase 1). The bare
            # ``from_url`` this replaces was safe only because the broker was on
            # loopback; see src/core/changes/bus_client.py for why the timeout
            # floor is the longest blocking read rather than a nerve-setting.
            redis_client = bus_client.build_bus_client(redis_url)
            client_to_close = redis_client
            # Say once, at ERROR, whether the configured broker actually
            # answers. ``from_url`` is lazy, so nothing below would otherwise
            # notice an unreachable broker: the publisher would be scheduled, the
            # first failure would land inside a loop that correctly treats it as
            # transient, and a misconfiguration would be indistinguishable from
            # an idle cluster. Detached because the worst case is
            # ``bus_client.WORST_CASE_CONNECT_SECONDS`` of waiting, and the
            # dashboard must not be unavailable because the bus is.
            #
            # Alone among the bus tasks it takes no ``_bus_task_exit_logger``
            # (CR finding 8). That callback reports a loop that *exited* when it
            # should still be running; this one is a single PING that is
            # supposed to finish, and it cannot raise - so the callback would
            # have nothing to say and its presence would imply otherwise.
            reachability_task = asyncio.create_task(
                bus_client.probe_bus_reachable(redis_client, redis_url)
            )
            # Published like its six siblings (CR round 3, finding 18). Not
            # decoration: without a handle, the only way to observe the probe
            # from outside is to yield the loop and hope it ran, which holds
            # today only because the test double's ``ping`` raises without
            # suspending. A fake that awaits anything first turns that into a
            # flake rather than a failure. An awaitable handle is deterministic.
            app.state.bus_reachability_task = reachability_task
            session_factory = async_sessionmaker(bind=get_engine(), expire_on_commit=False)
            stop_event = asyncio.Event()
            # Operator-side stream cap (archiver#109): with no consumer yet,
            # info.changes accumulates, so the drain loop periodically XTRIMs it.
            # Resolved defensively — a malformed knob degrades trimming, never
            # disables the publisher (it would be swallowed by the except below).
            stream_maxlen = outbox_publisher.resolve_stream_maxlen(
                os.environ.get("ARCHIVER_REDIS_STREAM_MAXLEN")
            )
            # The drain loop publishes via the shared co-core bus driver; it
            # borrows the long-lived redis client (injection-only, never closes
            # it — the lifespan owns aclose below), and reuses it for the XTRIM.
            # info.registry retention is a consumer contract riding each publish
            # (replay-from-0-0 stream), so the topic is excluded from the global
            # XTRIM loop and its deltas carry their own maxlen (archiver#141),
            # set by its full-set task below (archiver#373 item 4).
            # Published-row retention (archiver#189), resolved with the same
            # defensiveness as the trim cap: a malformed window degrades to the
            # default rather than taking the publisher down with it.
            retention_days = outbox_prune.resolve_retention_days(
                os.environ.get("ARCHIVER_OUTBOX_RETENTION_DAYS")
            )
            # Per-publish caps, read by the drain per row. info.registry
            # (archiver#373 item 4) and content.fetch-policy (archiver#366) each
            # get their entry from their full-set task, after each complete
            # set: only a complete set may compute the floor. A delta drained
            # before the first one carries no MAXLEN - a few extra entries,
            # never a trim below RETAINED_FULL_SETS sets (CR 4).
            topic_maxlen: dict[str, int] = {}
            pub_task = asyncio.create_task(
                outbox_publisher.run(
                    session_factory=session_factory,
                    publisher=AsyncBusPublisher(redis_client),
                    stop_event=stop_event,
                    redis_client=redis_client,
                    stream_maxlen=stream_maxlen,
                    # An allowlist (archiver#239), one decision with broker's
                    # `+xtrim` grant: ~info.changes alone (CannObserv/broker#59
                    # cut the two DLQs), pinned by broker's
                    # test_archiver_trim_grant_is_its_trim_allowlist
                    # (CannObserv/broker#55). The DLQs are the drainer's
                    # (archiver#238, XDEL only), never this set's. Absent by
                    # design: info.registry carries retention on each publish
                    # (archiver#141); and a *command* stream must never be
                    # capped by its producer (archiver#169) — an XTRIM on
                    # content.replicate deletes commands Replicator's group has
                    # not delivered and orphans the PEL entries naming them.
                    # Nor is it in topic_maxlen, the cap broker's ACL cannot
                    # refuse. maxmemory is its only bound until archiver#267's
                    # trigger fires (docs/BUS.md, content.replicate).
                    # content.fetch-policy is absent too: its grant is +xadd
                    # only (CannObserv/broker#93), so its cap rides the XADD.
                    trim_topics=frozenset({outbox_publisher.CHANGE_STREAM_TOPIC}),
                    topic_maxlen=topic_maxlen,
                    # Declared, not read off topic_maxlen, which is empty until
                    # each full-set task's first set: the trim guard above
                    # needs them from the first pass (archiver#373 item 4).
                    retained_topics=frozenset(
                        {registry_snapshot.INFO_REGISTRY_TOPIC, fetch_policy.FETCH_POLICY_TOPIC}
                    ),
                    retention_days=retention_days,
                    progress=stamps.get("publisher"),
                )
            )
            pub_task.add_done_callback(_bus_task_exit_logger("outbox_publisher", stop_event))
            app.state.redis_client = redis_client
            app.state.publisher_task = pub_task
            app.state.publisher_stop_event = stop_event
            # Redacted like bus_client's two lines (archiver#251): this one
            # ran at every service start, so the raw form put the broker
            # credential in journald for the whole retention window.
            logger.info(
                "Outbox publisher started",
                extra={"redis_url": bus_client.redact_url(redis_url)},
            )

            # --- Registry snapshot timer (archiver#141) ---
            # Shares the publisher's client and stop event; its own task so a
            # snapshot failure never touches the outbox drain. Publishes a full
            # set at startup, then hourly (configurable). No retry — the next
            # period is the repair, per the streams table's durability column.
            snapshot_trigger = asyncio.Event()
            snapshot_task = asyncio.create_task(
                registry_snapshot.run(
                    session_factory=session_factory,
                    publisher=AsyncBusPublisher(redis_client),
                    interval=registry_snapshot.resolve_snapshot_interval(
                        os.environ.get("ARCHIVER_REGISTRY_SNAPSHOT_INTERVAL")
                    ),
                    topic_maxlen=topic_maxlen,
                    stop_event=stop_event,
                    trigger=snapshot_trigger,
                )
            )
            snapshot_task.add_done_callback(_bus_task_exit_logger("registry_snapshot", stop_event))
            app.state.registry_snapshot_task = snapshot_task
            app.state.registry_snapshot_trigger = snapshot_trigger

            # --- content.fetch-policy full set (archiver#366), unit-only (F1, #438) ---
            # Same client and stop event as the snapshot. A full set at
            # startup, then every five minutes (broker mirrors the period).
            if fetch_policy_on:
                fetch_policy_task = asyncio.create_task(
                    fetch_policy_snapshot.run(
                        session_factory=session_factory,
                        publisher=AsyncBusPublisher(redis_client),
                        stop_event=stop_event,
                        topic_maxlen=topic_maxlen,
                    )
                )
                fetch_policy_task.add_done_callback(
                    _bus_task_exit_logger("fetch_policy", stop_event)
                )
                logger.info("content.fetch-policy producer started")
            app.state.fetch_policy_task = fetch_policy_task
        except Exception:
            logger.exception("Failed to initialise outbox publisher; skipping")
            redis_client = None
            app.state.redis_client = None
            app.state.publisher_task = None
            app.state.publisher_stop_event = None
            app.state.registry_snapshot_task = None
            app.state.registry_snapshot_trigger = None
            app.state.fetch_policy_task = None
            # The task keeps running to its ERROR line - a broker that is down
            # is exactly what an operator needs told, and init failing for some
            # *other* reason does not make that less true. Only the handle is
            # disowned, to match every other one on this path.
            app.state.bus_reachability_task = None

        # --- Optional content.revisions consumer (archiver#139) ---
        # Gated separately from the publisher and started in its own try, so a
        # consumer that cannot start leaves the publisher running. It shares the
        # publisher's Redis client and stop event: one broker connection pool,
        # one shutdown signal.
        gate = os.environ.get("ARCHIVER_BUS_CONSUMER")
        if redis_client is not None and revisions_consumer.consumer_enabled(gate):
            try:
                consumer_task = asyncio.create_task(
                    revisions_consumer.run(
                        session_factory=async_sessionmaker(
                            bind=get_engine(), expire_on_commit=False
                        ),
                        consumer=revisions_consumer.build_consumer(redis_client),
                        stop_event=stop_event,
                        progress=stamps.get("revisions_consumer"),
                    )
                )
                consumer_task.add_done_callback(
                    _bus_task_exit_logger("revisions_consumer", stop_event)
                )
                app.state.revisions_consumer_task = consumer_task
                logger.info(
                    "content.revisions consumer task scheduled",
                    extra={"group": revisions_consumer.CONSUMER_GROUP},
                )
            except Exception:
                logger.exception("Failed to initialise content.revisions consumer; skipping")
                app.state.revisions_consumer_task = None
        else:
            app.state.revisions_consumer_task = None
            logger.info(
                "content.revisions consumer disabled",
                extra={"reason": "gate" if redis_client is not None else "no_redis_client"},
            )

        # --- Optional content.artifacts consumer (archiver#170) ---
        # The return leg of content.replicate: replication_complete is what
        # writes info_item_rep_specs.public_url. Same gate and same reasoning as
        # the revisions consumer — joining a group removes messages from it, so a
        # stray process must not.
        if redis_client is not None and artifacts_consumer.consumer_enabled(gate):
            try:
                artifacts_task = asyncio.create_task(
                    artifacts_consumer.run(
                        session_factory=async_sessionmaker(
                            bind=get_engine(), expire_on_commit=False
                        ),
                        consumer=artifacts_consumer.build_consumer(redis_client),
                        stop_event=stop_event,
                        progress=stamps.get("artifacts_consumer"),
                    )
                )
                artifacts_task.add_done_callback(
                    _bus_task_exit_logger("artifacts_consumer", stop_event)
                )
                app.state.artifacts_consumer_task = artifacts_task
                logger.info(
                    "content.artifacts consumer task scheduled",
                    extra={"group": artifacts_consumer.CONSUMER_GROUP},
                )
            except Exception:
                logger.exception("Failed to initialise content.artifacts consumer; skipping")
                app.state.artifacts_consumer_task = None
        else:
            app.state.artifacts_consumer_task = None
            logger.info(
                "content.artifacts consumer disabled",
                extra={"reason": "gate" if redis_client is not None else "no_redis_client"},
            )

        # --- Optional content.derived consumer (archiver#662 slice C) ---
        # The return leg of content.process. Same gate as the artifacts consumer,
        # and started whatever ARCHIVER_PROCESSING_ISSUANCE says: the group is
        # created at ``$`` here, so it exists before the first command is sent.
        if redis_client is not None and derived_consumer.consumer_enabled(gate):
            try:
                derived_task = asyncio.create_task(
                    derived_consumer.run(
                        session_factory=async_sessionmaker(
                            bind=get_engine(), expire_on_commit=False
                        ),
                        consumer=derived_consumer.build_consumer(redis_client),
                        stop_event=stop_event,
                        progress=stamps.get("derived_consumer"),
                    )
                )
                derived_task.add_done_callback(
                    _bus_task_exit_logger("derived_consumer", stop_event)
                )
                app.state.derived_consumer_task = derived_task
                logger.info(
                    "content.derived consumer task scheduled",
                    extra={"group": derived_consumer.CONSUMER_GROUP},
                )
            except Exception:
                logger.exception("Failed to initialise content.derived consumer; skipping")
                app.state.derived_consumer_task = None
        else:
            app.state.derived_consumer_task = None
            logger.info(
                "content.derived consumer disabled",
                extra={"reason": "gate" if redis_client is not None else "no_redis_client"},
            )

        # --- info.watch-status tail (archiver#151) ---
        # Groupless: no PEL, no gate beyond the Redis URL. Its own try so a
        # tail that cannot start leaves the publisher and group consumer
        # running; shares their client and stop event.
        if redis_client is not None:
            try:
                ws_session_factory = async_sessionmaker(bind=get_engine(), expire_on_commit=False)
                start_id = await watch_status_consumer.resolve_start_id(ws_session_factory)
                watch_status_task = asyncio.create_task(
                    watch_status_consumer.run(
                        session_factory=ws_session_factory,
                        reader=watch_status_consumer.build_reader(redis_client, start_id=start_id),
                        stop_event=stop_event,
                        progress=stamps.get("watch_status_tail"),
                    )
                )
                watch_status_task.add_done_callback(
                    _bus_task_exit_logger("watch_status_tail", stop_event)
                )
                app.state.watch_status_task = watch_status_task
                logger.info("info.watch-status tail task scheduled", extra={"start_id": start_id})
            except Exception:
                logger.exception("Failed to initialise info.watch-status tail; skipping")
                app.state.watch_status_task = None
        else:
            app.state.watch_status_task = None
    else:
        # Every dormant path nulls *both* handles. Leaving app.state.publisher_task
        # set from a previous lifespan made it describe a publisher that is not
        # running, and made two lifespan assertions satisfiable by a stale value
        # (CR round 2, finding 15).
        app.state.redis_client = None
        app.state.publisher_task = None
        app.state.publisher_stop_event = None
        app.state.revisions_consumer_task = None
        app.state.registry_snapshot_task = None
        app.state.registry_snapshot_trigger = None
        app.state.fetch_policy_task = None
        app.state.watch_status_task = None
        app.state.artifacts_consumer_task = None
        app.state.derived_consumer_task = None
        app.state.bus_reachability_task = None
        logger.info("ARCHIVER_REDIS_URL not set — outbox publisher and bus consumers disabled")

    # One line either way, so the journal says whether this process produces.
    if not fetch_policy_on:
        logger.info(
            "content.fetch-policy producer is dark (%s unset; this process does not publish)",
            fetch_policy.PRODUCER_ENV,
        )
    elif app.state.fetch_policy_task is None:
        logger.error(
            "content.fetch-policy producer is enabled but has no bus; nothing is published "
            "and Replicator paces every host at its own default"
        )

    # --- Replication reaper (archiver#170, MUST-6) ---
    # Outside the Redis branch on purpose: it touches no broker at all. A command
    # that produced no fact is detected by *absence*, from the database alone, and
    # the case where the bus is misconfigured is exactly when stale `requested`
    # rows are most likely (CR #22). Still gated on ARCHIVER_BUS_CONSUMER, because
    # two processes sweeping would race to close the same commands — the same
    # authority question the group consumers answer, for the same reason.
    if artifacts_consumer.consumer_enabled(os.environ.get("ARCHIVER_BUS_CONSUMER")):
        try:
            # Its own stop event when the publisher has none: a bus-dormant
            # process still gets an orderly shutdown.
            reaper_stop_event = stop_event or asyncio.Event()
            reaper_task = asyncio.create_task(
                replication_reaper.run(
                    session_factory=async_sessionmaker(bind=get_engine(), expire_on_commit=False),
                    stop_event=reaper_stop_event,
                    interval=replication_reaper.resolve_interval(
                        os.environ.get("ARCHIVER_REPLICATION_REAP_INTERVAL")
                    ),
                    horizon=replication_reaper.resolve_horizon(
                        os.environ.get("ARCHIVER_REPLICATION_REAP_HORIZON")
                    ),
                    media_horizon=replication_reaper.resolve_media_horizon(
                        os.environ.get("ARCHIVER_MEDIA_REAP_HORIZON")
                    ),
                )
            )
            reaper_task.add_done_callback(
                _bus_task_exit_logger("replication_reaper", reaper_stop_event)
            )
            app.state.replication_reaper_task = reaper_task
        except Exception:
            logger.exception("Failed to initialise the replication reaper; skipping")
            app.state.replication_reaper_task = None
    else:
        app.state.replication_reaper_task = None

    app.state.liveness_task = liveness_task
    app.state.notifier = Notifier(notifier_config) if notifier_config is not None else None
    # The processor-text reader (archiver#367 D4): built last, like the Notifier
    # client, and degrade-don't-refuse. No GCS request here.
    app.state.text_reader = announced_text_reader(os.environ)
    # The capture image reader (archiver#380 D4): the same posture, its own
    # identity, the captures bucket alone. No GCS request here.
    app.state.capture_reader = announced_capture_reader(os.environ)
    capture_reader.bind(app.state.capture_reader)
    # The processing output reader (archiver#662 slice C): its own identity, the
    # processor bucket's output addresses alone. No GCS request here.
    app.state.alignment_reader = announced_alignment_reader(os.environ)
    alignment_reader.bind(app.state.alignment_reader)
    _announce_links()

    # --- Notifications (archiver#369): the consumer, the timer, the drain ---
    # Last, after the Notifier client and the text reader: the consumer decides a
    # fact with T and the reader, so both are bound before it reads anything.
    watch_events_consumer.bind_context(
        watch_events_consumer.DispatchContext(cutover=cutover, text_reader=app.state.text_reader)
    )
    consumers_gate = os.environ.get("ARCHIVER_BUS_CONSUMER")
    # Their own stop event when the bus has none, as the reaper's.
    notify_stop_event = stop_event or asyncio.Event()
    watch_events_task: asyncio.Task | None = None
    reminder_task: asyncio.Task | None = None
    drain_task: asyncio.Task | None = None
    if redis_client is not None and watch_events_consumer.consumer_enabled(consumers_gate):
        try:
            watch_events_task = asyncio.create_task(
                watch_events_consumer.run(
                    session_factory=async_sessionmaker(bind=get_engine(), expire_on_commit=False),
                    consumer=watch_events_consumer.build_consumer(redis_client),
                    stop_event=notify_stop_event,
                    progress=stamps.get("watch_events_consumer"),
                )
            )
            watch_events_task.add_done_callback(
                _bus_task_exit_logger("watch_events_consumer", notify_stop_event)
            )
            logger.info(
                "info.watch-events consumer task scheduled",
                extra={"group": watch_events_consumer.CONSUMER_GROUP},
            )
        except Exception:
            logger.exception("Failed to initialise info.watch-events consumer; skipping")
            watch_events_task = None
    if watch_events_consumer.consumer_enabled(consumers_gate):
        try:
            reminder_task = asyncio.create_task(
                notification_reminders.run(
                    session_factory=async_sessionmaker(bind=get_engine(), expire_on_commit=False),
                    stop_event=notify_stop_event,
                    cutover=cutover,
                    interval=notification_reminders.resolve_renotify_interval(
                        os.environ.get(RENOTIFY_INTERVAL_ENV)
                    ),
                    retention_days=notification_reminders.resolve_retention_days(
                        os.environ.get(NOTIFY_RETENTION_ENV)
                    ),
                )
            )
            reminder_task.add_done_callback(
                _bus_task_exit_logger("notification_reminders", notify_stop_event)
            )
        except Exception:
            logger.exception("Failed to initialise the error reminder timer; skipping")
            reminder_task = None
    if app.state.notifier is not None:
        try:
            drain_task = asyncio.create_task(
                notification_drain.run(
                    session_factory=async_sessionmaker(bind=get_engine(), expire_on_commit=False),
                    notifier=app.state.notifier,
                    stop_event=notify_stop_event,
                )
            )
            drain_task.add_done_callback(
                _bus_task_exit_logger("notification_drain", notify_stop_event)
            )
        except Exception:
            logger.exception("Failed to initialise the notification drain; skipping")
            drain_task = None
    app.state.watch_events_consumer_task = watch_events_task
    app.state.notification_reminder_task = reminder_task
    app.state.notification_drain_task = drain_task

    # --- Optional liveness heartbeat (archiver#297), part 2 ---
    # Last, so it reads every handle above. The publisher is expected whenever
    # liveness is on: only the unit turns it on, and production without a bus
    # is broken, so a missing handle is silence rather than a vacuous ok.
    if liveness_post is not None:
        consumers_on = artifacts_consumer.consumer_enabled(os.environ.get("ARCHIVER_BUS_CONSUMER"))
        loops: dict[str, tuple[asyncio.Task | None, liveness.LoopProgress]] = {
            "publisher": (pub_task, stamps["publisher"]),
        }
        tasks: dict[str, asyncio.Task | None] = {}
        if redis_url:
            loops["watch_status_tail"] = (watch_status_task, stamps["watch_status_tail"])
            tasks["registry_snapshot"] = snapshot_task
            if fetch_policy_on:
                tasks["fetch_policy"] = fetch_policy_task
        if consumers_on:
            loops["revisions_consumer"] = (consumer_task, stamps["revisions_consumer"])
            loops["artifacts_consumer"] = (artifacts_task, stamps["artifacts_consumer"])
            loops["derived_consumer"] = (derived_task, stamps["derived_consumer"])
            tasks["replication_reaper"] = reaper_task
            tasks["notification_reminders"] = reminder_task
            if redis_url:
                loops["watch_events_consumer"] = (
                    watch_events_task,
                    stamps["watch_events_consumer"],
                )
        if app.state.notifier is not None:
            tasks["notification_drain"] = drain_task
        try:
            build = build_id() or "unknown"
        except OSError:  # informational only: never worth a failed start
            build = "unknown"
        liveness_task = asyncio.create_task(
            liveness.Heartbeat(
                liveness.Gate(loops=loops, tasks=tasks), liveness_post, build=build
            ).run()
        )
    app.state.liveness_task = liveness_task

    try:
        yield
    finally:
        # The heartbeat first: a check-in taken while the loops wind down would
        # report a service that is stopping.
        if liveness_task is not None:
            liveness_task.cancel()
            try:
                await liveness_task
            except asyncio.CancelledError:
                pass
        # Then the bus tasks — they watch the same stop event, and the
        # reaper watches its own when the bus is dormant.
        if stop_event is not None:
            stop_event.set()
        if reaper_stop_event is not None:
            reaper_stop_event.set()
        if notify_stop_event is not stop_event:
            notify_stop_event.set()
        for task in (
            watch_events_task,
            reminder_task,
            drain_task,
            pub_task,
            consumer_task,
            snapshot_task,
            fetch_policy_task,
            watch_status_task,
            artifacts_task,
            derived_task,
            reaper_task,
            reachability_task,
        ):
            if task is None:
                continue
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass
        if client_to_close is not None:
            await client_to_close.aclose()
        # Then close the fetch driver and the Power Map pool
        await app.state.fetch_driver.aclose()
        if app.state.power_map is not None:
            await app.state.power_map.aclose()
        if app.state.notifier is not None:
            await app.state.notifier.aclose()
        watch_events_consumer.bind_context(watch_events_consumer.DispatchContext())
        if app.state.text_reader is not None:
            app.state.text_reader.close()
        capture_reader.bind(None)
        if app.state.capture_reader is not None:
            app.state.capture_reader.close()
        alignment_reader.bind(None)
        if app.state.alignment_reader is not None:
            app.state.alignment_reader.close()


def _announce_links() -> None:
    """Which origin notification and API links point at, or that there are none (#367)."""
    base = public_base_url()
    if base:
        logger.info("links point at %s", base)
    else:
        logger.info("%s unset or not an origin: no links", PUBLIC_BASE_URL_ENV)


app = FastAPI(title="archiver", version=_package_version("archiver"), lifespan=lifespan)
register_error_handlers(app)

v1_router = APIRouter(
    prefix="/api/v1",
    dependencies=[Depends(require_api_key)],
    responses={
        400: {"model": EnvelopeResponse, "description": "Bad request (envelope)."},
        401: {"model": EnvelopeResponse, "description": "Auth required (envelope)."},
        403: {
            "model": EnvelopeResponse,
            "description": (
                "Forbidden (envelope): no X-API-Key, or the key's scope is below the "
                "operation's x-api-key-scope, when data names required_scope and key_scope."
            ),
        },
        404: {"model": EnvelopeResponse, "description": "Not found (envelope)."},
        409: {"model": EnvelopeResponse, "description": "Conflict (envelope)."},
        422: {"model": EnvelopeResponse, "description": "Validation failed (envelope)."},
        500: {"model": EnvelopeResponse, "description": "Internal error (envelope)."},
    },
)
v1_router.include_router(domains_router)
v1_router.include_router(identifier_types_router)
v1_router.include_router(info_items_router)
v1_router.include_router(info_sources_router)
v1_router.include_router(media_preservations_router)
v1_router.include_router(processing_requests_router)
v1_router.include_router(replication_router)
v1_router.include_router(retrievals_router)
v1_router.include_router(notification_subscriptions_router)
v1_router.include_router(rep_specs_router)
v1_router.include_router(source_revisions_router)
v1_router.include_router(temporal_profiles_router)
v1_router.include_router(tools_router)

app.include_router(v1_router)
app.include_router(health_router)
register_dashboard(app)
