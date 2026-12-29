# Dashboard - the Information Item detail screen's action routes

**The InfoItem hub's action-route contracts: the Overview's rename, the shared
Watcher-POST contract, the routes retired with the SDK, and the always-200
always-flash replication outcome rule.** Split out of [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md), which
keeps the screen's sections, partials and swap targets, when that file passed
its context budget. [PAGES.md](PAGES.md) keeps the inventory line for each
route; a behaviour change updates both, in the same commit.

## Action-route contracts

Moved here from [PAGES.md](PAGES.md), which keeps the inventory line for each of
these routes. This is the behaviour behind them.

**`name`** (archiver#474; dashboard only, no API route - operator, 2026-12-01).
`PUT …/{id}/name` (form `name`) through `rename_info_item`
(`src/core/services/info_item_name.py`): stripped, then non-blank, at most the
column's 200 characters (`InfoItemCreate`'s limit, pinned by a test), and free of
control characters - stricter than the API's create, which strips nothing and
takes a newline (and 500s on a NUL). It locks the
row `FOR NO KEY UPDATE`, so two tabs serialize: last write wins, and each logs the
name it replaced. **200** answers `_name_row.html` (`#ii-name`, `outerHTML`) with a
top-level `<title>`, which htmx lifts into `document.title`, and the `<h1>`
out of band (`_name_heading.html`, outside the row), and focuses
`#info-item-heading`. **422** (blank, too long, a control character) lands in `#ii-name-error`, the typed
value kept; an unknown item is a 404. The stored name again writes nothing (no
`updated_at` bump) and logs nothing. A rename logs one INFO `info item renamed`:
`info_item_id`, `old_name`, `new_name`, `surface`, `changed_by` (`app_users.id`,
never an email - #567's rule). The row is the Organization row's shape (#583): a
readout spanning the row, Edit at its right; Cancel and Escape restore the stored
value and refocus Edit. Allowed on an archived item.
**It touches nothing else:** the rep bag's `info_item.name` is its own value and
`info.registry` carries no name, so nothing announces and no path moves.
Notifications take the new name at their next compose. **Known limit:** the
Path fields block's `info_item.name` suggestion shows the old name until that block
re-fetches or the page reloads - a `replicationChanged` would discard unsaved
Fields input (#307).

**The Watcher action POSTs share a contract.** `toggle-watch-active`,
`watch-cadence`, the two `temporal-profile` routes and `check-now` answer an
**empty 200** with `HX-Trigger: {"watcherUpdated":{}}` (`_watcher_response`).
Their forms use `hx-swap="none"`, so the trigger is what refreshes
`#watcher-section`. Until archiver#479 the first four rendered a partial - the
retired status strip, or the section - that htmx discarded, and a failed write
rendered a `degraded` state nobody saw. A refusal or a failure adds a
`showFlash` to that trigger rather than 500ing (#60, #61), and the flash is what
the operator reads. Each form also carries
`hx-on::after-request` moving focus to `#watcher-heading` (archiver#181): the
refresh destroys the control that was clicked, and the `<h2>` is the nearest
thing that survives it, living in `detail.html` outside the swapped region. The
focus-script-in-the-response trick the domain notes row uses cannot work here -
`hx-swap="none"` discards the body a script would ride in.

**There were five.** `begin-watching`, the SDK's `check-now`, and `resync-watcher` were
SDK-backed outbound HTTP calls and retired with it in archiver#142, along with
the 409-adoption recovery and the stale-link reconcile they triggered (a `WatcherNotFound` NULLed `watcher_item_id` so the
panel could re-offer "Begin Watching"). Nothing replaces them individually:
reconciliation is level-triggered off `info.registry`, so there is no per-item
push to retry, no remote id to go stale, and no provisioning gesture to repeat.
The two survivors are *local* writes
that announce and let Watcher converge; the route entries in [PAGES.md](PAGES.md) name only what each adds.

**`toggle-watch-active`.** The section re-render still shows applied state, so the button flips only once Watcher reports back on `info.watch-status` - the lag window is the announcement round-trip and stays visible as generation drift. Before Watcher's first report there is no applied state, so the button is named by the announced one (archiver#613) and flips at the click, with no pending state until that report lands: an item registered unwatched offers Start watching, a watched one Stop watching, and one with no announced opinion (`watch_active` NULL) none - #151's rule, where both labels would be guesses; archived and host-suspended items get none, as in `watching`. The wizard's redirect always lands ahead of that first report, so before #613 an unwatched registration was a dead end with no toggle. The affordance is gated on `has_active_source` - as the cadence editor is, and as the panel's own state now is (archiver#142): mutating policy on an item that cannot announce live would emit a *tombstone* and burn a generation for nothing. **The route enforces the same gate** (archiver#167), for a stale tab whose binding was deactivated after render, or a script: on an unannounceable item it writes nothing, flashes "no active source with extraction specs", and fires `watcherUpdated`, whose re-render shows `not_watching` and corrects the tab. `watch-cadence` does the same, before its vocabulary check. A failed local write rolls back and flashes "the change was not saved"; nothing renders, so the rolled-back ORM object is never read (`MissingGreenlet`).

**`check-now`** (archiver#370, epic #359 A11; a header control beside the watch toggle since #485). The Watcher-POST contract: `watcherUpdated` re-renders the section, an `info` toast says "Check requested", and focus moves to `#watcher-heading`. It commands rather than announces: `request_check` (`src/core/services/watch_check.py`) locks the item, then outboxes one `WatchCheckCommandEmit` on `info.watch-check` beside a `watch_check_commands` row, `requested_at` stamped at that write. **Live since F4 (#482).** Off (`ARCHIVER_WATCH_CHECK_ENABLED` unset), the button is absent and this route and `GET …/watch-check` 404, enqueueing nothing. **One open command per item** (D4): a click while the latest is pending writes nothing and flashes a warning, sparing the round trip to Watcher's `fetch_open`. A retrieval's command counts, and the warning names it (#714). A failed write flashes an error. **Not gated on announceability:** Watcher's pre-flight is the authority, and its `check_rejected` reason is the answer the toast carries. **Refused only where every fetch is stopped** (archiver#714): an archived item ("Archived: restore the item to check it.") or a suspended host ("Host suspended: resume the host to check it."). `request_check` reads both under the item's lock. Watcher can't refuse either: both reach it as `active: false`, which since CannObserv/watcher#540 stops only the schedule. **Watching has no say:** a check is one fetch, so an unwatched item can be checked, and stays unwatched. Where refused, the button is disabled with no reason beside it (operator, 2026-12-04), and the route writes nothing and answers a `warning` toast with the reason, for a stale tab or a script. An item Watcher has never reported on is checkable: a check is how a first report is had.

**The control** (`info_items/_watch_check.html`, `#watch-check`) sits in `.watch-panel__header`, on the cadence editor's gate (`has_active_source`), in `watching` and `no_status` - beside the watch toggle, Restore or the suspended note, or alone (#485). No label, readout or badge of its own: the **Health** cell carries the outcome, with a `Check pending` `badge--info` while one is in flight (`Retrieval in flight` when `retrievals.command_id` names it, #714, for the same 15 min). Its state is derived at render, never stored as success (D2), first match wins:

1. a rejection recorded on the command → **Check rejected: `<reason>`**, verbatim (the vocabulary is Watcher's, opaque here);
2. `watch_status.last_full_fetch_at` > `requested_at` → **Checked**, plus the `watch_health` macro (`_macros.html`, archiver#371), which the panel's Health cell shares so the two cannot drift: the badge, then only when `health != "ok"` the `health_reason` verbatim and ` · <health_status_code>` when set, or muted "reason not reported" when the reason is None (absent and null alike, cannobserv's rule). A 200 whose extraction then failed is done + ERROR. **A failed attempt is done too** (#730): `health` `error` with `last_attempt_at` > `requested_at`, since a dead link delivers no bytes and never moves `last_full_fetch_at`. `last_attempt_at` alone doesn't count, because a scheduled 304 moves it. A retrieval's command is also done once that retrieval is `failed` (#714), whatever the status says since;
3. older than `ARCHIVER_WATCH_CHECK_TIMEOUT_SECONDS` (15 min) → **No answer yet**, naming `info.watch-check.dlq`;
4. otherwise **Check pending**: the button is disabled and the control polls.

**The poll toasts once per command** (`poll_answer`, `src/dashboard/watch_check_view.py`). `GET …/watch-check?command=<id>&shown=<rung>` carries what the page last rendered: the same rung is a **204**; a changed rung of the same command answers the control at that rung (inert once terminal, so no later tick sees the old one) plus `watcherUpdated` - Health, Last attempted and Last observed refresh - and that rung's toast. done is `success` when health is `ok`, else `warning` with the reason; rejected is `warning` with Watcher's reason; no answer is `warning` naming the DLQ. Another command (a second tab) or a GET without the params re-renders silently, and nothing else - a section render, a reload - toasts. **A retrieval's command never toasts** (#714): nobody clicked. Its poll still refreshes the section, and it doesn't hold back the first-report and adoption polls, which a clicked check does to protect its toast. **No answer keeps watching** every 30 s for two hours from `requested_at` (Watcher's error horizon, below; never under twice the timeout), so a late done still toasts; after that it stops, and a completion shows on the next render.

Rungs 1 to 3 re-enable the button, and the next click mints a fresh `command_id` and `requested_at`. **No answer is not a verdict** (D5): a later completion still flips it to done. Three causes reach it: Watcher dead-lettered the command (5 failed attempts, no `check_rejected`), Watcher is down, or the fetch is silent on Replicator's side. Watcher reaps a silent fetch at 1800 s and errors the item only after 3 re-issues, about 2 h. A click after no answer separates the cases: Watcher rejects it `fetch_open` while the first fetch is still open, and accepts it after a dead letter. **Any full fetch after `requested_at` completes the check**, a scheduled one included: the content is fresh either way. **A scheduled failure completes it too** (#730), in three cases: it failed before Watcher read the command (about a second), whose own fetch goes on to update Health, seen on the next render; it was open when Watcher read it, and arrives before the `fetch_open` rejection, which Watcher sends from a once-a-minute drain; or the command was dead-lettered, and any later failure ends it. The toast is still true of the item. A rejection landing after it changes the rung silently: the control stopped polling at done. **A scheduled 304 un-answers a failed check** (known limit): the status is a level and the outcome isn't stored, so a link that recovers unchanged clears the error. Inside the 15 min the check reads pending again; after it, no answer. A page rendered from then on polls, up to the two hours, and the next scheduled fetch that fails or delivers bytes toasts the old check again. **The clocks differ:** `requested_at` is Archiver's and the status stamps are Watcher's, on separate VMs, compared with no slack. A revoked item's `watch_status` row is deleted, so its command ends `rejected: unknown_item` or as no answer. `check_rejected` is never a notification.

**`archive` / `restore`** (archiver#361). Not HTMX actions: plain POST→303 to the detail page, so the Overview's `archived` badge re-renders with the panel - the Domain archive's shape (SCREENS.md § *Allowed variant*). Both call `src/core/services/info_item_lifecycle.py`, which locks the item `FOR UPDATE`, writes only on a real transition (archive keeps its first timestamp) and announces through `announce_policy_change`, so an unannounceable item stores the state and emits nothing (#167). **Not gated on `has_active_source`**, unlike the toggle: archiving an unannounceable item burns no generation, and the next binding announces with the archive in place. `toggle-watch-active` is not refused on an archived item (D3): it stores intent, which restore applies.

**`watch-cadence`.** Whole-document replacement, never a merge - a merge would make "delegate" unreachable once an interval had been set, the same reasoning the API's `PUT /watch-spec` gives. Parsed by `resolve_cadence` (`src/dashboard/cadence.py`, archiver#614), the one parser the wizard and the domain default share: a listed value (`15m`, `30m`, `1h`, `6h`, `1d`, `7d`), blank, or **Other…** - `interval_other`, held to the schema's `^[0-9]+[smhd]$`, a one-minute floor, because Watcher's `schedule_tick` runs once a minute and `30s` would quietly mean `1m` (`Domain.min_interval_seconds` is request spacing, not a cadence floor), and a 366-day ceiling: the tick adds the interval to `last_checked_at` unguarded, and past year 9999 the `OverflowError` would stop it for every item. The ceiling holds even for a stored interval. The item's own stored interval passes back unfloored, so an API-set value never strands a re-save. A refusal flashes its reason and writes nothing; a hand-posted choice outside the list is refused, since Other… is how to ask for one. The control is the shared `cadence_choice` macro (`_macros.html`): an off-list interval renders as Other… with its field filled, the field shows only while Other… is chosen (`syncCadenceOther` in `main.js`, on `change` and on `pageshow` for a browser-restored value; focus stays on the select, WCAG 3.2.2), and Cancel restores it with the select.

**`temporal-profile`, `temporal-profile/delete`** (archiver#365). The Watcher action contract above. Save parses the row's form (`src/dashboard/temporal_profile_form.py`: rules as `30:6h, 7:1h`, or a bare `2h` for seasonal; only the chosen type's dates are read) and calls `put_temporal_profile`, the service behind `PUT /api/v1/info-items/{id}/temporal-profile`. Unparseable text, or anything `ProfileInvalid` names (an ended window included), flashes "Profile not saved" with each problem and writes nothing. Save shares the cadence editor's announceability gate; Delete does not, because removing a profile changes nothing on an unannounceable item's wire and must stay possible.

### Replication actions

**Every outcome is a 200, and every outcome flashes** via `HX-Trigger: showFlash` - issued at `success` naming the rendered destination, a recorded `skipped` row at `warning` naming its reason (it also renders as state in the Last run column), and a refusal the service will not record - `not_active`, `no_active_source`, `no_revision`, `assignment_unreachable` - at `error`. Refusals are 200s rather than 422s because htmx discards a 4xx body (see HTMX.md § **Inline validation errors** and the STYLE.md rule it points at). The outcome→flash translation is `src/dashboard/replication_actions.py`, shared with the RepSpec-scoped twin ([REP_SPEC_PAGES.md](REP_SPEC_PAGES.md)).

It exists because a new assignment on *stable* content otherwise never replicates - issuance is triggered by a new revision, and a stable InfoItem may never produce one.

**The latest revision is the one fetched last** (archiver#725), here and in every preview of a path. When a file changes and changes back, that is the older row in Revision History, so the previews say when it was *first captured* ([SCHEMA_SOURCES.md](SCHEMA_SOURCES.md)). The change back issues nothing by itself. A destination that was assigned when that revision was first captured already holds it, at a path that carries the revision's id. One assigned later, or whose copy was skipped, doesn't: click Replicate now. A RepSpec with a fixed "latest" path would keep the version in between until someone clicks Replicate now. None did on 2026-12-25; adding one reopens this.

**Replicate now records who clicked** (archiver#653): every row the occasion writes, a recorded skip included, carries `trigger='manual'` and `requested_by` = the operator's `app_users.id`, from both this route and its RepSpec-scoped twin. An automatic occasion carries `trigger='revision'` and no `requested_by`. The Last run column's provenance line shows it as `manual` / `automatic` ([INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md)); before #653 the only trace was the `Manual replication requested` journal line. The API asks through the same function (archiver#748, [REPLICATE_NOW.md](REPLICATE_NOW.md)): its rows are `manual` too, with the key in `requested_by_key`.

Every issue button - both scoped tables' Replicate now - is guarded twice: `hx-confirm` because the target is a permanent store, `hx-disabled-elt="this"` because htmx does not deduplicate concurrent requests from an element.

**Assign can replicate too** (archiver#654): *Add a destination*'s **Replicate the latest revision now** box, checked by default when a revision exists, issues the same manual occasion (`trigger='manual'`, `requested_by`) through `issue_for_assignment` after the assignment commits in the same request. It replaced #308's after-the-fact prompt. The form carries `hx-disabled-elt`, and ticking the box is the confirmation. One toast covers both writes, "Assigned RepSpec 'X'. Replication requested → <dest>". A replicate refusal is a warning in the same toast, "… Not replicated: <reason>", and keeps the assignment ([INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) § 5).

"Every outcome flashes" also depends on the poll yielding to the click (archiver#220): unsynced, a poll that landed first swapped the section out from under the action and discarded its response - swap, focus and toast - so the operator saw nothing on a fresh button, and a second click is a second occasion. Hence the `drop` sync (HTMX.md § *A section that polls and takes actions*).
