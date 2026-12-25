# archiver - change-bus contracts

Everything Archiver puts on the Redis bus: the outbox producer and
the nine streams it publishes - `info.changes`, `info.registry`,
`content.replicate`, `content.persist`, since flip F1 (#438)
`content.fetch-policy`, since flip F4 (#482) `info.watch-check` (#370), and
`content.capture` (#380, since its flip), `content.media` (#662, dark until
`ARCHIVER_MEDIA_ISSUANCE`) and `content.process` (#662 slice C, dark until
`ARCHIVER_PROCESSING_ISSUANCE`). What it
takes off - `content.revisions`, `content.artifacts`, `info.watch-status`,
`info.watch-events`, `content.derived` - and the naming contract its group
consumers follow are [BUS_CONSUMERS.md](BUS_CONSUMERS.md); the shared client
both connect through is [BUS_CLIENT.md](BUS_CLIENT.md). HTTP routes and their SDK wrappers live in [API.md](API.md);
these two files are the wire side of the same surface.

## Producing - the outbox, the envelope, and the published streams

**Change-bus producer (co-core bus, archiver#106):** Writes rows to
`information.changes_outbox` in the same transaction (the **outbox stays
archiver-owned** - it is the producer-side delivery guarantee); the publisher
background task (`src/core/changes/publisher.py`) drains the outbox and publishes
each row to the Redis Stream `info.changes` **through the shared co-core bus
driver** - `co_core_aio.bus.AsyncBusPublisher.execute(BusPublish(...))`, with the
wire envelope built by `co_core.pure.adapters.bus.envelope.to_wire`. Publisher
only starts when `ARCHIVER_REDIS_URL` is set. Two event types:

| Event type | Trigger | Payload type (co-core) |
|---|---|---|
| `source_revision_captured` | New `SourceRevision` insert - from `POST /source-revisions` **or** from a `content.revisions` observation, on the non-idempotent path either way | `co_core.pure.models.changes.SourceRevisionCapturedEvent` |
| `info_item_primary_changed` | **Every** new active binding: `bind_info_source` is the one writer and emits (archiver#390; `tests/core/test_binding_guard.py`). Callers: `POST /info-items` (`initial_url`), `POST …/info-sources`, `PUT …/primary-source`, dashboard `info-items/new`, `bind-source`, `register` and both swaps. `old_info_source_id`: latest closed tenure, else null. A no-op swap emits nothing | `co_core.pure.models.changes.InfoItemPrimaryChangedEvent` |

The payload models live in **co-core** (`co_core.pure.models.changes`) - lifted
from archiver in cannobserv#261 so the whole cluster shares one contract. Emit
sites construct the **strict `*Emit` subclasses** (`SourceRevisionCapturedEmit` /
`InfoItemPrimaryChangedEmit`, `extra="forbid"`) for emit-time typo-catch; the
canonical classes are `extra="ignore"` (consumer-safe forward-compat). The
**wire envelope** is the XADD field map `key` / `payload` (full event JSON) /
`event_type` / `schema_version` / `occurred_at` / `content_type`; the idempotency
`key` is derived per type by co-core (`source_revision_id`; the
`{info_item_id}:{new_info_source_id}:{occurred_at}` occurrence, so a revert to an
earlier primary gets a fresh key: cannobserv#578, archiver#394).

**Producer-side observability (archiver#112)** - the Archiver half of the
archiver#109 monitoring split (consumer lag/DLQ is Replicator's, Phase 3).
`src/core/changes/outbox_stats.py` computes three indexed numbers on request:
`unpublished_count` and `oldest_unpublished_age_seconds` over the drain's live
predicate, and `dead_lettered_count` over the archiver#107 terminal rows.
Surfaced twice: the dashboard badge (`/dashboard/health/outbox`, [HEALTH_ROW.md](HEALTH_ROW.md)) and
a periodic "Outbox stats" journald line from the drain loop every
`STATS_LOG_INTERVAL_SECONDS` (300s; first iteration immediately) - INFO when
healthy, WARNING while any dead-lettered row exists, so a retired poison row
stays visible past its one-time dead-letter ERROR. Deliberately **not** on
`/health`: that route is unauthenticated and DB-free (pure liveness), and these
numbers are neither.

- Bus monitoring is never on `/health` (unauthenticated, DB-free), and broker-side
  monitoring is CannObserv/broker's (#193 D6). Outbox stats (archiver#112) reach the
  dashboard badge and journald; the `archiver-bus-health` timer (#130) re-runs them
  from outside the publisher, the one surface that survives a down publisher
  (**Outbox observability** below).
- The publisher, both group consumers and the `info.watch-status` tail each stamp
  progress for the service's liveness heartbeat (archiver#297). A loop that stops
  stamping, or exits, silences the check-in to co-status's `co-archiver-live`, and
  the silence pages. A broker outage still stamps; a database outage does not
  ([MONITORING.md](MONITORING.md) § Liveness).

**Triaging dead-lettered outbox rows (archiver#191)** - the only way out of
the terminal state; nothing expires one on its own, because an untriaged
incident record ageing out silently is worse than a permanent warning.
`src/core/changes/outbox_triage.py`, behind the dashboard's **Bus triage**
screen (`/dashboard/bus-triage`, archiver#271 - the Outbox badge links there in
every state; per-row Rearm and Discard, logged with the acting
user) and three operator routes, every write by explicit row id:

```bash
H='X-API-Key: <admin key>'; Q=http://localhost:8000/api/v1/tools/outbox/dead-lettered
curl -s -H "$H" "$Q"                              # list, oldest first
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d '{"row_ids": ["<row_id>"]}' "$Q/rearm"       # cause fixed: back to the drain
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d '{"row_ids": ["<row_id>"]}' "$Q/discard"     # post-mortem done: delete
```

- **Discard** deletes, each row logged in full first (`Discarding
  dead-lettered outbox row`: payload, `last_error`, attempts, timestamps). The
  dead-letter-time ERROR line does not outlive journald's retention, about two
  weeks on this host. One transaction; a live or published row is never
  touched and comes back in `not_found`.
- **Rearm** clears `dead_lettered_at` and resets `publish_attempts`. Fix the
  cause first - a `WRONGTYPE` from a misconfigured key, say - or it dead-letters
  again. Two guards leave a row unchanged. `rejected`: its payload still fails
  the drain's pure build phase, so it would re-dead-letter on the next drain;
  one that now builds is the co-core version-skew case. `refused`: its topic is
  not `info.changes`. An `info.registry` delta is already repaired by the hourly
  snapshot and loses on generation anyway; a `content.replicate` command may
  have been abandoned by the reaper, which never re-issues - re-replicate from
  the dashboard (archiver#171), which mints a fresh `command_id`. Discard both.
- **These write the database, not the broker**, so unlike the DLQ routes they
  work bus-dormant and are exercised on 8001 against the dev database. On 8000
  they are production writes, an operator's decision about named rows; an
  agent does not run them unasked, by curl or through the screen.

**Stream trim allowlist (archiver#239)** - the drain loop `XTRIM`s exactly
`trim_topics`, literally `{info.changes}` (set in `src/api/main.py`, pinned by
tests), every `TRIM_INTERVAL_ITERATIONS` iterations to
`ARCHIVER_REDIS_STREAM_MAXLEN`. A stream is trimmed by being named, never by
being produced to. It is one decision with broker's ACL grant - `+xtrim` on
`~info.changes` alone (CannObserv/broker#34, broker#59) - so widening one
widens the other; broker pins its half in
`tests/deploy/test_redis_acl.py::test_archiver_trim_grant_is_its_trim_allowlist`
(CannObserv/broker#55). `content.revisions.dlq` and `content.artifacts.dlq` are
outside it: the drainer (archiver#238) disposes with `XDEL` by id, never
`XTRIM`, under its own `+xdel` selector, and broker cut their `+xtrim`
(CannObserv/broker#59, live 2026-09-24). A DLQ never joins `trim_topics` - a
MAXLEN cap ignores triage: past it, the oldest dead letters go whether or not
anyone read them.
Why `info.registry`, `content.replicate`, `content.persist`, `info.watch-check`, `content.capture`, `content.media` and `content.process` are absent: their sections below.

**Published-row retention (archiver#189)** - `src/core/changes/outbox_prune.py`
deletes rows whose `published_at` is older than `ARCHIVER_OUTBOX_RETENTION_DAYS`
(default 30), in bounded batches, on the drain loop's own cadence
(`PRUNE_INTERVAL_SECONDS`, 3600s; first iteration immediately). Once a row is
published the outbox's delivery guarantee is discharged and the row is only
forensic - `bus_message_id` correlating it to a stream entry - and the window is
sized against that: `info.changes` is itself capped, so a much longer retention
correlates to entries that have been trimmed away.

Two states are never pruned. **Live** rows are the drain's own queue, where an
ancient row is the backlog the #112 stats exist to surface, not garbage.
**Dead-lettered** rows are the archiver#107 post-mortem record and the #112
danger signal; they are also, by that exemption, the one set on this table with
no retention at all. `ix_changes_outbox_published` (partial, `published_at IS
NOT NULL`) backs the pass - both other partial indexes exclude published rows.

It rides the drain loop rather than a systemd timer deliberately: a timer would
need `ARCHIVER_ALLOW_PRODUCTION_DB`, and a third sanctioned holder of a
write-capable production-DB opt-in is too high a price for deleting delivered
rows. A deployment that has never had `ARCHIVER_REDIS_URL` set accrues nothing to
prune, since a published row can only exist if the drain has run - but retention
still needs the drain running **now**. Unsetting `ARCHIVER_REDIS_URL` on an
instance that has been live freezes the table with whatever published backlog it
holds: it stops growing and stops shrinking, and nothing reports that. Narrow
(bus-dormant is a local-dev mode), and stated because "no coverage hole" would
be the stronger claim than the siting earns.

One INFO line ("Outbox pruned": `deleted`, `retention_days`, `capped`) per pass
that actually deleted something; silence is the healthy steady state. A failed
pass logs WARNING with the rows it had already committed - batches commit as
they go, so a mid-pass failure still deleted something real.

**Outbox observability (archiver#130, reduced by #193)** - the
`archiver-bus-health` systemd timer runs `src/core/bus_health.py` every 10
minutes and re-runs the #112 outbox query from outside the publisher process:
the drain-loop stats line above stops exactly when the publisher does, which is
the state most worth reporting, and a journald line fires whether or not an
operator is looking at the dashboard. The same tick runs the schema check
(`src/core/schema_state.py`, archiver#330 D3) and WARNs when the database is
`behind` or `unmigrated` against the deployed code; `ahead` (a rollback) is
silent. WARN-only lines from logger `src.core.bus_health`.

**Broker-side observability moved out of this repo (archiver#193 D6).** Memory
headroom, per-stream `XLEN` and last-entry age, the two-tick `XPENDING` rule,
the `*.dlq` sweep and disk are `broker-bus-health.timer` in
[CannObserv/broker](https://github.com/CannObserv/broker), running on the
broker's own node. Every one of them measures the broker's host; run from here
they had begun reporting archiver's disk. Check list and thresholds live in
that repo's `docs/BUS-HEALTH.md`, the cluster stream inventory in its
`docs/STREAMS.md`.

`bus_health` still backs the archiver#147 dashboard panel: `collect_group_lag()`
reads the archiver-owned groups' `XPENDING` and `*.dlq` depths, four commands
per page load. Two contracts differ from the broker's timer, both because the
caller is a request handler: a broker error propagates (the panel must badge
"could not measure" apart from "measured zero"), and the two-tick pending rule
is absent (it debounces a periodic alarm; a dashboard shows one instant and the
operator can refresh).

**`info.registry` - the registry announcement channel (archiver#141).** A second
producer surface, *config/state* kind rather than fact: per-InfoItem LWW state,
keyed by the `info_item_id` payload field and ordered by a monotonic
`generation` (`info_items.announcement_generation`, bumped atomically in the
mutation's transaction; **never `0` on the wire** - archiver#161, so the return
leg's `applied_generation = 0` unambiguously means "nothing applied yet").
Payload: `co_core.pure.models.changes.RegistryAnnouncementState`
(emit sites use `RegistryAnnouncementEmit`). Consumer: Watcher's reconcile loop
(watcher#254), replaying grouplessly from `0-0`.

- **Deltas** ride the same outbox: every registry mutation route calls
  `src/core/services/registry_announcement.py` inside its transaction - a rolled
  back mutation leaves no orphaned announcement. Emit rule: an item with an
  active primary binding and non-empty `source_specs` announces **live**;
  previously-announced without one announces **revoked**; never-announced
  sourceless items emit nothing and keep generation `0`. A live announcement's
  `active` is resolved: `false` if archived (#361) or the host suspended (#360),
  else `watch_active`, `null` included (`resolved_active`). Its `watch_spec` is
  resolved, not stored: the item's temporal profile's stored result (archiver#365),
  else its `interval`, else the host's default, else none (`resolve_interval`,
  archiver#364). A profile steps with the date as an ordinary delta (daily boundary);
  the stored result, never the clock, is what a snapshot replays. Both paths share both rules; a suspension flip
  or default-cadence change (`domain_policy.py`) announces each item whose resolved
  `active` or interval moved. Pause, cadence, archive and restore writes
  (`announce_policy_change`) announce only a live item: on an unannounceable one
  they emit nothing, since policy cannot change announceability (archiver#167).
  Binding and spec writes skip an item whose last announcement was already a
  tombstone (`info_items.announced_revoked`, archiver#293): only a live-to-revoked
  transition tombstones. The fan-out is one batch over the item set.
  One InfoSource mutation fans out to every item it actively backs. Swaps announce
  exactly once, with the final state.
- **`render`** (archiver#379) sits beside `active`, never in `source_specs`: `http` announces
  `null` (today's frame), `browser` itself; a change fans out like a spec edit
  ([SCHEMA_SOURCES.md](SCHEMA_SOURCES.md) `render`).
- **`wait`** (archiver#615, co-core 0.54.2) sits beside `render`: the source's browser wait
  condition, or `null`. Only beside `render: "browser"` (co-core's Emit refuses any other
  pairing; `ck_info_sources_wait_browser` makes it unstorable). The frame carries the Emit's
  dump, all three keys with explicit nulls. Announced after Watcher's support (watcher#486,
  co-core's MUST) ([SCHEMA_SOURCES.md](SCHEMA_SOURCES.md) `wait`).
- **Snapshots** bypass the outbox (`src/core/changes/registry_snapshot.py`): a
  full-set republish direct to the stream at startup and every
  `ARCHIVER_REGISTRY_SNAPSHOT_INTERVAL` (default 3600s), reading generations
  without bumping them, tombstones included (`revoked_info_items`). **No
  retry** - the next period is the repair. Operator republish-now:
  `POST /tools/republish-registry-announcements`.
- **Retention rides the publish** (`BusPublish.maxlen`): consumers replay from
  `0-0`, so the floor is one full set plus the deltas since. Since #373 item 4
  the cap is `content.fetch-policy`'s rule: `max(1,000, 10 × full set)`,
  tombstones counted (`ARCHIVER_REGISTRY_STREAM_MAXLEN` can raise it, never
  under the floor). Only a complete set computes it; the snapshot hands it to
  the drain through `topic_maxlen`, so deltas carry the last set's cap and none
  before the first. Broker mirrors all three numbers (CannObserv/broker#139).
  The topic is absent from the fact stream's `XTRIM` allowlist; listed there by
  mistake, `run` logs an ERROR and skips it rather than trimming it.

**`content.replicate` - the replication command channel (archiver#169).** A third
producer surface, *command* kind: exactly one consumer group
(`replicator.replicate`, competing consumers), `content.fetch`'s posture. Payload:
`co_core.pure.models.changes.ContentReplicateCommandEmit`; idempotency key is the
bare `command_id`. Archiver is the **sole issuer** - the normative contract is
Replicator's `docs/contracts/content-replicate-issuer-contract.md`, where MUST-1,
MUST-2, MUST-4 and MUST-6 of the `content.fetch` issuer contract apply verbatim
and MUST-7 *inverts* into a scheduling obligation on this side.

- **One command per active assignment**, never one carrying a list: a
  `command_id` identifies an *occasion*, and N provider writes fail, retry and
  complete independently, so a list-shaped command would leave a partial outcome
  with no correlator.
- **Issued on the revision insert, in its transaction** - `record_revision`
  calls `src/core/services/replication_issuance.py`, which writes the
  `replication_commands` row (MUST-2's durable mapping) and the outbox row
  together. The idempotent no-op issues nothing: a redelivery is the same
  occasion.
- **`command_id` is minted fresh per occasion** and never derived from
  `(rep_spec_id, info_item_id)` or anything else stable. A derived id breaks the
  second legitimate re-replication in a TTL-bounded, intermittent way.
- **Archiver renders `destination`** (the contract's T3/R1) - the RepSpec's
  `path_template` never travels. See `docs/SCHEMA.md` for the template contract
  and `src/core/replication/` for the one parser that both validates and renders.
- **`media_type` echoes `source_revisions.source_media_type`**, falling back to
  `application/octet-stream`: Replicator's blob store discards the media type it
  was handed, so an omitted value lands in a *permanent* store as
  `application/octet-stream` forever.
- **Skips are rows, not silence.** An assignment that cannot be issued gets a
  `replication_commands` row with `state="skipped"` and a local reason -
  `blob_absent`, `blob_expired_locally`, `unrenderable`,
  `destination_collision`, `unsupported_command`. These are Archiver's own
  vocabulary for what it decided *before* publishing, deliberately distinct from
  Replicator's producer-owned failure tokens. Only the colliding assignments are
  skipped on a `destination_collision`; the rest of the fan-out still ships.
- **Never capped; the broker refuses a trim.** Capping a command stream deletes
  commands the consumer group has not delivered and orphans the PEL entries
  naming them. So the topic is absent from the drain loop's trim allowlist, and
  no `+xtrim` selector on the broker names it (CannObserv/broker#14). No
  `MAXLEN` rides its publish either, and that half is archiver's alone to
  withhold: the `+xadd ~content.replicate` grant admits `XADD ... MAXLEN`, and
  an ACL cannot tell a capped `XADD` from a plain one.
- **Retention is `maxmemory` alone, by decision (archiver#267).** Nothing else
  bounds the stream (CannObserv/broker#60), which is acceptable at today's
  volume: 3 entries ever added, about 1 KB each (2026-09-24). **Trigger:**
  revisit when `XLEN content.replicate` passes **10k** (about 10 MB), or when
  replication fan-out moves to production scale, whichever comes first. The
  check is manual, and not archiver's to run: archiver issues no read on a
  stream it only produces (archiver#321), so its credential holds no `+xlen`
  here once CannObserv/broker#43 lands. Read the length with broker's operator
  credential (`acladmin`, `+xlen` on every key) or from the per-stream length
  `broker-bus-health.timer` reads with `XINFO STREAM` every tick. That probe
  sets no length threshold on an uncapped stream, so its memory check is the
  only alarm on growth.
- **When the trigger fires, delete by id; do not trim.** None of this is built.
  The plan: record the `XADD` id on the `replication_commands` row (a
  migration), then `XDEL` the entry once `content.artifacts` closes that row as
  `complete` or `failed`. Never delete on `abandoned`: the reaper closes a row
  because no fact arrived, and its entry may still be pending or in flight.
  Broker would grant `+xdel ~content.replicate`, and `XDEL` cannot express a
  cap, so broker's ACL keeps refusing a trim. The alternative is
  `XTRIM MINID` below the group's settled horizon. Its `+xtrim` grant also
  admits `MAXLEN`, which moves that guarantee back into archiver's source, the
  direction broker#14 moved away from. Either path also changes a broker probe
  rule. The stream is `never_trimmed` there, so **any** fall in its length
  raises `stream-shrank`. The options and their costs are on archiver#267.
- **Outcomes come back on `content.artifacts`** (archiver#170, landed):
  `replication_complete` / `replication_failed` are consumed by the
  `archiver.artifacts` group, which is what writes `public_url`. The silent
  case - a command that closes without either fact - is the reaper's, on its
  own timer. Both are documented in [BUS_CONSUMERS.md](BUS_CONSUMERS.md).

**`content.persist` - the persist command channel (archiver#276).** A fourth
producer surface, *command* kind, `content.replicate`'s posture: one group
(`replicator.persist`), payload `ContentPersistCommandEmit`, idempotency key the
bare `command_id`. It asks Replicator to copy a revision's raw bytes from its
seven-day temp store into its permanent, content-addressed one. The normative
contract is Replicator's `docs/contracts/content-persist-issuer-contract.md`
(P1-P5); `src/core/services/persist_issuance.py` is this side of it.

- **Off unless `ARCHIVER_PERSIST_ISSUANCE` is set** ([ENVIRONMENT_BUS.md](ENVIRONMENT_BUS.md)).
  The go-live order is broker, then Replicator's `REPLICATOR_PERSIST_ENABLED`,
  then Archiver (broker#64): `replicator.persist` is created at `$`, so an entry
  sent before it existed is never delivered.
- **Issued on receipt (P1)** - `record_revision` issues on the revision insert,
  in its transaction, beside replication - **and re-armed** by a re-observation
  that refreshed the blob reference while the revision is unpersisted. That is
  the one retry path for every terminal `persist_failed` (decision 3); a pure
  redelivery refreshes nothing and re-arms nothing.
- **One open command per digest.** The object belongs to its digest and a
  success stamps every revision carrying it, so identical bytes seen by a second
  source wait on the first command. **Bytes already kept are adopted:** a
  revision whose digest another revision has persisted takes that
  `persisted_at` and sends nothing. Persist runs before replication in
  `record_revision`, so such a revision's first replicate reads the permanent URI.
- **A viewport capture is kept the same way** (archiver#380 slice B; Replicator's capture
  contract C3). Applying `capture_stored` issues one persist, in that transaction, with the
  fact's `content_fingerprint`, `blob_uri` and `media_type` verbatim; the row carries
  `capture_command_id` in place of `source_revision_id` (exactly one is set). The same switch,
  the same one-open-per-digest rule, and adoption across revisions and captures, each
  **per store** (#380 D4, `permanent_store.kept_capture_uri`). Not
  issued past `blob_expires_at`. A capture has no re-observation to re-arm it, so the reaper's
  timer runs a catch-up (`persist_missing_captures`): every stored, unpersisted, unexpired
  capture with no open persist for its digest gets one, up to `1 + MAX_REISSUES` commands
  per digest; the reaper itself re-issues only revisions.
- **The pair goes out as recorded (P4):** `content_fingerprint` is
  `source_revisions.blob_fingerprint`, `blob_uri` its `content_cache_uri`, both
  from the same observation. A row with no digest is never issued.
- **`media_type` echoes `source_media_type`**, falling back to
  `application/octet-stream`, for replication's reason: the store keeps it as
  object metadata on the first write.
- **The reaper re-issues (P3)**, unlike replication's: a duplicate persist is a
  no-op success on a content-addressed key. See [BUS_CONSUMERS.md](BUS_CONSUMERS.md).
- **Never capped, never trimmed,** for `content.replicate`'s reasons: Archiver's
  grant is `+xadd ~content.persist` in a selector only (broker#64), so it can
  publish but not read, trim or `XACK`.
- **Outcomes come back on `content.artifacts`** as `blob_persisted` /
  `persist_failed` ([BUS_CONSUMERS.md](BUS_CONSUMERS.md)). Once persisted, a
  revision's replication reads `gs://co-gcs-replicator/blobs/<sha256>.bin`
  (`src/core/replication/permanent_store.py`) with no expiry skip, which is what
  lets a manual *Replicate now* publish stable content long after its temp blob
  expired.

**`content.fetch-policy` (archiver#366)** - the fifth producer surface, config/state,
live since flip F1 (#438) behind `ARCHIVER_FETCH_POLICY_PRODUCER`, which only
`archiver.service` sets: outbox deltas plus a 300 s full set, cap on the `XADD`
(`+xadd`-only grant, broker#93). Contract and F1 runbook: [DOMAINS.md](DOMAINS.md).

**`info.watch-check` - check-now (archiver#370, epic #359 A11).** The sixth producer
surface, *command* kind: one `WatchCheckCommandEmit` per click on the Watcher panel's
**Check now**, a forced full fetch, to Watcher's one group `watcher.watch-check`;
idempotency key the bare `command_id`. `src/core/services/watch_check.py`.

- **Off unless `ARCHIVER_WATCH_CHECK_ENABLED` is set** - since flip F4 (#482), unit-only
  ([ENVIRONMENT_BUS.md](ENVIRONMENT_BUS.md)). Off: no button, the routes 404, nothing enqueued.
- **Producer posture:** outboxed with its `watch_check_commands` row in one transaction,
  drained in commit order, retried indefinitely, **one message per click**. One open command
  per item: a click while the latest is pending writes nothing.
- **A second issuer: retrievals (archiver#714).** The same command and row, with
  `requested_by` null, under the same one-open rule, for a source's first fetch and each one
  the API asks for. Its own switch, `ARCHIVER_RETRIEVAL_ISSUANCE`, unit-only; at most 4 open,
  2 per host. Sent only once Watcher has applied the item's announcement, on another stream.
- **`requested_at` is stamped at the outbox write** (Archiver's clock), equal to `occurred_at`;
  a new click mints a fresh `command_id` and `requested_at`.
- **Never capped, never trimmed:** out of `trim_topics` and `topic_maxlen`
  (`tests/api/test_lifespan_bus_wiring.py`, `tests/core/changes/test_publisher.py`). broker's
  STREAMS.md: "never XTRIMmed". The grant is `+xadd ~info.watch-check` alone, which would
  admit `XADD … MAXLEN`, so only the code keeps a cap off it.
- **No ack path.** Done is a level on `info.watch-status` (`last_full_fetch_at` passing
  `requested_at`, or `error` with `last_attempt_at` passing it, #730); a refusal is
  `check_rejected` on `info.watch-events` ([BUS_CONSUMERS.md](BUS_CONSUMERS.md)); a
  dead-lettered command (`info.watch-check.dlq`, Watcher's) gets no answer at all. The state ladder: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**`content.capture` - viewport capture (archiver#380).** The seventh producer
surface, *command* kind: one `ContentCaptureCommandEmit` per occasion, to Replicator's one
group `replicator.capture` (CannObserv/replicator#138); idempotency key the bare `command_id`.
Three occasions (slice C): a click on InfoSource detail's **Capture now**; a **new revision**
of a source whose `capture_policy` sets `on_revision` (issued by `record_revision` in the
revision's transaction, never on a redelivery; the row names the revision); and the reaper's
**re-issue** of a silent command (below). `src/core/services/capture.py`. Normative obligations
(C1-C5) and the `reason` registry: Replicator's
[`content-capture-issuer-contract.md`](https://github.com/CannObserv/replicator/blob/main/docs/contracts/content-capture-issuer-contract.md).

- **Off unless `ARCHIVER_CAPTURE_ENABLED` is set** - unit-only, set since its flip
  ([ENVIRONMENT_BUS.md](ENVIRONMENT_BUS.md)). Off: no card, the routes 404, nothing enqueued.
  Replicator created `replicator.capture` at `0` before Archiver's first write (C5,
  CannObserv/broker#116).
- **Producer posture:** outboxed with its `capture_commands` row in one transaction, **one
  message per occasion**, a fresh ULID `command_id` each. One open command per source: a
  click while the latest is `requested` writes nothing, and a revision arriving then issues
  nothing (the open command renders the live page anyway).
- **Resolved values only (C4):** `url`, `info_source_id` (echoed, never routed on), and the
  source's `capture_policy` - viewport, `full_page`, `wait` - or, with none, the default:
  1280×800, `full_page: true`, `wait: null` (after `load`). No headers, no credential. A
  stored policy that no longer validates sends nothing: Capture now is refused, a revision
  is not captured (WARNING), and the revision itself still lands. So does any capture defect
  on the two unattended paths (a SAVEPOINT; ERROR): the revision lands, the abandon stands.
- **Re-issue, capped (C2):** the reaper abandons a command silent past 1 h and, in that
  transaction, re-sends exactly what it sent under a fresh `command_id` (`reissue_of`,
  `attempt + 1`), up to `capture.MAX_CAPTURE_REISSUES` (2) times, for every occasion. Not
  while the switch is off, nor once the source has a newer command. A terminal
  `capture_failed` is never re-issued: its remedy (another wait, a smaller page) is a person's.
- **Never capped, never trimmed:** out of `trim_topics` and `topic_maxlen`
  (`tests/api/test_lifespan_bus_wiring.py`, `tests/core/changes/test_publisher.py`). broker's
  STREAMS.md: "never XTRIMmed". The grant is `+xadd ~content.capture` alone, with no read: an
  `XLEN`/`XINFO` as `archiver` is denied and lands in broker's `ACL LOG`.
- **The answer** is `capture_stored` or `capture_failed` on `content.artifacts`
  ([BUS_CONSUMERS.md](BUS_CONSUMERS.md)); silence past 1 h is the reaper's `abandoned`, and a
  dead-lettered command (`content.capture.dlq`, Replicator's) gets no answer at all. A capture
  lives in the temp store until `blob_expires_at`, and slice B keeps it with a `content.persist`
  (below, under `content.persist`).

`source_revision_captured` schema_version is now **2** - `bindings[*].role` field removed. Consumers must branch on `schema_version` before destructuring. `info_item_primary_changed` carries `old_info_source_id` (null on first assignment, non-null on succession) and `new_info_source_id`. Subscribers use it to discover URL succession.

**Bus event versioning convention.** Every bus event payload carries
`schema_version: int` (start at `1`, monotonic). Bump only on *incompatible*
reshapes - field removal, type change, semantic redefinition. Additive
fields are not a bump; consumers must tolerate them. Apply the same
convention to any future event type added to `info.changes`.

**`content.media` (archiver#662)** - a command channel, uncapped like `content.replicate`:
[MEDIA.md](MEDIA.md).

**`content.process` (archiver#662 slice C)** - a command channel shared with Watcher's
`extract`, uncapped: [PROCESSING.md](PROCESSING.md).

Consumer rule: parsers must accept extra fields. With a Pydantic model,
use `ConfigDict(extra="ignore")` (or `model_construct`) on the
consumer-side mirror so additive producer fields do not raise
`ValidationError`. Branch on `schema_version` before destructuring when
the version is one the consumer recognises differently.
