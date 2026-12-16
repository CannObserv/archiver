# archiver — Deployment & Configuration

Releases and `scripts/deploy.sh`, the service user, reading
production, the co-pypi index, Dependabot and the timers. The environment
variable reference and the dev server's internals are [ENVIRONMENT.md](ENVIRONMENT.md).
The host's place on the tailnet - node identity, the ACL, why the service binds
loopback only (D3) - is [reference/tailscale.md](reference/tailscale.md).

## Releases (archiver#330)

**Production runs a release, never a checkout.** Design and reasons:
[plans/2026-10-09-330-deploy-releases-design.md](plans/2026-10-09-330-deploy-releases-design.md)
(D1-D12), adopted from CannObserv/status's R1-R13.

```
/srv/archiver/                 root:root 0755
  releases/<build>/            git archive of one origin/main commit + its own .venv;
                               root's, read-only; REVISION (12-char SHA) written last
  live -> releases/<build>     archiver.service, archiver-bus-health, archiver-pm-org-refresh,
                               archiver-drift, archiver-temporal-boundary
```

- **Nothing done in `/home/exedev/archiver` reaches a unit**: branch switches, uncommitted
  edits, `uv sync`, hook commits. Units run the release venv's own entry points
  (`.venv/bin/uvicorn`, `.venv/bin/python -m`) from `/srv/archiver/live`, never `uv run`,
  read `/etc/archiver/.env` only, and stamp nothing: `/health`'s `build_id` is the
  release's `REVISION`. The drift check reads no env file at all ([MONITORING.md](MONITORING.md)).
