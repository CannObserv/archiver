# archiver - Conventions Reference

The reasoning and worked examples behind the rules stated in `AGENTS.md`.

## Changelog trigger - what the path regex means

That is: deployed migrations, the HTTP API surface, the Pydantic
request/response models, and the SDK. Everything else - **dashboard UX
included** - needs no entry, along with internal refactors, test-only,
lint/tooling, and docs-only changes. A dashboard-only behaviour fix does
not get a changelog entry even though it is user-visible; the surface
that matters here is the contract, not the UI.

Tag each entry `[service]`, `[sdk]`, or `[both]` per the format header in
`CHANGELOG.md`. The SDK README links here; do not maintain a second
changelog there. On a PR, the `no-changelog` label opts out.

**A PR that bumps `clients/python/pyproject.toml`'s version names the tag in its
post-merge host steps:** `python3 scripts/sdk_tag.py tag --push` from the main
checkout, once the operator approves the push (archiver#409). Its merge commit gets
`sdk-v<version>`. Until that tag is on `origin`, the `changelog` job fails every later
PR. `clients/python/README.md` § Releases and tags.

## Logging - plain-text `ExecStartPre` lines in journald

Entry points only: call `configure_logging()` once. `ExecStartPre` steps in
`deploy/archiver.service` write **plain text**, not JSON - a journald consumer
must tolerate that.

The app's own records - including uvicorn's access/error lines via `--log-config`
- are JSON. The `ExecStartPre` step in `deploy/archiver.service` (the redis floor
check; co-core's fetch moved to deploy time, #330) and `scripts/deploy.sh`'s
`archiver-deploy` journal lines write **plain text** to journald by design: they run
outside the app process, or before the Python logging config exists, so they
cannot use `build_json_formatter()`. A journald consumer that blindly `json.loads` every
`MESSAGE` must tolerate these lines (`check_redis_floor: …` and `live -> <build> (was …)`
in particular); native field-based readers are unaffected. See archiver#124,
gregoryfoster/skills#83.

## Logging - no credential reaches journald

`ARCHIVER_REDIS_URL` and `ARCHIVER_DATABASE_URL` carry passwords, and journald
keeps whatever is written to it for the whole retention window, readable by
anyone who can run `journalctl` on the host. Two layers, in this order:

1. **Redact at the call site.** A site that knows its field is a URL calls
   `bus_client.redact_url(...)` (a broker) or `database.loggable_url(...)` (the
   engine's `host:port/database`) and logs the result. This is the fix; it keeps
   the line honest about *which* broker or database it names. Both show any
   query as `?***`: libpq, asyncpg and redis-py all take `?password=` (#448).
2. **`CredentialRedactingFilter` is the net**, wired on the JSON handler in
   both `configure_logging()` and `src/core/log_config.json` - on the handler,
   not on named loggers, because the site that leaks next is by definition not
   one we listed. It scrubs `scheme://user:password@` and a `password=` query
   parameter out of a record's message, args and extras, and never drops a
   record.

The filter is not permission to skip step 1: it runs per record on every line,
and a call site that hands it a secret in a shape it does not recognise (a JSON
blob, a shell command string) leaks anyway. See archiver#251, where the
lifespan's publisher-start line logged the broker credential in cleartext at
every service start, two lines away from a helper that redacts.

**Rotate, do not only patch.** A credential that reached journald is disclosed;
fixing the line stops the next write and clears nothing already there.

**Nor a command line.** `/proc/<pid>/cmdline` is mode 444 - any local user reads
every argument of every process, `timeout` and `sudo` wrappers included - while
`/proc/<pid>/environ` is 400. A script that shells out with a credentialed URL
splits it and hands the secret over by environment, as a prefix assignment (never
`env VAR=…`, which is itself an argument). `scripts/check_redis_floor.sh` does
this with `REDISCLI_AUTH`, and its test asserts no probe argument contains the
password (archiver#253).

## Logging - a log call must not crash its caller

**No `extra` key may name a `LogRecord` attribute** (`name`, `msg`, `module`,
`message`, ...): `makeRecord` raises `KeyError` and the exception surfaces at
the call site. Prefix the domain instead (`org_name`, not `name`).
`tests/core/test_logging_extra_keys.py` scans every literal `extra=` in `src/`.
archiver#327: the Power Map follower's `pm_org_missing` carried `name` and would
have failed every hourly sweep from the first missing org on.

**Tests run with module loggers enabled.** `alembic/env.py` calls `fileConfig`
with `disable_existing_loggers=False`; the default `True` silenced every `src`
logger after the session's start-of-run migration, so no record was built and
the crash above passed. `tests/alembic/test_env_logging.py` pins it.

## Error envelope

**Error envelope:** Every non-2xx response uses one shape, defined by
`ErrorEnvelope` in `src/api/errors.py`:

```json
{"detail": {"kind": "lookup", "message": "...", "errors": [...], "data": {...}}}
```

Routes raise via `raise_envelope(status, kind, message, ...)` or `raise_422(...)`
(in `src/api/errors.py`), never via `HTTPException` directly. The global
exception handlers in `register_error_handlers(app)` wrap any FastAPI-raised
HTTPException (unmatched route 404, 405) or uncaught Exception (500) into the
envelope. See archiver#15.

**A NUL byte is a 422, caught once** (archiver#650): `database_error_handler`
answers Postgres' refusal (SQLSTATE `22021` in `text`, `22P05` in `jsonb`) with
`kind="body"` and one error, path `""` (the driver names no column), code
`nul_character`, logged at WARNING without a traceback; any
other `DBAPIError` is re-raised to the 500. No route guards NUL field by field.

**Except on `/dashboard`.** Those paths answer a browser, and JSON is unreadable
to one - htmx will not even swap it. `register_dashboard(app)` therefore
installs wrappers (`src/dashboard/errors.py`) that render HTML for a dashboard
path and delegate every other path back to the handlers above; the envelope is
unchanged for `/api/v1` and the SDK. Registration order is load-bearing, and the
whole mechanism is described in [HTMX.md](HTMX.md) § Failures are surfaced, not
swallowed (archiver#178).

Examples:

```python
from src.api.errors import FieldError, raise_422, raise_envelope

# Plain lookup
raise_envelope(404, "lookup", "InfoItem not found")

# Schema-validator translation (preserve cause for ruff B904)
try:
    spec = await create_rep_spec(session, ...)
except InvalidRepSpecError as e:
    raise_422("invalid rep_spec", errors=e.errors, source_exc=e)

# Conflict with structured payload
raise_envelope(
    409,
    "conflict",
    "duplicate URL",
    data={"existing_info_source_id": str(existing.id)},
    source_exc=e,
)

# Domain error with field-level code
raise_envelope(
    422,
    "domain",
    "info_item_id is not a valid ULID",
    errors=[FieldError(path="/info_item_id", message="not a valid ULID", code="invalid_ulid")],
    source_exc=e,
)
```

`kind` is one of: `body` (Pydantic body validation), `schema` (envelope/JSON-schema
validators), `domain` (typed core-tool errors, malformed ULIDs, target unreachable),
`lookup` (404), `conflict` (409), `auth` (401/403), `unimplemented` (501/405),
`server` (5xx).  Always pass `source_exc=e` from inside `except X as e:` blocks.

## Schema tightenings ship with their data

**Stored documents must satisfy the current schema.** Each authored JSONB
document - `info_sources.source_specs`, `info_items.watch_spec`,
`info_items.rep_fields`, `rep_specs.document` - is validated on write and on
no read path. A tightening that skips the stored rows leaves documents that
publish cleanly and cannot be re-saved: every edit path re-validates the whole
document, so the operator has to find and delete a key they never added. The
WSLCB source carrying #48's dropped `target` key sat that way for months.

So a PR that **tightens** anything under `src/core/*_schema/` - removes a key,
narrows a type or enum, adds a required key or a rule - carries one of:

- **a data migration** that rewrites the affected rows to the new shape, or
- **the sweep's "0 affected"**, recorded in the PR. Run from the PR's checkout, so
  production's documents meet the *new* schema; production data never reaches
  Python, so `psql` exports it and the module judges the export:

  ```bash
  set -o pipefail
  psql -d archiver -At -c "$(uv run python -m src.core.tools.audit_stored_documents --sql)" \
    | uv run python -m src.core.tools.audit_stored_documents
  ```

  It prints each failing document and ends `N documents checked, M invalid`; exit 0
  is "0 affected". An empty export is exit 2, never "0 affected": a failed `psql`
  prints nothing to stdout, and `pipefail` makes its own failure the pipeline's too. The statement is compiled from the sweep's own queries, so the
  export cannot read less than the badge does. One autocommit statement, so it
  holds no transaction open (CLAUDE.md § Reading production).

**RepSpecs differ: an assigned document is frozen (#83).** A migration may rewrite
drafts. If an *assigned* RepSpec is affected, either the migration is a recorded
#83 exception that moves no destination (the precedents are `70f32f641751`'s alias
rename and `e4897ee850d9`'s occasion-key rename, #523), or the tightening waits for #95's clone-and-migrate. Until then an
affected frozen spec stops gaining assignments (#334) and shows as "clone it" on
the Registry badge's list.

**Loosening needs neither.** An additive key or a wider type strands nothing.

**The guard keeps the sweep complete.**
`tests/core/tools/test_audit_stored_documents.py` fails when a public function
in a `src/core/*_schema/` package, or a JSON column on any model, is neither
swept by a kind in `audit_stored_documents.KINDS` nor exempted there with a
reason. A new schema or document column cannot slip past the sweep silently. The
same module checks that every `*_schema/validator.py` docstring points here, so
the rule sits in the file a tightening edits rather than in AGENTS.md.
What the guard cannot see is a tightening of an *existing* validator; that is
this rule's job, and the Registry badge's after deploy
([HEALTH_ROW.md](HEALTH_ROW.md)).

## Query ordering - every `order_by` is a total order

**End every `order_by` in a primary or unique key.** Rows tied on every sort key
come back in plan order, which changes with heap layout: a list ordered by
`created_at` alone reshuffles between identical requests, and an offset-paginated
one skips or repeats rows across pages. The tiebreak is the model's primary key
(`created_at.desc(), info_item_id.desc()`); a grouped query may end in its full
`group_by` key instead. A ULID tiebreak makes the order stable, not causal: python-ulid
is not monotonic within a millisecond. `tests/core/test_order_by_guard.py` scans every
`.order_by(...)` and `order_by=` keyword in `src/` against the models' own key metadata; a site that is total for
another reason goes in its `ALLOWED` map with that reason. archiver#149: the
`find_info_item` test flaked about one run in twelve on a `created_at` tie.

## Dashboard living docs - which doc a change requires

**Dashboard living docs:** each doc is scoped to what it actually documents -
update the one(s) the change touches, in the same commit. Failure to update an
applicable doc is a CR blocker.

- `docs/PAGES.md` - required for any change to a Jinja2 template in
  `src/dashboard/templates/`, or a new/changed dashboard route. It is the
  per-page inventory: what the screen renders, what the route returns. The
  RepSpec screens (`rep_specs/` templates, `/dashboard/rep-specs/` routes) live in
  `docs/REP_SPEC_PAGES.md` instead, the source screens (`info_sources/` and
  `source_revisions/`) in `docs/SOURCE_PAGES.md`, and the Domain screens
  (`domains/`) in `docs/DOMAIN_PAGES.md`.
- `docs/COMPONENTS.md` - required for any change to a JS module under
  `src/dashboard/static/`. Alpine components are catalogued there; a module
  that is not an Alpine component (catalogued in `docs/UI.md` § Document-level
  scripts) is documented where its behaviour lives
  instead, and a change to it updates that doc - `flash.js` in `docs/HTMX.md`
  ("Flash messages") and `docs/STYLE.md`, `dark-mode.js` in `docs/STYLE.md`.
- `docs/INFO_ITEM_DETAIL.md` - required when the change alters the InfoItem hub
  screen itself: its six sections, a partial's swap target, or one of the
  action-route contracts that moved there in archiver#176 (now
  `docs/INFO_ITEM_ACTIONS.md`). PAGES.md keeps the
  inventory line for those routes, so a behaviour change updates both.
- `docs/ORG_ROW.md` - required when the change alters the InfoItem
  Organization row: its notices, the `orgCombobox` keyboard model, or the link
  flow's refusals. `docs/TAGS_ROW.md` likewise for the Tags row, and
  `docs/IDENTIFIERS_ROW.md` for the Identifiers row and the list search's identifier match.
- `docs/MEDIA_PAGES.md` - required when the change alters how a media assignment
  renders (either screen, the picker) or the InfoItem hub's Media section (archiver#687).
- `docs/HEALTH_ROW.md` and `docs/REGISTER.md` - required when the change alters
  the health row (a badge added or removed, its states, or the lag-probe bound),
  or the register wizard's summary bar, Step 1 Case B choice or Step 3 controls. PAGES.md keeps only
  the inventory line for those routes: update it too when a route, or a form
  field it lists, is added, removed or renamed.
- `docs/API_KEYS.md` - required when the change alters the API Keys settings
  page, or a route's scope (its table is `tests/api/test_key_scopes.py`'s).
  PAGES.md keeps its inventory line, on the same terms as above.
- `docs/BUS_TRIAGE.md` - required when the change alters the Bus triage screen: a
  section, its states, a row action, its flash or the audit line. PAGES.md keeps
  its inventory line, on the same terms as above.
- `docs/UI.md` - required when the change alters a *shared* mechanic rather
  than one screen: the URL map or the auth gate; `docs/HTMX.md` for an HTMX
  swap pattern.
  `docs/SCREENS.md` for a detail-screen convention. A change that merely follows an existing
  convention updates PAGES.md alone.
- `docs/STYLE.md` - required when the change introduces or alters *styling*:
  `src/dashboard/static/dashboard.css`, or a template that adds a new visual
  pattern rather than reusing existing classes.

A template change that composes only existing CSS classes needs PAGES.md alone.

## Re-syncing a `skills/` override

An override is *supposed* to differ from its vendor, so nothing is auto-merged
and no diff can police it. `.skills/doctor.sh` prints the procedure on every
run; the half it cannot enforce is the last step. Reapply the local deltas the
`override-reason:` names onto the **newer upstream text**, never the reverse,
then bump `version:` **and** `synced-from:` together - a `synced-from:` left
behind re-reports the drift just paid down. Diff the pre-merge copy afterwards
and account for every removed line: a presence check cannot see a local delta
the merge dropped.

All three overrides were re-synced in archiver#243 - `brainstorming` to
obra-superpowers v6.4.1, `shipping-work-python-fastapi` to 1.5,
`using-git-worktrees` to 1.1. The required-fragment half is gated by
`tests/scripts/test_skill_required_fragments.py`
([docs/SKILLS.md](SKILLS.md)); the rest is advisory and stays a hand merge.

## The cadence workflow - script resolution and the telemetry variables

`.github/workflows/context-cadence.yml` is curating-context's installed cadence
job and runs five of that skill's scripts. It used to resolve one anchor -
`measure-context.sh` - and export the *directory* it was found in, which every
later step then joined a script name onto: a project `scripts/` holding that one
file sent the rest somewhere that lacked them (gregoryfoster/skills#301, carried
here by archiver#243). It now exports one path per script, under a name derived
from the script, so the list is the only thing to edit.

Its other failure is quieter, and was live: a telemetry field the job records as
`null` every week. `counts` and `counts_acked` were null in every
scheduled row until archiver#249 - 37 of the 42 recorded by then - because the
sweep step ran `check-seams.sh` alone; the populated rows were all hand-run
curations (upstream #258). A sweep that never
runs and a number the record step never forwards produce the same null, so both
directions are pinned: every variable the sweep exports is paired with the
`--flag` that carries it into `record-telemetry.sh`. A check that printed no
number never exports `0`: since gregoryfoster/skills#526 it **fails the step**
by name before `GITHUB_ENV`, so no row goes out with the field missing.

`tests/scripts/test_context_cadence.py` **extracts the steps and runs them**
under `bash -e` - the resolve step against fixture projects (the ordinary case,
the lone-project-copy case, a script found nowhere), the sweep step against stub
checks that print known numbers. Not an assertion over the YAML: a step can
export exactly the right variable names and resolve them wrongly, and only
running it tells the two apart.

Archiver holds no delta over the installer's render (archiver#525): `bash
.claude/skills/curating-context/scripts/install-cadence.sh --check` reads
`re-render: none` and `merge mode: pr`. Under `pr` the row goes to one standing
PR from `context/weekly-measurement`, pushed with `GITHUB_TOKEN`, so GitHub holds
its `pull_request` runs for approval (`action_required`). The `start-checks` job
approves the runs held on the commit just pushed (#720). It alone holds
`actions: write`, with no checkout and no secret.

## httpx2 - Power Map's and Notifier's transport

Both SDKs send through **httpx2** (power-map v0.73.0, notifier v0.4.0; #519, #520), Pydantic's
fork of httpx 0.28.1. It shares no class with httpx: an `except httpx.HTTPError` around an SDK
call **stops matching, and nothing says so**, so an outage that should be a 503 or a
`NotifierUnavailable` escapes as a 500. A test that fakes the outage with an httpx exception
keeps passing.

- **Only the two adapters import httpx2, and neither imports httpx**
  (`tests/core/test_httpx2_boundary.py`). Everything else, co-core-aio and `archiver-client`
  included, stays on httpx.
- **Outage tests raise httpx2's exceptions**, which is what the real transport raises.
- **respx can't see httpx2.** The autouse `httpx2_wire` fixture (`tests/conftest.py`,
  `tests/httpx2_wire.py`) patches httpx2's two socket-opening transports, async and sync, for each test. A request
  reaches only the routes the test planted, and any other fails the test. Plant routes on it for
  Notifier, whose client takes no transport. Power Map's tests inject an `httpx2.MockTransport`.
  An assert that a lifespan "calls nothing" checks `httpx2_wire.calls` as well as
  `respx_mock.calls`.
- **Never `httpx2.alias_httpx()`.** It moves the whole process onto httpx2, Archiver's own
  clients included, so the suite would test a stack production doesn't run.
- The request log line is on logger `httpx2`, one per call, as httpx's was. TLS is OpenSSL's
  store, not certifi ([DEPLOYMENT.md](DEPLOYMENT.md) § TLS trust).

## Import placement - scope and exemptions

- No inline module imports; all at file top - `src/`, `tests/`, `scripts/`, and
  `alembic/` alike. Ruff `PLC0415` enforces this in CI (archiver#97); `if
  TYPE_CHECKING:` guards are module-level and pass. The vendored SDKs under
  `clients/` resolve their own `[tool.ruff]` config and are exempt - their
  generated code imports lazily to dodge circular imports.

## Ruff's scope - what it reads, and what it must not

Since ruff 0.16 (archiver#242) `ruff format` also formats the `python` fences
inside `*.md`. Markdown is kept in scope - a sample in a live doc is worth
formatting - with two trees held out in the root `[tool.ruff] exclude`:

- `docs/plans/` - dated snapshots of what was proposed at the time, not
  maintained source. Reformatting their samples rewrites a record.

  **A date is not what decides this.** `CHANGELOG.md` entries are dated too and
  stay in scope: their samples are migration guidance someone runs today, so
  formatting them is maintenance. A plan's samples describe what was intended
  at the time, and editing them makes the record disagree with what shipped.
  Ask which of the two a document is before adding it here.
- `skills/` - overrides quoting vendor skill text, where keeping the two
  byte-comparable is what makes a re-sync merge (archiver#243) reviewable. It
  is also where file-level symlinks into `skills-vendor/` lived until
  archiver#457 made every vendored skill a directory link, which ruff does not
  follow. The main CI workflow checks out no submodules: ruff reading a file
  link that dangles there is `io: No such file or directory` and a red build,
  no formatting opinion involved. `tests/scripts/test_ruff_config.py`
  re-derives that set of symlinks from `.gitmodules` rather than naming one
  path, so the next vendored reference file cannot repeat it.

**A nested `[tool.ruff]` table governs everything beneath it.** The root
`exclude` never reached `clients/python/src/archiver_client/generated/`,
because `clients/python/pyproject.toml` carries its own table - which, having
no `select`, tracked ruff's *default* rule set and picked up 91 findings the
day those defaults widened. That config now selects its rules explicitly and
excludes the generated tree under `[tool.ruff.lint]` only: `ruff format` must
still reach it, because the client-drift check (a `lint` step) formats it and diffs the result
against the committed tree (`clients/python/scripts/regen.sh` delegates its
write to that gate). A `lint.exclude` pattern filters per file rather than
pruning the walk, so the trailing `/**` is load-bearing. The generator's own
import-fixing hook honours the exclude too, so a tree generated in place skips
import sorting and pruning. The gate generates at a staging path, which is why
regen.sh must never generate on its own (#272).

The `rev:` in `.pre-commit-config.yaml` and the `ruff` pin in `pyproject.toml`
move together; a skew means the commit-time hook and CI disagree about what is
an error. The same test fails when they drift apart.

## CI and pre-commit - what runs where

The checks behind every rule above, by file (moved from the layout tree in
[ARCHITECTURE.md](ARCHITECTURE.md#project-layout)):

```
.github/workflows/             CI (ci.yml) — merge-check job (push only: skips the
                               rest when a passing PR run tested the same tree,
                               scripts/ci_tested.sh, #460), lint job (ruff check +
                               ruff format --check + check_version_lockstep.py +
                               client-drift: regen vendored clients
                               from committed OpenAPI snapshots, fail on diff;
                               then the SDK's own pytest suite under its lockfile;
                               + changelog: changes under
                               alembic/versions/, src/api/routes/,
                               src/api/schemas/, or clients/python/ must touch
                               CHANGELOG.md — path-triggered, not commit-type;
                               opt out via `no-changelog` PR label; then
                               scripts/sdk_tag.py check: every SDK release on
                               the base has its sdk-v tag, #409), test job
                               (alembic upgrade, pytest), browser job (#546).
                               Both start Postgres with scripts/ci_service.sh:
                               mirror.gcr.io, then ECR Public (#732); the
                               skill's own copy, never edited here.
                               Triggers on push/PR to main.
                               audit.yml — scripts/audit_lock.sh on push, PR, weekly
                               and dispatch; report-only, outside deploy.sh's gate
                               (#420; DEPLOYMENT.md "Lock audit")
.github/dependabot.yml         Weekly github-actions bumps of the workflows' SHA pins
                               (#192); see DEPLOYMENT.md "Dependabot"
.pre-commit-config.yaml        ruff check + ruff format + standard pre-commit-hooks
                               + test_check_changelog.sh (pre-push stage), plus a pre-push guard
                               (scripts/check_changelog_on_push.sh) that mirrors
                               the CI changelog check before the push leaves the
                               clone. Run `uv run pre-commit install` once per
                               clone — installs both pre-commit and pre-push
                               hook types via default_install_hook_types.
```

**`main` takes PRs only** (#644, #673): ruleset `29796620` (*main: PRs only*), no bypass
(the operator included), no deletion or force-push, 0 approvals, **merge
commits only** (`scripts/ci_tested.sh` needs the second parent). It requires
`merge-check`, `lint`, `test` and `browser` (app 15368) on a PR's head; a
skipped `merge-check` counts as passed. **Required, not strict:** a `BEHIND`
PR reads `CLEAN` and merges as it is. What still holds: the head passes all
four; `main`'s push run re-tests any merge commit no PR run tested; `deploy.sh`
refuses a commit without green, so a bad combination lands but never deploys
(fix forward); a conflict blocks (`DIRTY`).

- **Change the ruleset only by API:** `PUT repos/CannObserv/archiver/rulesets/29796620`
  built from the live copy, `jq -S` before and after. Unticking "up to date"
  in the UI drops the whole required-checks rule (CannObserv/broker#182, V1).
- **Dependabot:** `@dependabot rebase` only on a conflict. Never *Update
  branch*: Dependabot stops maintaining the PR (`@dependabot recreate` after).
- **The cadence PR** (`context-cadence.yml`): the workflow starts its checks on
  each weekly push (#720), so merge it on green like any other. A green
  `start-checks` doesn't prove they started: read the PR's own checks. If one
  reads `action_required`, approve the held runs or close and reopen the PR.
