# archiver — API keys and their scopes

What an `X-API-Key` may call, how a route says what it needs, and the Settings
page that mints keys (archiver#381). Every other route: [API.md](API.md).

## The three scopes

`read` < `create` < `admin`. A key reaches every `/api/v1` route at its scope
and below. The vocabulary is `src/core/key_scope.py` (`KeyScope`, never
`Scope`: that is a notification subscription's domain-or-item scope).

| Scope | Reaches | Why there |
|---|---|---|
| `read` | Every registry GET; the five pure tools: `validate-source-spec`, `validate-rep-spec`, `validate-rep-fields`, `validate-watch-spec`, `resolve-rep-fields` | Store nothing, call nothing outside Archiver |
| `create` | Every registry and spec write that can be undone, the soft removals (archive, restore, the two `DELETE`s that set `deactivated_at`) and the deletes of a row `create` can rewrite anyway (the temporal profile, a notification subscription, a mutable identifier: an immutable one refuses deletion at any scope); a media preservation request (archiver#662: Replicator fetches the item's own source, never a URL the caller names); a retrieval request (archiver#714: Watcher fetches the item's own source, likewise); a copy of an item's current version (archiver#748: bytes Archiver recorded, to its RepSpec's own destination); a processing request (archiver#662: over inputs Archiver recorded, never a URI the caller names); the three tools that fetch a URL: `fetch-and-render`, `preview-extraction`, `propose-selectors` | A `read` key never makes the service fetch a URL its holder names |
| `admin` | Bus triage, its GETs included (`tools/dead-letters/*`, `tools/outbox/dead-lettered*`); `tools/republish-registry-announcements`; the two hard deletes, `DELETE /domains/{name}` and `DELETE /info-items/{id}`; growing the identifier-type catalog, `POST /identifier-types` (archiver#661) | Raw wire frames and bus actions; deletes that can't be undone; a vocabulary every client reads and no route can take back |

**The table of all 75 operations is `EXPECTED_SCOPES` in
`tests/api/test_key_scopes.py`**, and the OpenAPI publishes each one's scope as
`x-api-key-scope`. A route that moves scope changes both, visibly.

Key administration isn't in the API: only the dashboard mints, renames and
deletes keys. `/health` and `/openapi.json` need no key. Scopes don't touch the
dashboard, whose writes and triage ([BUS_TRIAGE.md](BUS_TRIAGE.md)) are
authenticated by the proxy session.

## The check

- **One declaration per route:** `openapi_extra=requires("<scope>")` in its
  decorator (`src/api/scopes.py`). `requires` refuses a value outside the three
  at import.
- **One check:** the `/api/v1` router's `require_api_key` (`src/api/deps.py`)
  reads the matched route's declaration. **A route that declares nothing
  needs `admin`.** No route carries a `require_api_key` of its own; one that
  needs its caller asks `get_api_principal` (`key_id`, `user_id`, `scope`),
  answered from the same lookup.
- **The census** (`tests/api/test_key_scopes.py`) fails on an undeclared route,
  an unknown value, a second `require_api_key`, or any drift from the table.
- **No transaction across an outbound wait (#521).** `resolve_api_key` stamps
  `last_used_at` and **commits**, before the scope is compared in memory, so
  every route body starts with no transaction. Uncommitted, the stamp held the
  key's row lock across Power Map, fetch and broker waits, queueing same-key
  requests and blocking migrations; read-only routes rolled it back. A route
  that reads and then waits commits first, holding what it read (the identity
  map is weak): today `PUT /info-items/{id}/org`. No other dependency takes the
  session. Pinned by `tests/api/test_transaction_scope.py` (#405's shape,
  [UI.md](UI.md)); a new wait gets a test there.
- **A refused call still advances `last_used_at`:** the key was presented and is
  live, which is what an operator asks before deleting one.

## The refusals

| Request | Status | Envelope |
|---|---|---|
| No `X-API-Key` | 403 | `auth`, `Not authenticated`, no `data` |
| A key that matches no row | 401 | `auth`, `Invalid API key`, no `data` |
| A key below the route's scope | 403 | `auth`, `API key scope 'read' does not allow this route; it needs 'create'`, `data: {"required_scope": "create", "key_scope": "read"}` |

A caller tells the two 403s apart by `data`. The SDK raises `AuthError` for
both, with `.data` parsed.

## The column

`api_keys.scope varchar(16) NOT NULL DEFAULT 'read'`, held to the three by
`ck_api_keys_scope` (migration `0c6b3f1e9a27`). Every key that existed before
it reads `read`, and so does an `INSERT` that omits the column. The read role
sees `scope` (`src/core/reader_grants.py`); `key_hash` stays withheld.

**A scope is fixed at minting.** To change one, mint a new key and delete the
old: a scope only ever rises by handing someone a new secret.

## Who holds which

- **The Watcher imports** (`ARCHIVER_API_KEY`, [ENVIRONMENT.md](ENVIRONMENT.md))
  call only `read` and `create` routes: a `create` key.
- **API triage on 8000** ([BUS.md](BUS.md), [BUS_CONSUMERS.md](BUS_CONSUMERS.md)):
  an `admin` key. The dashboard's Bus triage screen needs none.
- **An MCP server writing to the registry** (#3 Phase 2, #382): `create`. It can't
  reach triage, the republish, or a hard delete.
- **The CLI** (CannObserv/cli#1559), the first off-VM machine caller: a `create`
  key beside an exe.dev VM token ([Off-VM callers](#off-vm-callers)).
- **A dev key for an 8001 wire check**, minted by hand into `archiver_dev`: name
  `scope` in the `INSERT`; left out, it is `read`. Label it for deletion and
  delete it after.

## Off-VM callers

Archiver binds loopback behind the exe.dev proxy's login gate (D3,
[reference/tailscale.md](reference/tailscale.md)), so a caller off the VM sends
two credentials (archiver#665): an exe.dev **VM token** in
`X-Exedev-Authorization: Bearer <token>`, which the proxy consumes and strips, and
its `X-API-Key`, which decides the scope as for any caller. SDK:
`ArchiverClient(headers=, httpx_args=)` (5.25.0).

**The dashboard refuses a token** (option 2 of #665). The proxy gives a token
caller the same `X-ExeDev-UserID`/`X-ExeDev-Email` pair a browser gets, which on
its own is every dashboard write. A token signed with a `ctx` also arrives with
`X-ExeDev-Token-Ctx` [stated: exe.dev's HTTPS-tokens docs; measured by #665's
post-deploy probe], and `get_dashboard_user` answers any request carrying that
header with a 403 ([UI.md](UI.md) § Authentication). The API ignores it.
**A token without `ctx` can't be told from a browser:** mint only by the runbook
below. `ssh exe.dev ssh-key generate-api-key` has no `ctx` option [stated:
exe.dev's `help ssh-key generate-api-key`, 2026-12-15], so it is not used.

**Minting runbook** (operator, on the workstation; VM `co-registrar`). The token
is signed locally by a key used for nothing else, so removing that key revokes
it. It never appears on a command line, in output, or here: it goes straight to
the CLI's `.env` as `CO_ARCHIVER_EXEDEV_TOKEN` (the name is cli#1559's).

```bash
CLI_ENV=~/path/to/cli/.env                    # edit: the CLI checkout's .env
ssh-keygen -t ed25519 -N '' -C co-cli@co-registrar -f ~/.ssh/exe_dev_co_cli
cat ~/.ssh/exe_dev_co_cli.pub | ssh exe.dev ssh-key add
ssh-keygen -lf ~/.ssh/exe_dev_co_cli.pub      # record the fingerprint: it revokes
EXP=$(python3 -c 'import time; print(int(time.time()) + 90 * 86400)')
PERMISSIONS="{\"exp\":$EXP,\"ctx\":{\"caller\":\"co-cli\"}}"
b64url() { tr -d '\n=' | tr '+/' '-_'; }
PAYLOAD=$(printf '%s' "$PERMISSIONS" | base64 | b64url)
SIGBLOB=$(printf '%s' "$PERMISSIONS" \
  | ssh-keygen -Y sign -f ~/.ssh/exe_dev_co_cli -n v0@co-registrar.exe.xyz \
  | sed '1d;$d' | b64url)
printf 'CO_ARCHIVER_EXEDEV_TOKEN=exe0.%s.%s\n' "$PAYLOAD" "$SIGBLOB" >> "$CLI_ENV"
rm ~/.ssh/exe_dev_co_cli                       # the token is minted; the key's job is done
unset PERMISSIONS PAYLOAD SIGBLOB EXP          # the token's parts leave the shell
```

- **The signing key is an account SSH key**, broader than the token it signs, so
  its private half is destroyed once the token exists. The public half stays on
  the account: that is what keeps the token valid.
- **Expiry:** 90 days (`exp`, signed). exe.dev's default is never; it recommends
  always setting one. Re-mint before it lapses: repeat the runbook, then revoke
  the old key.
- **Revoke:** `ssh exe.dev ssh-key remove <fingerprint>`. No other key or token is
  touched. exe.dev documents no revocation for a `generate-api-key` token.
- **The key:** a `create` key minted on Settings - API Keys, kept beside the
  token in the CLI's `.env` (its name is cli#1559's).

## Settings - API Keys (`/dashboard/settings/api-keys`)

**GET** - lists the current user's keys. Table columns: Label, Prefix, Scope,
Last Used, Actions. Scope is a badge: `read` muted, `create` info, `admin`
warning. The create form starts collapsed; "+ Add key" in the header expands it.

**POST** - creates a key from `label` (required) and `scope` (a `<select>` of
the three, `read` preselected; absent, `read`). **Any signed-in user may mint
any scope** (#381 D3): each already holds the dashboard's own triage and
destructive actions through the session, so an `admin` key reaches nothing its
minter can't. Returns the full page with `new_raw_key` in the template context,
rendered as the reveal box's text (Copy reads it back, `apiKeyReveal`) and shown
once; the create form collapses (`showForm` resets to false) and the reveal
panel appears above the table. After navigation the raw key is gone.

A blank label - spaces, which pass the input's `required` attribute - or a scope
outside the three returns the page **at 200** with `HX-Trigger: showFlash` at
`error` level and no key created. It was a `raise_422` until archiver#178, and
since the form is boosted htmx discarded the response whole: the button looked
dead.

**DELETE `/dashboard/settings/api-keys/{id}`** - HTMX delete; the response
replaces `<tr id="key-row-{id}">` with an empty string, removing the row. 404 if
the key belongs to a different user.

**PATCH `/dashboard/settings/api-keys/{id}`** - renames the label (`label` form
field, submitted via `hx-include`); it never reads a `scope`. Returns the
`settings/_api_key_row.html` fragment replacing the row in view mode. 404 if the
key belongs to a different user - ownership is resolved before the label is
judged. A blank label returns the **unchanged** row at 200 with an `error` flash
(archiver#178): a refused swap left the row looking exactly as it does after a
successful rename.

Partial template: `settings/_api_key_row.html` - reusable `<tr x-data="apiKeyRow">`
used both in the list render and as the PATCH response. Starts in view mode
(`editing: false`); Edit switches to edit mode, Save sends the PATCH, Cancel
reverts with no server call. The Scope cell has no edit mode.
