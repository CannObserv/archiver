# deploy/

Systemd units for the Archiver VM. **Every unit runs `/srv/archiver/live`, a
release `scripts/deploy.sh` built from a pushed main commit, never this
checkout, and the deploy installs the units from that release** (archiver#330;
[docs/DEPLOYMENT.md § Releases](../docs/DEPLOYMENT.md#releases-archiver330)). A
unit edit ships like code: merge it, run `scripts/deploy.sh`. The host configs
below are compared by each deploy and installed by hand.

**Every service runs as `archiver`** (bar the backup, as `archiver_backup`), a system user with no login and no home, and
is sandboxed (`ProtectSystem=strict`, `ProtectHome=yes`), running the release venv's own
entry points, never `uv run` (archiver#339; [docs/DEPLOYMENT.md § The service
user](../docs/DEPLOYMENT.md#the-service-user-archiver339)). `/etc/archiver/.env` is
`root:root 0600`: systemd reads it before it drops to `User=`.

**No unit starts python through `live`** (archiver#594, skills#649). Python
takes `sys.prefix` from the path it was started by, so
`/srv/archiver/live/.venv/bin/python` would import the next release's packages
once a deploy moves `live` under a running timer job. The oneshots start
`/bin/sh -c 'exec "$$(pwd -P)/.venv/bin/$$0" "$$@"' python -m <module>`:
`WorkingDirectory=/srv/archiver/live` is resolved when the unit starts, so
`pwd -P` names that release; `exec` keeps python the main PID; and
`SyslogIdentifier=%N` tags the journal with the unit's name, not `sh` (it was
`python` before). `archiver.service` is exempt: `.venv/bin/uvicorn`'s shebang
names its release, and every deploy restarts it. `tests/deploy/test_unit_exec.py`
holds these rules, and `scripts/deploy.sh` checks that the wrapped
`.venv/bin/<program>` exists in each release it builds.

| Unit / file | Type | Purpose |
|---|---|---|
| `archiver.service` | service | The live API on port 8000 (see CLAUDE.md -> Server Lifecycle). Its `ExecStartPre` asserts the Redis >=7.0 floor when the bus is active. It checks in to co-status's `co-archiver-live` while its bus loops progress, and bounds restarts at 5 in 300 s (`docs/MONITORING.md` § Liveness). The one Notifier client (#368): its URL and opt-in are the unit's own `Environment=` lines, the key a `LoadCredential=` with no fallback, so `scripts/deploy.sh` refuses a host without `/etc/archiver/notifier.key` (`docs/NOTIFICATIONS.md` § The credential). The processor-text reader (#367): the bucket is its own `Environment=` line, the key `/etc/archiver/processor-text-reader.json` a `LoadCredential=` **with** an empty fallback, so a missing key only leaves diffs unavailable (`docs/NOTIFICATION_COMPOSER.md`). The capture image reader (#380 D4) takes the same shape, `capture-reader` from `/etc/archiver/capture-reader.json`, live since its flip on 2026-11-12 (`tests/deploy/test_archiver_unit_capture_reader.py`; `docs/ENVIRONMENT.md`). The processing output reader (#662 slice C) takes it too, `alignment-reader` from `/etc/archiver/alignment-reader.json`, live since its flip on 2026-12-19 (`tests/deploy/test_archiver_unit_alignment_reader.py`; `docs/PROCESSING.md` § Provisioning). `ARCHIVER_PUBLIC_BASE_URL` is its line too. |
| `archiver-bus-health.service` | service (oneshot) | One WARN-only tick of the **outbox** probe: depth, oldest-unpublished age, dead-lettered count (#130, reduced by #193). Never blocks anything; see *Outbox health timer* below. |
| `archiver-bus-health.timer` | timer | Runs the probe every 10 min. Enable with `systemctl enable --now archiver-bus-health.timer`. |
| `archiver-pm-org-refresh.service` | service (oneshot) | One sweep of the Power Map org follower: one batch read per 100 linked orgs, with their stored ETags (#332), applying renames, merges and misses to `pm_organizations` (#305). Exits 0 with no database access when `ARCHIVER_POWER_MAP_API_KEY` is unset. See *Power Map org follower* below. |
| `archiver-pm-org-refresh.timer` | timer | Runs the follower hourly. Enable with `systemctl enable --now archiver-pm-org-refresh.timer`. |
| `archiver-temporal-boundary.service` | service (oneshot) | The daily temporal-profile boundary (#365): recomputes every profile for the UTC day, fires due post-actions, and announces through the outbox what moved. Idempotent per day. See *Temporal-profile boundary* below. |
| `archiver-temporal-boundary.timer` | timer | Runs it at 00:05 UTC, `Persistent=true`. Installed by `scripts/deploy.sh`; enable once with `sudo systemctl enable --now archiver-temporal-boundary.timer`. |
| `archiver-drift.service` | service (oneshot) | The drift check (#338): asks GitHub whether live lags `origin/main` in code that runs, and checks in to Status's `co-archiver-drift`. No env file, no database; the Status key arrives as a `LoadCredential=`. See [docs/MONITORING.md § The drift check](../docs/MONITORING.md#the-drift-check-archiver338). |
| `archiver-drift.timer` | timer | Runs the check hourly. `scripts/deploy.sh` installs it and never enables it: enable once with `sudo systemctl enable --now archiver-drift.timer`. |
| `archiver-backup.service` | service (oneshot) | The nightly dump (#233): `pg_dump` of `archiver` as its own user **`archiver_backup`** (the one service not run as `archiver`: peer auth to a `pg_read_all_data` role, no database credential), verified, created create-only in `gs://co-gcs-archiver-backup`, then a check-in to Status's `co-archiver-backup`. No env file; the GCS and Status keys arrive as `LoadCredential=`. See [docs/BACKUP.md](../docs/BACKUP.md). |
| `archiver-backup.timer` | timer | Runs the dump at 03:17 UTC, `Persistent=true`. Installed by `scripts/deploy.sh`, never enabled by it: enable once, after a hand run succeeds, with `sudo systemctl enable --now archiver-backup.timer`. |
| `needrestart.conf.d/archiver.conf` | needrestart drop-in | `$nrconf{restart} = 'l'`: apt's hook lists restarts and never performs them, so a security update cannot restart Postgres or archiver mid-apply (#278). Install with `sudo install -m 644 deploy/needrestart.conf.d/archiver.conf /etc/needrestart/conf.d/`. |
| `apt-preferences.d/nodesource.pref`, `apt-preferences.d/tailscale.pref` | apt pins | Scope each third-party origin the patching knob follows (`.skills/patching-hosts`) to the packages it was added for: the origin's catch-all at 100, below Ubuntu's 500, and its own packages at 600 (#375). Without them a followed origin ties Ubuntu at 500, and the maintenance lane would take any package it serves under an Ubuntu name. Install with `sudo install -m 644 deploy/apt-preferences.d/nodesource.pref deploy/apt-preferences.d/tailscale.pref /etc/apt/preferences.d/`. |
| `99-archiver-memory.conf` | sysctl drop-in | `vm.min_free_kbytes = 65536`: the atomic-allocation reserve no cgroup setting can provide (#237). `vm.swappiness = 10`: the 4 G swapfile is a last resort (#286). See *Host memory posture*. |
| `system.slice.d/10-memory-protection.conf`, `system-postgresql.slice.d/10-memory-protection.conf` | slice drop-ins | The `MemoryLow=` grants without which a unit's own floor is inert (#237). |
| `postgresql@16-main.service.d/10-memory.conf` | service drop-in | Postgres's `MemoryLow=` floor (#237). |
| `tailscaled.service.d/10-oom.conf` | service drop-in | `OOMScoreAdjust=-400`: after the sessions, before archiver (#285). See *Host memory posture*. |
| `postgresql/16/main/environment` | cluster environment file | `PG_OOM_ADJUST_VALUE = -500` for postgres's children, which `pg_ctlcluster` reads from here and nowhere else (#285). Installed to `/etc/postgresql/16/main/`, owner `postgres`. |

**The broker is not deployed from this repo.** The broker's tuning (now
`CannObserv/broker:deploy/redis.conf.broker`), its parity test, and the
broker-side half of the health probe moved to
[CannObserv/broker](https://github.com/CannObserv/broker) under archiver#193 D6,
when the broker stopped sharing a host with archiver. What lived here had begun
measuring archiver's disk and archiver's systemd. The cluster stream inventory
went with them, to `CannObserv/broker:docs/STREAMS.md`.

It left here as `redis-server.dropin.conf` and did not survive the move under
that name: on the dedicated node the tuning is appended to `redis.conf`
(broker#1 Phase 5, archiver#196), and the drop-in slot carries unit ordering
only.


## Host memory posture (archiver#237, archiver#286)

This VM is 7.7 GiB with a 4 G swapfile on a 30 GB disk (resized 2026-09-29,
archiver#286; 3.8 GiB and no swap before), and runs `archiver.service`, Postgres
and interactive agent sessions on one kernel. The RAM is headroom, not immunity:
broker was already 8 GiB when it lost its bus. Sessions read `oom_score_adj`
**0** (measured 2026-09-29, after `exe-init` 14fd603 replaced a build that
started them at -1000, archiver#285; unchanged across the #286 reboot), so a
killer *can* take one, and `OOMScoreAdjust=` below is what puts it ahead of the
production service. An atomic allocation cannot wait for swap, so past the
reserve the kernel fails one in an unrelated process instead - how
CannObserv/broker lost its bus for 57m 48s on 2026-09-16
(gregoryfoster/skills#295). Six parts, none a substitute for another:

| Part | Where | Why |
|---|---|---|
| Pin the SocratiCode server | `~/.socraticode/pin`, `SOCRATICODE_SPEC` | Removes the 1.2 G install-at-launch peak; see `docs/SOCRATICODE.md` |
| Reserve | `MemoryLow=` on `archiver.service` (256M) and postgres (320M), granted on `system.slice` (576M) and `system-postgresql.slice` (320M) | Keeps the working sets resident under reclaim. The slice grants are load-bearing: this cgroup2 mount has no `memory_recursiveprot` and `system.slice` ships 0 |
| Deprioritise | `OOMScoreAdjust=-500` on `archiver.service`; Debian's -900 on the postmaster (its children: *Order the tail*) | Behind everything killable, never -1000 |
| Kernel reserve | `vm.min_free_kbytes = 65536` (kernel default here: ~11 MB, computed) | The only buffer for atomic allocations, which cannot wait for swap. The cohort's absolute figure, not a share of RAM (CannObserv/replicator#99) |
| Swap | 4 G `/swapfile`, `vm.swappiness = 10` | Gives reclaim a slow path for anonymous pages instead of a hard ceiling. Reclaim weighs anonymous pages against cache 10:190 (60:140 at the default; classic LRU, multi-gen LRU is off here), so anonymous memory is scanned ~1/19 as hard - some swap use is expected, not a symptom; replicator's figures (CannObserv/replicator#99) |
| Order the tail | `OOMScoreAdjust=-400` on `tailscaled`; `PG_OOM_ADJUST_VALUE = -500` for postgres's children | Both sat at 0, level with the sessions. The kernel takes sessions and small daemons (0, the largest first), then the tunnel, then production |

**earlyoom is declined, measured at 0 (#285).** With sessions at 0 the kernel
already takes a session first: on 2026-09-29 the kernel's order, earlyoom's
package defaults and a tuned `--prefer`/`--avoid` all named the same first
victim, a session `MainThread` (470 MiB). What earlyoom changed was timing - it
killed at 10-12% available (391-469 MiB, at 3.8 GiB), page cache the kernel
reclaims before it kills anything - and, tuned, a protected tail, which the
kernel honours from `OOMScoreAdjust=` directly. Memory PSI read 0 and no boot
since 09-04 logged an OOM or an allocation failure. The comparison is on #285;
it matches CannObserv/power-map#588. (#237 declined it at -1000 for a different
reason: it skips a -1000 process as the kernel does.) If it is ever
reconsidered, swap is now present, so it needs `-s 100,100`: the default `-s 10`
waits until swap is ~90% used (host-memory.md section 4).

**Postgres's children take their score from the cluster, not systemd.**
Debian's unit gives the postmaster -900 and sets `PG_OOM_ADJUST_FILE`, so each
child writes `PG_OOM_ADJUST_VALUE` after fork - default 0. `pg_ctlcluster`
starts the postmaster on `/etc/postgresql/16/main/environment` alone, so a
systemd `Environment=` never reaches it: set there, the children still read 0
after a restart. The file is read at start - restart `postgresql@16-main`
(about 2.5 s; the outbox publisher logs one error and recovers).

`tests/deploy/test_memory_reservation.py` pins the 0 reading live: if a session
reads -1000 again, the kernel can no longer take one - check
`/exe.dev/bin/exe-init --version` and reopen #285.

Install, or restore after a rebuild:

```bash
# Create once: mkswap on a live swapfile rewrites the header the kernel is using
[ -e /swapfile ] || { sudo fallocate -l 4G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile; }
swapon --show=NAME --noheadings | grep -qx /swapfile || sudo swapon /swapfile
grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
sudo install -m 644 deploy/99-archiver-memory.conf /etc/sysctl.d/
sudo sysctl --system
for d in system.slice.d system-postgresql.slice.d postgresql@16-main.service.d tailscaled.service.d; do
  sudo install -D -m 644 "deploy/$d/"*.conf -t "/etc/systemd/system/$d/"
done
sudo systemctl daemon-reload          # applies every MemoryLow=, restarts nothing
scripts/deploy.sh                     # installs the units; OOMScoreAdjust= applies at its restart
sudo choom -p "$(systemctl show tailscaled -p MainPID --value)" -n -400   # or restart tailscaled
sudo install -m 644 -o postgres -g postgres deploy/postgresql/16/main/environment /etc/postgresql/16/main/
sudo systemctl restart postgresql@16-main   # the postmaster reads it at start
```

**Verify the effective protection, never `systemctl show`.** A unit keeps at
most the smallest `memory.low` on its way up; the live tests in
`tests/deploy/test_memory_reservation.py` walk the real `ControlGroup` and read
the MainPID's `oom_score_adj`, and skip on any other host. Re-size a floor when
its unit's `memory.peak` outgrows it, and keep each slice's grant at exactly the
sum of its children's.

## co-core from the co-pypi index (archiver#498)

`co-core` / `co-core-aio` resolve from cannobserv's Artifact Registry index
`co-pypi`, each file held to `uv.lock`'s sha256. **No unit fetches anything**
(archiver#330 D10): `scripts/deploy.sh` builds each release's venv through the
release's own `scripts/co-pypi.sh`, so a start never depends on the index.

Requirements on the VM:

- The read-only `co-pypi-reader@co-gcs` key at
  `/etc/archiver/co-pypi-reader.json` (`root:exedev 0640`), named in
  `/etc/archiver/deploy.env` as `GOOGLE_APPLICATION_CREDENTIALS`, which only
  the deploy reads. It needs `roles/artifactregistry.reader` on `co-pypi`.
- `uv` (already required). The wrapper mints the token with `google-auth`
  from `uv.lock`'s `co-pypi` group, so no Cloud SDK is needed.

A checkout or worktree syncs with `bash scripts/co-pypi.sh uv sync`
([docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md), The co-pypi index). CI is keyless:
WIF as the same reader, `.github/workflows/ci.yml`.

## Redis change bus - archiver's side

Archiver **publishes** `info.changes`, `info.registry` and `content.replicate`,
**consumes** `content.revisions`, `content.artifacts` and `info.watch-status`,
and triages the DLQs of the two streams it consumes - `content.revisions.dlq`
and `content.artifacts.dlq` (list, discard and reprocess since #238; runbook in
`docs/BUS_CONSUMERS.md`). It no longer *operates* the broker: archiver#193
D6 moved that role, its tuning, and the cluster stream inventory to
CannObserv/broker.

**Not every `*.dlq` on the broker (#162 is superseded).** broker#1 Phase 5
split that role, and the cluster-wide claim was a corollary of operating the
instance that lost its premise with the move: **broker** detects any
non-resting `*.dlq`, captures the entries durably on first sight, and names the
owner; **the stream's own consumer** triages and trims. `content.fetch.dlq` and
`content.replicate.dlq` are replicator's, not archiver's. Triage is a judgment
about payloads, so it belongs with whoever can read them - archiver#162's 110
entries were replicator's writes, of watcher's commands. The old role would
also need instance-wide `SCAN` plus a grant on every other service's queues
under D3's per-service ACL users, which is a hole through the one model whose
payoff is that archiver cannot name `content.blobs`.

`ARCHIVER_REDIS_URL` is the only switch - unset means bus-dormant, and the
connection string is all that changes to point at a different broker.

### The two retention knobs archiver owns

Both are producer-side, and both are the *source of truth* for a warning
threshold in the broker repo's probe (see `docs/BUS-HEALTH.md` there,
"Mirrored constants"). An unmirrored **raise** leaves that threshold
stale-low, so it warns early rather than going quiet. An unmirrored
**lowering** is the direction that can miss. For `info.changes` it does: the
threshold goes stale-high, and the range between the two is unreported
(CannObserv/broker#40). For `info.registry` it does not, because the mirror
also bounds broker's `entries-removed` check (CannObserv/broker#42), and that
check fires at each trim at the real cap.

- **`ARCHIVER_REDIS_STREAM_MAXLEN`** (default 100000) caps `info.changes`
  operator-side, via a periodic `XTRIM ... MAXLEN ~ N` on the drain loop.
  Operator-side rather than co-core's XADD-time trim is a **choice, not an
  absence**: `info.changes` is a fact stream nothing replays, so its cap is
  housekeeping and belongs on the operator's cadence. The drain loop trims an
  **explicit allowlist** - `trim_topics`, literally `{info.changes}`, set in
  `src/api/main.py` and pinned by a test (#239) - never "every topic
  published to". It is one decision with broker's ACL grant, `+xtrim` on
  `~info.changes` alone (CannObserv/broker#34, pinned by broker#55): widen one,
  widen the other. The two DLQs are outside it: the drainer (#238) disposes with
  `XDEL` under its own `+xdel` selector, broker cut their `+xtrim`
  (CannObserv/broker#59), and they never join `trim_topics`.
  `content.replicate` is absent from it by design - capping a command stream
  deletes commands the consumer group has not delivered and orphans the PEL
  entries naming them (#169) - and `info.registry` for the reason below.
- **`ARCHIVER_REGISTRY_STREAM_MAXLEN`** (default 1000, floored at ten complete
  sets, #373) caps `info.registry` on **every publish** instead (#141), because
  consumers boot by replaying from `0-0` and the floor is "at least one full
  snapshot plus the deltas since" - a consumer contract, not operator
  housekeeping. Never sized from the `info.changes` number. Snapshot period:
  `ARCHIVER_REGISTRY_SNAPSHOT_INTERVAL` (default 3600s); operator
  republish-now: `POST /api/v1/tools/republish-registry-announcements`.

### The `OOM` lockstep, which now spans two repositories

`OutOfMemoryError` is classified **transient** in `_TRANSIENT_PUBLISH_ERRORS`
(`src/core/changes/publisher.py`), so a memory incident caused by *any* stream
on the shared broker stalls publishing without dead-lettering valid events.
That is only correct because the broker runs `noeviction` with an explicit
`maxmemory` cap, which lives in
`CannObserv/broker:deploy/redis.conf.broker`.

**The cap and that classification are one decision - do not change either
alone (archiver#193 R5).** No test spans the two repositories; each side names
the other in a comment, and that pair of pointers is the whole mechanism.

### Outbox health timer (#130, reduced by #193)

`archiver-bus-health.{service,timer}` - a periodic oneshot
(`OnUnitActiveSec=10min`), WARN-only to journald, running
`python -m src.core.bus_health`. Per tick it runs the #112 outbox stats query
from **outside** the publisher process: depth, oldest-unpublished age,
dead-lettered count. The dead-lettered WARN clears only when an operator
discards or rearms each row by id (#191; runbook in `docs/BUS.md`) - nothing
ages one out.

That last point is why it survived the split rather than being retired in
favour of the #147 dashboard panel. The publisher's own "Outbox stats" line
rides the drain loop and therefore vanishes exactly when the publisher is
down - the state an operator most needs told about - and a journald line fires
whether or not anyone is looking at a page.

Everything else it used to do is now `broker-bus-health.timer` in
CannObserv/broker, running on the broker's own node: memory headroom,
per-stream `XLEN`, last-entry age, the two-tick `XPENDING` rule, the DLQ
sweep, and disk. The state file that carried the two-tick rule between oneshot
runs went with it, so this unit is stateless and takes no arguments.

The service unit holds the second sanctioned
`Environment=ARCHIVER_ALLOW_PRODUCTION_DB=1` (read-only outbox query; the
guard's rule - units, never env files - is unchanged) and must never set
`ARCHIVER_BUS_CONSUMER`. Since the reduction it opens no Redis connection at
all. `tests/deploy/test_bus_health_units.py` pins all of that, plus
installed-copy parity.

### Power Map org follower (#305)

`archiver-pm-org-refresh.{service,timer}` - an hourly oneshot running
`python -m src.core.tools.refresh_orgs`. It re-checks every Power Map org an
item links and writes the answer to `pm_organizations`; a merge also re-points
`info_items.pm_org_id`. Semantics live in `docs/SCHEMA.md`, the timer roster in
`docs/DEPLOYMENT.md`.

Each run reads the linked orgs in random chunks of up to 100, one
`POST /orgs/batch-get` per chunk with the stored ETags (#332), plus one for a
chunk's merge winners; calls are paced at 2 req/s for Power Map's read bucket. A
429's `Retry-After` of up to 60 s is waited out once, and a longer one ends the
run; so does any call that gets no answer. The next hour retries. It logs
`Power Map org refresh finished` with `calls` and outcome counts, and
`pm_org_renamed`, `pm_org_merged` and `pm_org_missing` at WARNING
(`sudo journalctl -u archiver-pm-org-refresh`).

Each configured run then checks in once to co-status's `co-archiver-pm-org-refresh`
(#476): `ok` when every linked org answered, `alert` when any got no answer. The
check-in never changes the exit code. The unit gets the tenant's `status-checkin-key`
credential and waits for the tailnet; the unit names the monitor id
(`CO_ARCHIVER_PM_ORG_REFRESH_MONITOR_ID`, status#134). Rules and runbook:
`docs/MONITORING.md` § The Power Map follower check.

The service holds the third sanctioned `Environment=ARCHIVER_ALLOW_PRODUCTION_DB=1`,
and the first write-capable one outside `archiver.service`; it must never set
`ARCHIVER_BUS_CONSUMER`. The Power Map key is the switch: with none in
`/etc/archiver/.env` the run logs one line and exits 0 before opening a
database connection. `TimeoutStartSec=900` bounds a sweep well inside the
hourly cadence. `tests/deploy/test_pm_org_refresh_units.py` pins all of that,
plus installed-copy parity.

### Temporal-profile boundary (#365)

`archiver-temporal-boundary.{service,timer}` - a daily oneshot at 00:05 UTC running
`python -m src.core.tools.temporal_boundary`. It recomputes every temporal profile
for the UTC day, one transaction per item, fires a due post-action once, and
announces on `info.registry` (through the outbox; no Redis here) only what moved, so
a second run the same day emits nothing. `Persistent=true` runs a boundary the host
missed as soon as it is back. It logs `temporal boundary finished` with counts, each
firing at INFO, and a malformed profile at WARNING, skipped
(`sudo journalctl -u archiver-temporal-boundary`). Semantics: `docs/SCHEMA.md`.

The service holds the fourth sanctioned `Environment=ARCHIVER_ALLOW_PRODUCTION_DB=1`, and the
second write-capable one outside `archiver.service`; never `ARCHIVER_BUS_CONSUMER`.
`--today YYYY-MM-DD` steps a disposable (`_dev`/`_test`) database across dates;
against production any date but today's UTC exits 2 without writing.
`tests/deploy/test_temporal_boundary_units.py` pins the units and installed-copy parity.

### `archiver.service`'s Redis floor check

The unit declares **no** `redis-server` ordering. It once did - soft
`Wants=`/`After=`, since the outbox tolerates broker downtime - and that was
removed rather than loosened when the broker left the host (CannObserv/broker#1
Phase 3): there is no local unit to order against, and a `Wants=` on one pulls a
retired broker back up.

What remains is an `ExecStartPre` that runs `scripts/check_redis_floor.sh` to
assert the server is >=7.0 (the consumer path's `XAUTOCLAIM` requirement) when
`ARCHIVER_REDIS_URL` is set. That script also reads the **live** `maxmemory` and warns when it is `0` -
the only check that sees the running value rather than the tracked file. It warns
rather than blocks: an uncapped broker doesn't break the producer, and refusing
to start the API over a broker tuning value would turn tuning drift into an
outage. Blocking is reserved for the version floor, where the consumer path is
genuinely broken. Both probes are `INFO` (`server`, then `memory`), so archiver's
broker ACL needs `+info` and **not** `+config|get` - that grant cannot be narrowed
to one parameter on Redis 7.0 and also reads `requirepass` (archiver#257,
CannObserv/broker#50). The probes are `timeout`-bounded (`ARCHIVER_REDIS_FLOOR_TIMEOUT`, default 5s)
so it can never hang startup, and warns when the client lacks TLS support for a
`rediss://` URL; it soft-skips (never blocks) on a dormant or unreachable broker
and blocks only a genuinely-<7.0 reachable one. The client is resolved, not
named (archiver#564): `valkey-cli` (package `valkey-tools`, the broker's own
client since CannObserv/broker#85) if present, else `redis-cli`; with neither it
soft-skips and says so. The success line names the one that ran - `meets the
>=7.0 floor (via redis-cli)` - and either gets the password by `REDISCLI_AUTH`,
never argv (archiver#253). It runs from the live release
(`/srv/archiver/live/scripts/`), so an edit ships with `scripts/deploy.sh`.



### Outbox retention, table side (archiver#189)

The same drain loop deletes
**published** `changes_outbox` rows older than `ARCHIVER_OUTBOX_RETENTION_DAYS`
(default 30; `<=0` disables) every hour, and once immediately on start, in
bounded batches - the publisher is a process issuing DELETEs against the
production table, so it is stated here and not only in the env reference. Never
pruned at any setting: **live** rows (the drain's own queue, where an old row is
the backlog `unpublished_count` / `oldest_unpublished_age_seconds` exist to
surface) and **dead-lettered** rows (the archiver#107 post-mortem record, and
therefore the one set on this table with no retention at all). Watch it with
`journalctl -u archiver | grep 'Outbox prune'` - an "Outbox pruned" INFO line per
pass that deleted something, a WARNING carrying the partial count if a pass
failed partway.

### Activation

Set `ARCHIVER_REDIS_URL=redis://default:<password>@broker:6379/0` in
`/etc/archiver/.env` and restart `archiver`; the outbox publisher starts and
drains to `info.changes`. Roll back by unsetting it and restarting.

The `default:` username is load-bearing. The empty-username form
`redis://:<password>@...` authenticates for redis-py and **fails** for
`redis-cli`, which sends a two-argument `AUTH "" <password>`: the service comes
up green while `check_redis_floor.sh` - this unit's own `ExecStartPre` - goes
silently blind on the >=7.0 floor (archiver#195).


## Stopping a fetch - the operator runbook (archiver#142, archiver#372)

Archiver is the control plane: every lever below but the last is Archiver's, and
only the last works with Archiver down. Which service owns which lever:
the cohort charter, CannObserv/cannobserv
[`docs/BOUNDARIES.md`](https://github.com/CannObserv/cannobserv/blob/main/docs/BOUNDARIES.md)
(placement rule 2: break-glass stays host-local).

- **One item: pause, or archive its watch, on Archiver's dashboard** (or
  `PUT /api/v1/info-items/{id}/watch-active`,
  `POST /api/v1/info-items/{id}/archive`). Either announces `active = false` on
  `info.registry` when the item is announceable (#167); Watcher applies `active`
  unconditionally on reconcile, so a Watcher-local pause is **not sticky** - the
  next announcement reverts it. One control plane, level-triggered: intended, not a bug.

- **One host: archive the Domain on Archiver's dashboard** (or
  `PATCH /api/v1/domains/{name}` with `is_active: false`, or
  `POST /api/v1/domains/{name}/archive`; the dashboard has no `is_active` toggle). Every item on the host announces
  `active = false`, and the host's `content.fetch-policy` frame goes `revoked`
  ([docs/DOMAINS.md](../docs/DOMAINS.md)). Restore (or `is_active: true`) resumes it.

- **Break-glass, Archiver down: Watcher's `suspend_domain` CLI**, run as the
  operator on `co-watcher` (handed over on archiver#372 by Watcher, from
  CannObserv/watcher#372):

  ```bash
  cd ~/watcher
  source scripts/load-env.sh
  # suspend: every item on the host stops being checked from the service's next tick
  WATCHER_ALLOW_PRODUCTION_DB=1 .venv/bin/python -m src.ops.suspend_domain <host>
  # resume
  WATCHER_ALLOW_PRODUCTION_DB=1 .venv/bin/python -m src.ops.suspend_domain <host> --resume
  ```

  - **`.venv/bin/python`, not `uv run`:** `uv run` syncs `watcher.service`'s own
    `.venv` from Watcher's wheelhouse without the service's sha256 check
    (CannObserv/watcher#393). The interpreter doesn't sync, so a break-glass run
    can't change what the service imports. The `uv run` form still works.
  - **`<host>`** is the bare hostname as Watcher stores it: no scheme, no path,
    lowercased (`lcb.wa.gov`).
  - **Exit codes:** `0` done, or already in that state (it says which); `1` unknown
    or archived host; `2` couldn't run (environment not loaded, production opt-in
    missing, database unreachable), one line on stderr.
  - **Depends on Watcher's database only.** Archiver and the broker may be down.
  - **What it stops:** Watcher's checks only. `schedule_tick` stops enqueuing the
    host's items and a queued check no-ops; a `content.fetch` already issued still
    completes. Since F1 (CannObserv/watcher#374) it publishes nothing:
    Replicator's pacing for the host stays Archiver's.
  - **It outlives Archiver's announcements.** Reconcile doesn't touch it, so
    nothing Archiver does resumes it: run `--resume` on `co-watcher`. Archiver
    sees it only as `applied_active = false` on each item's panel ("Resume
    pending" where the item is announced active). Once Archiver is back, archive
    the Domain there too if the stop should last.

There is no finer fallback than the host: an Archiver outage means item-level
pause is unavailable until it returns - the accepted price of one control plane.

The divergence between what was announced and what Watcher is actually running
stays visible either way: `applied_active` and `applied_interval` come back on
`info.watch-status` and render on the InfoItem detail panel, next to the
announced-vs-applied generation drift.
