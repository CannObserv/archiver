# archiver - change-bus consumers

**The streams Archiver takes off the bus - `content.revisions`,
`content.artifacts`, `info.watch-events`, `info.watch-status`, `content.derived` - the naming
contract its group consumers follow, and the triage of their three DLQs** (`archiver.derived` keeps
none). Split out of [BUS.md](BUS.md), which keeps the producing
half: the outbox and the published streams. The shared client every consumer
loop here connects through is [BUS_CLIENT.md](BUS_CLIENT.md).

## Change-bus consumer - `content.revisions` (archiver#139)

Archiver's first consumer role - the others are the `content.artifacts` group and the
`info.watch-status` tail below. **No `content.blobs` consumer exists**, and the
epic's role boundary stays unqualified: no read-only exception carved into it.
It reads `source_revision_observed` facts
(`co_core.pure.models.changes.SourceRevisionObservedEvent`, cannobserv#301) from
`content.revisions` under the group **`archiver.revisions`**, one group per
consuming service as the fact-stream posture requires, as the single consumer
**`archiver-revisions-1`**.
`src/core/changes/consumer.py` holds the loop; it runs under the FastAPI
lifespan and is dormant unless **both** `ARCHIVER_REDIS_URL` and
`ARCHIVER_BUS_CONSUMER=1` are set.

**Both group names are derived, not spelled.** `CONSUMER_GROUP` in
`consumer.py` and `artifacts_consumer.py` is
`group_name(<topic>, "archiver")`, from
`co_core.pure.adapters.bus.streams` (the helper arrived in co-core 0.13.1; the
current floor is `pyproject.toml`'s, not this line).
The cluster convention is `<service>.<stream-suffix>[-<purpose>]`; it went 0/5
across the cluster while it existed only as a docstring beside a free-string
`group` parameter, which is what cannobserv#384 fixed by making it an importable
helper. Deriving evaluates to the same `archiver.revisions` /
`archiver.artifacts` already on the broker - a runtime no-op - but makes a
non-conforming literal impossible rather than merely discouraged. `OwnedGroup` in `src/core/bus_health.py` enforces the other
half of the same taxonomy: `stream_kind` refuses a config/state stream, where a
group would accumulate a PEL nothing drains. Stronger than the `StreamCheck`
guard it replaced in #193 - that one carried an optional `pending_group` and so
ran only on the rows that had one; every `OwnedGroup` names a group by
construction.

Watcher observes; the registry decides. Per message:

1. `info_source_id` is resolved against the registry. Unknown → **ack and drop**
   with a WARNING. The registry is the authority on what exists, and redelivery
   cannot make a missing InfoSource appear.
2. The row is written through
   `src.core.services.source_revision.record_revision` - the same call
   `POST /source-revisions` makes. The existing `INSERT … ON CONFLICT …` on
   `(info_source_id, content_fingerprint)` makes at-least-once redelivery a
   no-op for the revision's identity; the `spec_*` verdict and the blob
   reference are still refreshed from the newer observation (the field table
   below).
3. On a genuinely new row, the `changes_outbox` row is written **in the same
   transaction**, so `source_revision_captured` reaches `info.changes` with
   semantics unchanged for existing subscribers. The event is Archiver's own
   fact, keyed as it always was on `source_revision_id`.
   New row or not, the observation also answers any retrieval of the source whose ask its
   fetch came after (archiver#714; `Retrieval` in [SCHEMA_BUS.md](SCHEMA_BUS.md)).
4. The message is acked **after** the commit. A crash in between redelivers and
   the retry is idempotent; the other order would lose a revision.

Field mapping, and the two traps in it:

| Wire field | Column | Note |
|---|---|---|
| `extracted_fingerprint` | `content_fingerprint` | **Never** cross-match with `BlobAvailableEvent.content_fingerprint` - that is Replicator's sha256 of the *raw bytes*, this is sha256 of the text extracted under `source_specs`. Different inputs, different services; a cross-match fails silently as "no revision for this blob" |
| `content_size_bytes` / `content_media_type` | same | measure the **extracted** content |
| `source_media_type` | `source_media_type` | what the **origin** served; inherits `BlobAvailableEvent.media_type`'s normalization |
| `blob_uri` | `content_cache_uri` | **a cache, not durable storage** - Replicator's temp store (`gs://co-gcs-blobs` since 2026-08-20; earlier rows carry a VM-local `file://`). Durable bytes are RepSpec replication's job. Refreshed on a re-observation together with the horizon below (archiver#201) |
| `blob_expires_at` | `content_cache_expires_at` | `None` records *absence*; never substitute a TTL guessed from Replicator's policy. **Forward-only on re-observation** (archiver#201): Replicator's TTL runs from last reference, so an unchanged fingerprint legitimately re-arrives with a later horizon and the row takes it; an older, equal or unknown one leaves the stored pair alone |
| `blob_fingerprint` | `blob_fingerprint` | the **raw-bytes** sha256 behind `blob_uri`, bare hex (archiver#276) - never `extracted_fingerprint`. `None` until watcher#329. A misspelled one is logged and recorded as absent, not quarantined: the digest is optional, the revision is not. **Moves with `blob_uri`** while `persisted_at` is null (a persist sends the two together and Replicator refuses a mismatch): a changed `blob_uri` without a digest clears it, the same one keeps it; frozen once persisted |
| `spec_fingerprint` | `spec_fingerprint` | recorded **and compared** - see below |
| `command_id` | `command_id` | correlation back to the fetch |
| *(absent)* | `source_revision_id` | **Archiver allocates.** A service that does not own the registry does not mint registry ids |

**The `spec_fingerprint` comparison.** At ingest the value is looked up in an index of the
InfoSource's own specs, built with co-core's shared derivation
(`co_core.pure.extract.spec_fingerprint_index`, cannobserv#309, since co-core 0.8.1 - the
current floor is `pyproject.toml`'s, not this line). The outcome lands
in `spec_match` / `spec_position` (see [docs/SCHEMA_SOURCES.md](SCHEMA_SOURCES.md) - they track the *most recent*
observation, refreshed on re-observation) and is **never** a rejection -
archiver#140 makes spec delivery eventually consistent, so a producer one announcement behind is
expected, and its observation is real. Two rules come from the contract rather than from registry
policy: an **absent** fingerprint is not a mismatch (the field is optional, and a producer that has
not adopted it yet would otherwise flag on every revision), and an **unrecognised derivation tag**
is incomparable - flagging against a derivation you cannot reproduce is the false positive the tag
exists to prevent.

Failure routing: a well-formed observation the registry cannot use - a
fingerprint outside `sha256:<64 hex>`, an `info_source_id` that is not a ULID -
is quarantined to `content.revisions.dlq`, because redelivery reproduces it
exactly. A frame that does not decode at all is quarantined too, via a walk of
the group's pending list with co-core's `claim_stale_page` (`read` raises before
any message id reaches the caller, so there is nothing to `dead_letter` with - see
`quarantine_undecodable`). Each is parked with a `dlq.reason` whose prefix names
its path, `handler poison: ` or `undecodable: `, which is what triage branches
on (below). Anything transient - the database down - leaves the
message **pending**, and it is redelivered or reclaimed by `XAUTOCLAIM`.

Both pending-list walks follow `XAUTOCLAIM`'s cursor (archiver#259). The
quarantine scan runs to `page.exhausted`, because an empty page with a non-zero
cursor is the `count * 10` attempt budget running out, not the end of the list.
`reclaim_stale` reads one page per pass and resumes where the last one stopped,
so a few entries that keep failing transiently cannot take every turn and starve
the rest (replicator#102's shape); the cursor restarts at `0-0` whenever the loop
re-arms its group. Pending entries whose stream entries were trimmed before
anyone processed them are logged as `Pending entries were trimmed from the stream
before processing`, with a count and up to ten ids - `XAUTOCLAIM` drops them from
the PEL, so that line is their only record.

The HTTP write path (`POST` / `PATCH /source-revisions`) stays for authoring and
backfill; retiring it is a separate call from retiring Watcher's *use* of it
(CannObserv/watcher#253).

## Change-bus consumer - `content.artifacts` (archiver#170)

The return leg of `content.replicate`, and what finally gives
`info_item_rep_specs.public_url` an automated writer. Group
**`archiver.artifacts`**, consumer **`archiver-artifacts-1`**, same
`ARCHIVER_BUS_CONSUMER` gate as `content.revisions` - joining a group removes
messages from it, so a stray process must not. Both outcomes share the stream by design: an issuer wants one
group seeing success and failure, because "did this command close?" is one
question.

The MUST-, T- and R- numbers below are clauses of Replicator's issuer contract,
which [BUS.md](BUS.md) § **`content.replicate`** introduces.

`media_stored` / `media_failed` (archiver#662): [MEDIA.md](MEDIA.md).

`processing_complete` / `processing_failed` on `content.derived` (archiver#662 slice C): group
`archiver.derived`, from `$`, no DLQ, other issuers' facts dropped quietly:
[PROCESSING.md](PROCESSING.md).

`replication_complete` → `public_url` onto the assignment row and the command
closed. `replication_failed` → `reason` / `terminal` / `attempts` / `detail`
recorded; the command closes **only** when `terminal` is true.

- **A repeat is expected traffic** (MUST-4 / T4). A redelivery that finds
  matching bytes at the destination no-ops and re-emits the same `public_url`,
  so the writeback is idempotent by construction.
- **An unknown `command_id` is ack-and-drop.** The registry is the authority on
  what it issued; a fact about anything else is not something redelivery fixes -
  the posture `content.revisions` takes for an unknown `info_source_id`.
- **Newest occasion wins** (R3), counting only occasions that reached the wire -
  a `skipped` row produced no artifact and does not claim the slot. An older
  occasion's late fact records itself on its own `replication_commands` row
  without overwriting the assignment's newer URL.
- **Out-of-order facts are expected traffic.** `replication_commands.last_fact_at`
  is the high-water mark: a fact older than one already applied is ignored, a
  `complete` command never moves to `failed`, and `terminal` never downgrades.
  Equal timestamps are the same emission and still apply.
- **`reason` is opaque.** The vocabulary is producer-owned - Replicator's
  contract lists six tokens where co-core's docstring registers five
  (cannobserv#330) - so branching on it here would make every new token a code
  change.
- **Undecodable frames** are quarantined to `content.artifacts.dlq` by the shared
  loop before any handler sees them; a database failure raises instead, leaving
  the entry pending for redelivery.

**Persist outcomes** (archiver#276, cannobserv#493). `blob_persisted` and
`persist_failed` ride the same stream and group, applied by
`src/core/services/persist_writeback.py` against `persist_commands`:

- **Correlate on `command_id` only.** Neither fact carries a revision or source
  id, because the stored object belongs to its digest. A success stamps
  `persisted_at` on **every** row carrying the digest in the command's store
  (archiver#380 D4, `permanent_store`), whichever of them occasioned it. In the
  revisions' store it also marks the answered retrievals of those bytes `kept`
  (archiver#714).
- **`persisted_at` is a minimum.** `occurred_at` is a publish time, an upper
  bound on the write, and redeliveries or later commands re-emit with later
  stamps. Each success lowers it or leaves it; arrival order does not matter.
- **A success naming another digest stamps nothing**; the command closes
  `failed` with the local reason `digest_mismatch`.
- **Every terminal failure waits for a re-observation.** `blob_expired` and
  `source_corrupt` need a fresh fetch, which only Watcher issues (#142);
  `store_refused` needs Replicator's operator. In each case the next
  re-observation that refreshes the blob reference re-issues
  (`persist_issuance`, decision 3), so `reason` stays opaque here.
- **The co-core pin and these branches ship together.** Once a type decodes, the
  handler's fall-through acks it as foreign: an outcome with no branch is lost,
  not quarantined.

**Capture outcomes** (archiver#380 slice A, cannobserv#571). `capture_stored` and
`capture_failed` ride the same stream and group, applied by
`src/core/services/capture.py` against `capture_commands`, correlated on
`command_id` alone (`info_source_id` is echoed, never routed on). Until #380
they decoded and took the foreign-event ack (#397).

- **The first success is kept (C1).** A redelivery past Replicator's dedupe
  window renders again, usually under another digest; it is logged, not applied,
  so a later persist names one stable object.
- **A success outranks a failure or an abandon**, in either arrival order: an
  image exists once any fact says so.
- **`terminal` first, then `reason` opaque (C2).** A terminal failure closes the
  command `failed` with `reason`, `detail` and `status_code` verbatim; a
  non-terminal one is recorded and the command stays open. `wait_timeout` is
  terminal: re-issuing with another condition is a person's call (edit the
  policy, capture again); a terminal failure is never re-issued automatically.
- **`content_fingerprint` is an address, not a change signal**: two renders of
  an unchanged page usually differ. Nothing compares it.
- **An unknown `command_id`** is ack + WARNING, never the DLQ.
- **A success is kept** (slice B, C3): applying `capture_stored` issues a
  `content.persist` for the image in the same transaction
  ([BUS.md](BUS.md), `content.persist`). A redelivered success issues nothing.

**The reaper** (`src/core/changes/replication_reaper.py`) closes the silent case
MUST-6 names: Replicator does not guarantee that every command either succeeds or
is closed, and a provider 5xx retries unbounded while publishing nothing. A timer
(`ARCHIVER_REPLICATION_REAP_INTERVAL`, default 900s) marks commands open past
`ARCHIVER_REPLICATION_REAP_HORIZON` (default 6h) as `abandoned`. It runs on a
clock rather than off an arrival because it detects an *absence*, and it **never
re-issues** - a second artifact in a permanent store has no way back.

**Persist commands ride the same timer, and are re-issued** (archiver#276, the
persist contract's P3). A persist open past 6h (`persist_issuance.
DEFAULT_REAP_HORIZON`) is `abandoned` with `no_fact_before_horizon`, then
re-issued under a fresh `command_id` - once per digest, from an unpersisted
revision still carrying it (latest horizon first, since the occasioning revision
may have moved to new bytes), only while `ARCHIVER_PERSIST_ISSUANCE` is on, and
at most `MAX_REISSUES` (3) times per digest. A duplicate persist
is a no-op success on a content-addressed key, which is why re-issue is safe here
and not for replication. Past the cap the digest waits for a re-observation.

**Capture commands ride it too, and are re-issued** (archiver#380; C2): open
past `capture.DEFAULT_REAP_HORIZON` (1 h; a render is bounded by Replicator's
120 s deadline and paced per host) they close `abandoned` with
`no_fact_before_horizon`, and in that transaction a fresh command re-sends what
the silent one sent (`reissue_of`, `attempt + 1`), at most
`capture.MAX_CAPTURE_REISSUES` (2) times, whatever the occasion - a click's too.
Not while `ARCHIVER_CAPTURE_ENABLED` is off, nor once the source has a newer
command. A duplicate render is only a second image, so re-issue is safe here as
for persist. The capture half also runs slice B's persist catch-up
(`persist_issuance.persist_missing_captures`) after the persist half has
abandoned any silent persist: a stored capture still owed a persist gets one,
capped per digest. Each family sweeps in its own transaction; a defect in one
is logged and contained.

All three stale selects are `FOR UPDATE SKIP LOCKED` (#380 CR 1, #496): a row
the consumer is writing is judged next tick, never overwritten with `abandoned`.

## Change-bus consumer - `info.watch-events` (archiver#369)

Watcher's observed edges (`change_detected`, `watch_error`, `watch_recovered`), the design's
"Watcher reports; Archiver decides who hears". Group **`archiver.watch-events`**, consumer
**`archiver-watch-events-1`**, created at `0`, same two gates as `archiver.revisions`.
`src/core/changes/watch_events_consumer.py`; the write is
`services/notification_dispatch.record_fact`. Per fact:

- **One row per matching subscription** in `notification_dispatches`, composed at consume
  ([SCHEMA_BUS.md](SCHEMA_BUS.md)), acked after the commit. A fact that already has rows is
  acked without composing.
- **An archived, unwatched or host-suspended item still gets its fact**: it happened before the
  state changed.
- Unknown or revoked `info_item_id` → ack + WARNING. A non-ULID one → handler poison.
  `check_rejected` → closes its check-now command (#370 D3): `rejected_reason` and
  `rejected_at` on `watch_check_commands` by `command_id`, first write wins (a redelivered
  command can mint a second `event_id`); never a notification. An unknown `command_id` → ack +
  WARNING, never the DLQ: never issued, or its item was deleted (commands cascade). If a
  retrieval sent it (#714), the first rejection also requeues or fails that row. Another decoded type → ack + WARNING. A type
  co-core can't decode → `undecodable`, reprocessed after an upgrade.
- T and the text reader are bound by the lifespan (`bind_context`), so reprocess decides a
  fact exactly as the loop does.

Shadow, the drain, reminders and T: [NOTIFICATIONS.md](NOTIFICATIONS.md#dispatch-on-events-archiver369).

## Triaging the three DLQs (archiver#238, #399)

Every group consumer quarantines into `<topic>.dlq`, and archiver is the named
drainer of all three queues (CannObserv/broker#1 Phase 5; `info.watch-events.dlq` since
CannObserv/broker#93). Broker detects a
non-resting queue, dumps its entries under `dlq-evidence/` on the broker node,
and names archiver; archiver reads the payloads and decides. The resting depth
is 0, and the dashboard bus panel shows each queue's depth.

`src/core/changes/dlq_triage.py` does the work, behind the dashboard's **Bus
triage** screen (`/dashboard/bus-triage`, archiver#271: one section per
`TRIAGE_DLQS` queue, per-entry Reprocess and Discard, linked from the Consumers
badge in every state; [BUS_TRIAGE.md](BUS_TRIAGE.md)) and three operator routes:

```bash
H='X-API-Key: <admin key>'; Q=http://localhost:8000/api/v1/tools/dead-letters/content.revisions.dlq
curl -s -H "$H" "$Q"                          # list: a read of prod's broker
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d '{"entry_ids": ["<entry_id>"]}' "$Q/reprocess"   # skew: run the handler, then delete
curl -s -X POST -H "$H" -H 'Content-Type: application/json' \
  -d '{"entry_ids": ["<entry_id>"]}' "$Q/discard"     # everything else, once decided
```

**Discard and reprocess are production writes by design.** The queues exist
only on prod's broker, the dev server is bus-dormant (409), and a scratch bus
holds none of prod's entries. Reprocess also writes prod's database, through
the same handler the consumer loop runs. Both are an operator's decision about
named entries. An agent does not run them unasked - by curl or through the
screen - and they are not verification the 8001 rule covers.

- **Why it was parked comes with the entry.** Since co-core 0.19.1
  (cannobserv#474) each item's `provenance` carries the original `source_id`,
  the `group` and `consumer` that parked it, and a `reason` that quarantine
  writes with a fixed prefix: `handler poison: ` from a handler's
  `POISON_ERRORS`, `undecodable: ` from a frame `from_wire` refused. `parked_as`
  is that prefix, parsed. An entry written before 0.19.1 has none of this; its
  `dead_lettered_at` (taken from the entry id) is the way back to the journald
  line (`Quarantining unusable message` / `Dead-lettering undecodable frame`),
  while retention lasts (null past year 9999: [BUS_TRIAGE.md](BUS_TRIAGE.md#an-id-past-year-9999)).
- **What the disposition is.** `handler_poison` (`InvalidFingerprintError`,
  `InvalidInfoSourceIdError` on revisions, `InvalidFactError` on watch-events) is deterministic producer data:
  discard it and file on the producer. `undecodable` with `decodes: true` is
  **version skew**: a producer shipped an `event_type` or schema before archiver
  upgraded co-core. Reprocess it. `undecodable` that still does not decode is
  usually producer residue too.
- **Reprocess is safe to try on anything owned.** It runs the queue's own
  handler (`handle_message` in `consumer.py` / `artifacts_consumer.py`) on the
  wire half, under the original `source_id`, and deletes only what the handler
  settles. The handlers are idempotent under redelivery, so a duplicate
  dead-lettering or a retry after a lost delete reply applies nothing twice.
  Each id comes back with an `outcome`; only `reprocessed` removed the entry.
  `rejected` is handler poison (discard it), and `failed` is anything else, such
  as the database down (retry it). It never re-`XADD`s onto the source stream:
  broker's ACL refuses that, and `content.artifacts` is broadcast.
- **Only owned entries run.** A fact stream's DLQ is shared: every consuming
  service's group dead-letters into `<topic>.dlq`. `owned` means archiver's
  own group for that topic parked it. Reprocess leaves anything else as
  `not_owned`, including an entry with no provenance, which nothing proves is
  archiver's. Discard does not filter, because deciding the queue is archiver's
  role; read `provenance.group` first.
- **A frame can be parked twice.** `dead_letter` XADDs before it acks, so an ack
  lost after the XADD parks the frame again on its next claim. Two items with
  the same `(provenance.group, provenance.source_id)` are one frame. Reprocessing
  both is harmless; count them once.
- **`XDEL` by id, never `XTRIM`.** A cap discards entries nobody read, and
  broker's detector rests on a resting depth of 0. Each frame is logged in full
  (`Discarding dead letter`, `Reprocessed dead letter`) before its delete,
  because broker's capture runs on its own tick and an entry deleted between
  ticks would otherwise leave no record. Ids must be exact `<ms>-<seq>`, each
  half a uint64: `XRANGE` reads `-`, `+` or a bare `<ms>` as a range, and Redis
  refuses a half past uint64 mid-request, after the ids before it were handled.
- **A 503 is not "nothing happened".** A broker failure part-way through
  returns the progress in `data`: discard's `discarded` / `not_found`,
  reprocess's `results`, and both routes' `in_doubt`, the id whose `XDEL` was in
  flight. Re-list before retrying it; for reprocess its handler had already
  committed, so a retry is harmless. The journald records are
  `Discard interrupted by a broker failure` and
  `Reprocess interrupted by a broker failure`.
- **The allowlist is derived, and one decision with broker's ACL.**
  `TRIAGE_DLQS` comes from `bus_health.OWNED_GROUPS`, so a new consumer group
  becomes triageable automatically; a test makes it bring a reprocessor, and
  its deletes fail NOPERM until broker's `(+xdel ...)` selector names the
  queue. Anything else is a 422, including the stream a queue copies.

## Consumer names are a monitoring contract (archiver#156)

Each group consumer names itself from its group -
`resolve_consumer_name("archiver.revisions")` -> **`archiver-revisions-1`**,
`archiver.artifacts` -> **`archiver-artifacts-1`**, `archiver.watch-events` ->
**`archiver-watch-events-1`** (#369). The name is broker-visible in
`XINFO CONSUMERS`, so it is as fixed as the group name and derived in one place
(`src/core/changes/group_consumer.py`) rather than written out per stream.

It is **stable across restarts on purpose**. The previous `{hostname}:{pid}`
spelling minted a new registration on every restart and nothing ever called
`XGROUP DELCONSUMER`, so orphans accumulated without bound - seven on the
production broker by 2026-08-27, six dead. A stable name makes a restart *reuse*
its registration, which is why there is no shutdown cleanup hook (a `SIGKILL`
would skip one) and no startup reaper (with the name stable, the orphan set is
permanently empty; the one-time cleanup of the pre-fix orphans is a runbook step
in `deploy/README.md`).

Two facts that make this stream of registrations confusing to inspect, both
measured rather than assumed:

- **Registration happens on delivery, not on read.** An `XREADGROUP` returning
  zero entries does not register the consumer, and neither does an `XAUTOCLAIM`
  that claims nothing. So a healthy consumer on a quiet stream is **absent** from
  `XINFO CONSUMERS` - `archiver.artifacts` correctly reported 0 consumers for
  over a week on an empty stream. Absence is not evidence of a wedged consumer;
  the journal's `Bus consumer starting` line is.
- **`systemctl show archiver -p MainPID` is the `uv` wrapper**, not the uvicorn
  child that joins the group. Matching a registration against `MainPID` looked
  like a miss while the consumer was healthy. The stable name removes the
  question; the `-1` slot is not a pid.

The `-1` is a slot. `deploy/archiver.service` runs uvicorn with no `--workers`,
so there is exactly one member per group. Adding members assigns `-2` upward and
**must first raise `quarantine_undecodable`'s `min_idle_ms`** above the
expected per-message processing time - see that docstring.

## Change-bus tail - `info.watch-status` (archiver#151)

The return leg of the announcement channel: Watcher broadcasts the generation it
has *applied* plus scheduler state and observation freshness
(`co_core.pure.models.changes.WatchStatusState`, cannobserv#321; producer
CannObserv/watcher#264); Archiver tails it into the persisted `watch_status`
cache and renders the watched-item panel from local state with **zero SDK
calls**. `src/core/changes/watch_status_consumer.py` holds the loop;
`src/core/services/watch_status.py` the apply. It runs under the FastAPI
lifespan, dormant unless `ARCHIVER_REDIS_URL` is set - deliberately **not**
gated on `ARCHIVER_BUS_CONSUMER`: that gate exists because a group consumer
removes messages from production's PEL, and a groupless tail removes nothing.

Shape is the config/state-stream posture, not the fact-stream one: groupless
`AsyncBusTailReader`, LWW per `info_item_id` in stream order, replay from `0-0`
on cold start, **no DLQ**. Restart resumes from the `bus_tail_cursors` row,
advanced in the same transaction as each apply.

**Three dispositions, because "retry forever" is a stall on this stream.** With
no DLQ and a cursor that only advances on success, a message that can never
succeed would spin indefinitely - silently, once log throttling kicks in. So:
a frame that will not *decode* is logged and skipped; a decoded message the
registry can never *write* (`DataError`, `IntegrityError`, `ProgrammingError`,
`NotSupportedError` - redelivery reproduces them exactly) is logged at ERROR
and skipped; anything else (the database down, a bug of ours) rewinds the
reader and retries. Skipping is safe here only because this is last-write-wins
state - the producer's periodic republish restores whatever a skip dropped -
and the classification is an allow-list on purpose: an unclassified failure
keeps retrying loudly rather than silently eating the stream.

Per message: unknown or malformed `info_item_id` → drop (the registry is the
authority on what exists); `revoked` → delete the cache row (idempotent);
otherwise upsert, and when `last_observed_at` is present, write it through to
`info_sources.last_observed_at` under the monotonic and binding-age guards
([docs/SCHEMA_SOURCES.md](SCHEMA_SOURCES.md)). Consumer rules the panel enforces: `health ==
"ok"` is the only healthy value (open vocabulary; unknown tokens render
verbatim as non-healthy); next-due derives from `last_attempt_at` +
`applied_interval`, announced `watch_spec.interval` as fallback; announced
(`info_items.announcement_generation`) vs applied generation is the drift
detector, aged from `info_items.announced_at` with a 15-minute alert threshold
(`src/dashboard/watch_panel.py`).

A frame also moves the item's open retrieval (archiver#714): the first ack of a newer
generation releases a queued one, and an `error` whose attempt is later than its command
fails a sent one.

**Nothing here may block a registry write** - this is observability and drift
detection. A stale or absent status row degrades the panel, and holds a queued
retrieval until 15 minutes after its announcement.