- **Root owns the root, `releases/` and each finished release** (status#14): changing what a
  unit runs takes `sudo`, which journals the command.
- **The units run as `archiver`, not `exedev`** (#339): reading their secrets, or signalling
  or tracing their processes, takes `sudo` too (§ The service user).
- **The venv is copied** (`--link-mode copy`), not hardlinked to `~/.cache/uv`, on
  `/usr/bin/python3.12`; the private wheels are fetched into the release and removed once
  the venv is built (D10).

### `scripts/deploy.sh`

Run as `exedev`, from the checkout, after the PR merges. It reads `/etc/archiver/.env`
through `sudo -n` (root's alone, #339), `dev.env` and `deploy.env` without. It fetches `origin` itself, then
**refuses unless it is itself byte-identical to `origin/main:scripts/deploy.sh`** (CR 10): the
deploy logic is reviewed code like what it deploys, so a branch or an uncommitted edit to the
script cannot decide how production deploys. `git switch main && git pull --ff-only` first.

```bash
scripts/deploy.sh                       # origin/main, once its CI passed
scripts/deploy.sh <build>               # an earlier build since the cutover, green CI: a rollback
scripts/deploy.sh --skip-ci [<build>]   # without asking CI: an emergency, logged
journalctl -t archiver-deploy -n 20     # "CI passed for <build>", "live -> <build> (was ...)"
```

**`shipping-work` offers it** (#457): `.skills/deploy_command` is `setsid -w scripts/deploy.sh`,
so the post-merge "ship it" offers the deploy once, at the merge commit, and runs it only on a
yes. It runs with no terminal and stdin on `/dev/null`, so every `sudo` in it is `sudo -n`: one
that needs a password fails at once rather than prompts. `tests/deploy/test_deploy.py`
refuses a bare one ([SKILLS.md](SKILLS.md) § Ship gate).

**A commit from before releases is refused**, before CI is asked (CR 14): one whose
`deploy/*.service` runs anywhere but `/srv/archiver/live`, or that has no `src/core/build.py`.
Its units would serve the checkout, and its `/health` names no release, so verification
would fail after the checkout had served. So no rollback reaches past the
cutover: for older code, revert it on `main` and deploy that.

**So is a commit whose units name a `User=` or `Group=` this host lacks** (#339), read from
the commit itself, also before CI is asked or anything is built, a reused release too. The
refusal prints the `useradd` it needs. **So is one whose units load a credential with no
`SetCredential=` fallback that is missing or empty here** (#368), checked by size, no `sudo`:
otherwise the start fails after the switch, and the switch back costs a second restart.

In order, each step refusing before anything switches:

1. **CI gate** (D6): the newest `push` run of `ci.yml` on `main` for exactly that commit,
   every job `success`, `lint test` among them; jobs `merge-check` skipped pass only by
   origin/main's `scripts/ci_tested.sh` (#460). Pending waits up to 10 min; a commit with
   no run (not the tip of its push) is refused. **Authenticated when the deploy has a token**
   (#672): `DEPLOY_GITHUB_TOKEN`, else `GH_TOKEN` (an agent shell has it from `gh-env.sh`),
   else anonymous. The token goes in a header curl reads from a `0600` file, never on a
   command line (#620), and the `ci_tested.sh` evidence call gets it as `CI_TESTED_TOKEN`;
   nothing else the deploy runs inherits it. Anonymous still works, but its 60 requests an
   hour are not this host's: GitHub counts them against exe.dev's outbound address, which
   other VMs share, and on 2026-12-16 #671's deploy found them spent after 2 polls of its
   own. The journal's `CI passed` line ends `GitHub: authenticated (<variable>)` or
   `GitHub: anonymous`, so a rate-limit refusal can be traced to its budget.
2. **Build** `releases/<build>`, or reuse a finished one whose venv imports: `git archive`;
   `uv sync --locked --no-dev` through the release's `scripts/co-pypi.sh`, its key named by
   `/etc/archiver/deploy.env` (§ The co-pypi index); one Alembic head; **every unit's
   `ExecStart` module imports** (D11, the 2026-10-08 failure); read-only; root's; `REVISION`.
   The release `live` runs is never rebuilt in place.
3. **Rehearse** (D2): `python -m src.core.schema_state`, then `alembic upgrade head`, against
   `ARCHIVER_DEV_DATABASE_URL` from `/etc/archiver/dev.env`. `ahead` there is expected in a
   rollback (the newer build's rehearsal migrated it). Otherwise it is a branch migration from
   a worktree's `dev_server.sh` that never merged: downgrade it, or the rehearsal rehearses
   nothing. **A rehearsal that cannot read `archiver_dev` at all (unreachable,
   refused by `db_safety`, crashed) refuses the production deploy**, exit 1, nothing switched:
   bring `archiver_dev` back or fix `dev.env`. No flag skips it: the rehearsal proves the
   migration first.
4. **Migrate** `archiver` the same way, with `ARCHIVER_ALLOW_PRODUCTION_DB=1`; skipped when
   the schema is `ahead` (a rollback). Migrations are **expand-only** (D3): the old release
   runs on the new schema between this step and the switch, and after any rollback. A
   migration waits at most 5 s for any lock (`lock_timeout`, #348), then fails and nothing
   switches, so an open reader stalls the API's queries (queued behind it) 5 s at most,
   not until it finishes. After each database's
   migration, rehearsal and live, `python -m src.core.reader_grants` re-applies the read
   role's grants ([§ Reading production](#reading-production-archiver348)); a failure
   there switches nothing either. A rollback leaves the newer build's grants in place: the
   older set would reopen anything a later build withheld.
5. **Switch** `live` (rename(2)), then **install the units that differ** from the release,
   one `daemon-reload`, `try-restart` for a changed timer. A new unit is installed, never
   enabled: the deploy prints `enable --now` for a unit with `[Install]`; a timer's
   service is named with its timer instead (#345).
6. **Restart** `archiver`, wait out a running `archiver-bus-health` pass, force one, and
   **verify**: `/health` `build_id` is `<build>` and `schema_state` can serve, within
   `ARCHIVER_DEPLOY_VERIFY_SECONDS` (120). `archiver-pm-org-refresh` is never forced (D4).
7. **On failure**, switch back - link and units - `reset-failed`, restart, prove the old
   build. Exit 1 when it answers, 4 when it does not. The migration stays.

Then host configs under `deploy/` are compared with their installed copies (a difference is a
note, never an install), and releases beyond the 5 newest are pruned, never the linked one.

**A merge that bumps the SDK version is also tagged** (#409), deploy or not:
`python3 scripts/sdk_tag.py tag --push` from the main checkout, on the operator's yes. CI
fails every later PR until it is ([clients/python/README.md](../clients/python/README.md)
§ Releases and tags).

| Variable | Default | What |
|---|---|---|
| `ARCHIVER_DEPLOY_ROOT` | `/srv/archiver` | releases and the `live` link |
| `ARCHIVER_DEPLOY_ENV_DIR` | `/etc/archiver` | `.env` (units), `dev.env` (rehearsal), `deploy.env` (wheel fetch) |
| `ARCHIVER_DEPLOY_ETC` | `/etc` | units in `systemd/system/`; host configs compared there |
| `ARCHIVER_DEPLOY_KEEP` | `5` | the newest releases kept (by last deploy); the linked one is never pruned |
| `ARCHIVER_DEPLOY_VERIFY_SECONDS` | `120` | `/health` and the schema must answer within it |
| `ARCHIVER_DEPLOY_PROBE_WAIT_SECONDS` | `90` | how long to wait out a running bus-health pass |
| `ARCHIVER_DEPLOY_CI_WAIT_SECONDS` / `_POLL_SECONDS` | `600` / `30` | the CI gate's wait |
| `ARCHIVER_DEPLOY_PYTHON` | `/usr/bin/python3.12` | the interpreter each venv is built on |
| `DEPLOY_GITHUB_TOKEN`, else `GH_TOKEN` | unset: anonymous | the CI gate's GitHub token (#672); needs only Actions: read on this repo. A fine-grained read-only token is narrower than `GH_TOKEN`, which can write here; the operator mints one. Never in `/etc/archiver/` or a unit |

**Hand-run alembic against production is refused** unless `ARCHIVER_ALLOW_PRODUCTION_DB=1`
(D9); against dev, unset `ARCHIVER_DATABASE_URL` and set `DATABASE_URL` to the dev URL.
**A hand edit of an installed unit lasts until the next deploy**, which replaces it and says
so; put the fix in `deploy/`. `tests/deploy/` compares installed units with the live release.

### First deploy (the cutover, once per VM)

Operator-present. The first deploy has no release to switch back to: on a failed verify it
puts back the checkout-backed units it replaced, removes `live` and restarts on them (exit 1
when archiver answers, 4 when not).

```bash
sudo install -d -m 755 -o root -g root /srv/archiver
# 0640 before anything is written: tee keeps an existing file's mode, and a file
# it creates would hold the dev password world-readable until a later chmod (CR 3).
for f in dev.env deploy.env; do sudo install -m 640 -o root -g exedev /dev/null "/etc/archiver/$f"; done
# The rehearsal URL, copied from the repo .env: never typed, so never in history.
grep '^ARCHIVER_DEV_DATABASE_URL=' /home/exedev/archiver/.env | sudo tee /etc/archiver/dev.env >/dev/null
printf 'GOOGLE_APPLICATION_CREDENTIALS=/etc/archiver/co-pypi-reader.json\n' \
    | sudo tee /etc/archiver/deploy.env >/dev/null
cd /home/exedev/archiver && git switch main && git pull --ff-only
scripts/deploy.sh
curl -s http://127.0.0.1:8000/health; readlink /srv/archiver/live
```

Then prove the point: `git switch` the checkout to any branch, `sudo systemctl restart
archiver` and start both timers' services; `build_id` is unchanged. Done on this VM
2026-10-09 (`e68f1389771b`). `.skills/worktree_venv` stays `none`: the checkout's `.venv` is
no longer production's, but it holds editable installs bound to the checkout's path, which a
linked worktree would re-point ([SKILLS.md](SKILLS.md) § Worktrees).

**`GOOGLE_APPLICATION_CREDENTIALS` belongs in `/etc/archiver/deploy.env` alone** (#341). No
unit needs it: `deploy.sh` reads it there and hands it to the release's co-pypi wrapper
(#498). Until #341 it was in
`/etc/archiver/.env` too, which put it in every unit's environment. On a VM that still has it
there, delete the line, then restart: `sudo sed -i '/^GOOGLE_APPLICATION_CREDENTIALS=/d'
/etc/archiver/.env`, then `scripts/deploy.sh` or `sudo systemctl restart archiver`.

## Monitoring

The drift check (#338) and liveness (#297): [MONITORING.md](MONITORING.md).

## The nightly backup (archiver#233)

`archiver-backup.timer` dumps `archiver` at 03:17 UTC to `gs://co-gcs-archiver-backup`,
create-only, as its own `pg_read_all_data` user `archiver_backup`, and checks in to
co-status's `co-archiver-backup`. Provisioning, first run, the create-only probe, the
restore runbook and the alert remedies: [BACKUP.md](BACKUP.md).

## The service user (archiver#339)

**The units run as `archiver`**, a system user with no login, no home and no `sudo`, not
as `exedev`, the account agents and humans use. Processor's shape (processor#2). Nothing in
a release is `archiver`'s: `deploy.sh` still builds as `exedev` and hands each release to
root. What `exedev` can no longer do without `sudo`:

| What | How it is closed |
|---|---|
| Read the production secrets | `/etc/archiver/.env` is `root:root 0600`, managed by hand on the VM. systemd reads an `EnvironmentFile=` before it drops to `User=`, so not even `archiver` can read the file; `deploy.sh` reads it through `sudo` |
| Reach the production database | role `archiver` connects only to `archiver`, with a password only that file holds. Agents get `archiver_agent`, which owns `archiver_dev` and `archiver_test` and has no `CONNECT` on `archiver`; they read production as role `exedev` ([§ Reading production](#reading-production-archiver348)) |
| Signal or trace the service | another uid |

The units can't read `~exedev` either (`ProtectHome=yes`; the repo `.env` holds the PATs).
`exedev` keeps `dev.env`, `deploy.env` and `co-pypi-reader.json` (`root:exedev 0640`): the
deploy's rehearsal and index token run as `exedev`. `status-checkin.key` was already
`root:root 0600`, and so is `notifier.key` (archiver#368), loaded by `archiver.service` alone
and with no fallback: install it before the deploy that adds it
([NOTIFICATIONS.md](NOTIFICATIONS.md) § The credential). `exedev` still has passwordless `sudo`, so this is a boundary that
journals, not one that cannot be crossed.

**The guards stop depending on the production URL.** An agent shell no longer holds
`ARCHIVER_DATABASE_URL` or `ARCHIVER_REDIS_URL`, so comparing against them would always
pass. The rules that still hold are positive, as `src/core/db_safety.py`'s always was:
`tests/conftest.py` refuses a `TEST_DATABASE_URL` whose name doesn't end in `_test`, and
`scripts/dev_server.sh` refuses an `ARCHIVER_DEV_REDIS_URL` that isn't loopback or a socket.
No recipe or script an agent runs reads `/etc/archiver/.env` (§ Parse env files, never
source them).

**No `uv` at run time.** `uv run`, even `--no-sync`, wants a writable cache under `$HOME`,
and `archiver` has none, so every unit runs the release venv's own `uvicorn` or `python`.
Checked 2026-10-10 as a transient `DynamicUser=` with the units' sandbox: every entry
module imports, and `/home/exedev` is out of sight.

### Cutover (once per VM)

Seven operator-present steps after the PR merges, each one undone before the next:
[plans/2026-10-10-339-service-user-cutover.md](plans/2026-10-10-339-service-user-cutover.md).

## Reading production (archiver#348)

Agents read production with `psql -d archiver`: role `exedev`, peer-authenticated over the
Unix socket, no password anywhere. #339 closed write access and took read access with it;
this restores the reads only. Decision record and the once-per-VM runbook:
[plans/2026-10-11-348-prod-read-access.md](plans/2026-10-11-348-prod-read-access.md).

| Property | How it holds |
|---|---|
| Read-only | privileges: `SELECT` on `information` and nothing else. `default_transaction_read_only` is only a default |
| No secret | no password, so TCP (`scram-sha-256`) is closed; the socket's `peer` line admits OS user `exedev` |
| Personal data out | `app_users` and `api_keys` read by column allowlist: no `email`, `external_id` or `key_hash` (`src/core/reader_grants.py`). A column added there starts withheld |
| New tables readable | default privileges, plus `deploy.sh` re-applying the grants after every migration |
| Every query on record | `log_statement = 'all'` for the role, in `/var/log/postgresql/postgresql-16-main.log` (readable by `adm`), not journald |
| Bounded | `CONNECTION LIMIT 3`; `statement_timeout` 30 s and `idle_in_transaction_session_timeout` 60 s, which a session *can* override, so don't |
| Revocable | `ALTER ROLE exedev NOLOGIN` |

**Don't hold a transaction open.** A `SELECT` holds `AccessShareLock` until its transaction
ends. A deploy's migration waits at most 5 s for it, then fails (§ `scripts/deploy.sh` step
4), so a forgotten `BEGIN` in a `psql` session blocks deploys. Use autocommit, the default.

**Python never gets a production URL.** `db_safety` refuses `archiver` without
`ARCHIVER_ALLOW_PRODUCTION_DB`, and that flag is never set in a shell. To run code over
production rows, export them with `psql -At` and process the file. The plan has a worked
example.

`tests/deploy/test_prod_reader.py` checks all of this over the socket and skips on a host
without the role.

## The co-pypi index (archiver#498)

`co-core[extract]` + `co-core-aio` (pure models and utils; async drivers) resolve from
cannobserv's Artifact Registry index `co-pypi` alone: an `explicit` `[[tool.uv.index]]`,
a `[tool.uv.sources]` entry each, both declared directly. `uv.lock` holds each file's
sha256; `--locked` refuses a mismatch. Guard: `tests/test_dependency_index.py`. No
`cannobserv`/`co-core-sync` (heavy deps).

**A per-command token.** `bash scripts/co-pypi.sh uv <command>` mints an hour's token from
the `co-pypi-reader` key (`/etc/archiver/co-pypi-reader.json`, or `ARCHIVER_CO_PYPI_KEY`)
and execs that `uv` with `UV_INDEX_CO_PYPI_USERNAME`/`_PASSWORD`, from an allowlisted
environment; never in argv, a file or output (`scripts/co_pypi_token.py`). A checkout or
new worktree syncs that way. CI's syncing jobs get the token by WIF, on the `uv sync
--locked` step alone; `deploy.sh` runs the release's own wrapper (§ Releases). Only a
download needs one: `uv run` on a synced venv, `uv lock --check` and `uv audit --frozen`
don't, so `pre-ship.sh` and `dev_server.sh` mint nothing. After a pull that moves co-core,
re-sync through the wrapper, or the next `uv run` gets a 401.

**Upgrade (#454):** `bash scripts/co-pypi.sh uv lock --upgrade-package co-core
--upgrade-package co-core-aio`, together: co-core-aio pins co-core to its own minor (#397).

## TLS trust (archiver#418)

httpx and requests verify against **certifi in the release's venv**, so an OS CA fix
reaches them only by a deploy. **httpx2** (the Power Map SDK, #519) reads `/etc/ssl`, which apt
patches. certifi is transitive: a `[tool.uv]
constraint-dependencies` floor holds it, the co-pypi mint's locked env included.
`tests/test_certifi_floor.py` checks the constraint, any `--no-project --with` env, every tracked `uv.lock` (the SDK's too, #420) and the installed version. For the
next distrust: raise the floor in each place and `FLOOR`, `uv lock --upgrade-package certifi`
at the root and in `clients/python/`, deploy, then the advisory's test host must
fail verification from `/srv/archiver/live/.venv/bin/python -I` with httpx and requests.
A rollback to a pre-floor release trusts the root again.

## Dependabot (archiver#192)

`.github/dependabot.yml` bumps the workflows' SHA-pinned actions weekly; `uv` version updates are
out (co-core moves by hand; § Lock audit covers the locks), security updates need the org
registry to admit this repo (#437). The generated
`context-cadence.yml` excluded. A bot PR lands
like any other, merge commit on green CI, with **no CHANGELOG entry and no deploy**: it
touches only `.github/`. Red at WIF auth: suspect the bot run's credentials, not the bump.
Read release notes for silent default flips (setup-uv v9 `prune-cache`,
`tests/ci/test_workflow_pins.py`).

## Lock audit (archiver#420)

`.github/workflows/audit.yml` runs `scripts/audit_lock.sh` (push, PR, Mondays): `uv audit
--frozen` on `uv.lock` and `clients/python/uv.lock`, runtime and dev under separate warning
titles. **Report-only** and outside `deploy.sh`'s gate: read the annotations. `<lock> runtime
advisories` → `uv lock --upgrade-package <name>` in that lock's directory (root: through
`scripts/co-pypi.sh`; deploy after). `audit did not run` is never clean. Dev titles stand until a dev
re-lock. By hand: any checkout, no token.

## Power Map SDK (git tag)

`power-map-client` (archiver#304) is **not** a co-pypi package: a uv git source on the public
`CannObserv/power-map` repo, `clients/python`, pinned to a release tag (`[tool.uv.sources]`);
`uv.lock` pins its commit. **CI and the deploy host need outbound github.com.** Client and server
share one version; live Power Map reports it as `build` on `/health`. Only
`src/core/power_map/client.py` imports it, guarded.

Upgrade: bump `tag`, read the `clients/python/openapi.json` diff for statuses or fields the
adapter maps, `uv lock --upgrade-package power-map-client`, run `tests/core/power_map/`. **Never
lead `build`:** a newly required field (v0.81, v0.84) makes an older server's every org unreadable.

`notifier-client` (archiver#368): the same, from `CannObserv/notifier`, tag `v0.5.0`. Only
`src/core/notifier/client.py` imports it; tests: `tests/core/notifier/`. Both SDKs run on
**httpx2** (#519, #520): [CONVENTIONS.md](CONVENTIONS.md) § httpx2.

## Environment variables

The env-var reference, adding an outbound env var, the dev-server knobs and why
`scripts/dev_server.sh` exists: [ENVIRONMENT.md](ENVIRONMENT.md).

## Timers

Periodic oneshots under `deploy/`. Those touching the database hold their own
`ARCHIVER_ALLOW_PRODUCTION_DB=1`; the drift check touches none. Install, behaviour and
logs: [deploy/README.md](../deploy/README.md).

| Timer | Cadence | Runs | Writes | Dormant when |
|---|---|---|---|---|
| `archiver-bus-health` | 10 min | `python -m src.core.bus_health` | nothing (WARN-only outbox and schema probe, #130, #330) | never |
| `archiver-pm-org-refresh` | 1 h | `python -m src.core.tools.refresh_orgs` | `pm_organizations`; `info_items.pm_org_id` on a merge (#305); co-status check-in (#476) | `ARCHIVER_POWER_MAP_API_KEY` unset: exits 0, no database |
| `archiver-temporal-boundary` | 00:05 UTC, `Persistent=true` | `python -m src.core.tools.temporal_boundary` | `temporal_profiles`; an item's `watch_active`/`archived_at`/`watch_spec` on a post-action; `changes_outbox` (#365) | never; 0 profiles: logs the counts, emits nothing |
| `archiver-drift` | 1 h | `python -m src.core.drift` | nothing local; one check-in to co-status (#338) | never; no key or monitor id: logs it, exits 1 |
| `archiver-backup` | 03:17 UTC | `python -m src.core.backup` as `archiver_backup` | one object in `gs://co-gcs-archiver-backup`; one check-in to co-status (#233) | never; no monitor id: logs it, exits on the backup's own result |

## Parse env files, never source them

Sourcing a file runs it as shell code: a value that isn't a plain `KEY=value` executes or
expands, and with every name exported the repo `.env`'s PATs, `ANTHROPIC_API_KEY` and
`EXE_API_TOKEN` reach every child process (#452). So nothing here sources one. Each reader
parses it with `load_env`, the recipe in `skills/shipping-work/scripts/pre-ship.sh`'s
header, the only parser (gregoryfoster/skills#517). It takes plain `KEY=value`
lines, an optional `export ` prefix and matched quotes; nothing expands or spans lines.

| Reader | Loads | Exports |
|---|---|---|
| `gh-env.sh` hook; refresh-hook registration (#466) | the repo `.env`, via `scripts/env-value.sh` | `GH_TOKEN`: to each agent Bash call (#620), to that hook, and so to `deploy.sh`'s CI gate (#672) |
| An agent shell (AGENTS.md § Environment Files) | the repo `.env` | what the command needs |
| `scripts/pre-ship.sh` | the repo `.env` | `TEST_DATABASE_URL` |
| `scripts/dev_server.sh` | the repo `.env` | `ARCHIVER_DEV_*`, `TEST_DATABASE_URL` |
| `scripts/deploy.sh` (§ Releases) | `/etc/archiver/deploy.env` | the key's path, to the co-pypi wrapper alone |

The two scripts share `scripts/lib/env.sh`, which lifts `load_env` and adds
`load_env_only`: `load_env` runs in a subshell, and only the names matching the allowlist
come back. Both find a linked worktree's `.env` in the primary checkout. Neither reads
`/etc/archiver/.env`: it is root's (§ The service user), and under `sudo` it would hand a
dev process production's secrets. `tests/scripts/test_no_env_sourcing.py` fails on any
tracked sourcing recipe outside `docs/plans/`, `CHANGELOG.md` and `skills-vendor/`.

**The one exception is `scripts/deploy.sh`'s `env_value`.** It sources `/etc/archiver/.env`,
read through `sudo -n cat`, in a subshell that exports nothing outward and prints one
name's value. The file is root's, so nobody here can check that parsing it reads the same
values as sourcing, and `deploy.sh` is the production path, driven by `tests/deploy/`. It
stays, and the guard allows exactly that one.

**Never `export $(cat <file> | xargs)` either.** It word-splits `PW=two words` into a wrong
value with exit 0, mangles quotes, newlines and embedded `=`, and with no file at all
degenerates to a bare `export` that prints every exported variable, secrets included.
