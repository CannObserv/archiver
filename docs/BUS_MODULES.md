# archiver - the bus modules (`src/core/changes/`)

What each module under `src/core/changes/` does and why it is shaped so: the
annex to the layout tree in [ARCHITECTURE.md](ARCHITECTURE.md). The contracts are
[BUS.md](BUS.md) (producing), [BUS_CONSUMERS.md](BUS_CONSUMERS.md) (consuming) and
[BUS_CLIENT.md](BUS_CLIENT.md) (the shared client).

```
  changes/                     The background asyncio tasks and their shared
                               pacing. group_consumer.py owns the consumer-group
                               loop — read, claim, quarantine, ack, back off,
                               re-arm — and is SHARED by every group consumer
                               rather than copied: nearly every line encodes an
                               incident or a review finding, and a copy inherits
                               those once and then drifts. artifacts_consumer.py
                               applies replication outcomes from content.artifacts
                               (archiver#170) — public_url's automated writer —
                               and persist outcomes (archiver#276, via
                               services/persist_writeback.py) and media
                               outcomes (archiver#662, services/
                               media_preservation.py); derived_consumer.py
                               applies processing facts from content.derived
                               (archiver#662, services/processing_requests.py):
                               group archiver.derived, from $, no DLQ, another
                               issuer's fact acked at DEBUG;
                               replication_reaper.py closes commands that produced
                               no fact at all, on a timer because it detects an
                               absence, and re-issues silent persist commands
                               (services/persist_issuance.py, which also issues
                               content.persist on receipt, archiver#276), and
                               abandons silent content.media commands on their
                               own horizon, and silent content.process commands
                               past 24 h (archiver#662), and unanswered
                               retrievals past 3 h (archiver#714).
                               publisher.py drains changes_outbox to
                               info.changes; consumer.py ingests
                               source_revision_observed from content.revisions
                               (archiver#139) and is gated on
                               ARCHIVER_BUS_CONSUMER; backoff.py holds the
                               retry/log-throttle constants both use — shared,
                               not copied, because they encode incident history
                               (#107, #128). diagnostics.py renders an exception
                               plus its __cause__/__context__ chain for both
                               paths: co-core's wrappers name only the
                               event_type, so repr() alone drops the remedy —
                               and that string is the whole diagnostic a
                               dead-lettered row or a quarantined message leaves
                               (#141). dlq_triage.py lists, discards and
                               reprocesses the three DLQs archiver drains
                               (archiver#238) - XDEL by id, never XTRIM;
                               reprocess runs the consumer's own
                               handle_message on owned entries only.
                               outbox_triage.py is the exit from a
                               dead-lettered outbox row (archiver#191):
                               discard or rearm, by row id only.
                               outbox_prune.py is the published-row
                               retention pass (archiver#189) - it rides the
                               drain loop rather than a systemd timer, because a
                               timer would need a third holder of
                               ARCHIVER_ALLOW_PRODUCTION_DB; live and
                               dead-lettered rows are never pruned.
                               registry_snapshot.py is the info.registry
                               full-set republish timer — direct publish,
                               bypassing the outbox (no transactional obligation
                               to carry), no retry (the next period is the
                               repair), reading generations without bumping
                               (#141). fetch_policy_snapshot.py is the same
                               for content.fetch-policy (#366): every Domain
                               and tombstone each 300 s, the cap floored at
                               ten complete sets. The event
                               payload models live in co-core since #106, not
                               here. watch_status_consumer.py tails
                               info.watch-status groupless (AsyncBusTailReader,
                               archiver#151) into the watch_status cache —
                               resumes from bus_tail_cursors, no DLQ, and
                               deliberately no ARCHIVER_BUS_CONSUMER gate: a
                               tail removes nothing from a group PEL.
                               bus_client.py builds the one Redis client all seven
                               loops share, with an explicit connection policy
                               (archiver#193) - never a bare from_url, which was
                               safe only while the broker was on loopback. Its
                               socket_timeout has a FLOOR, not a ceiling:
                               redis-py does not extend it for a blocking
                               command, so a value at or below a loop's BLOCK
                               raises on every idle read. It also carries the
                               startup reachability probe, because from_url is
                               lazy and nothing else would notice a broker that
                               is configured but down. read_windows.py holds the
                               blocking-read windows those consumers use, split
                               out as a LEAF so bus_client can derive its timeout
                               without importing the consumer modules - that
                               inversion put client construction downstream of
                               the loops consuming its client, and would become
                               an import cycle the moment a consumer built its
                               own client.
```
