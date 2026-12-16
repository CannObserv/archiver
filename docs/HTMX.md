# Archiver Dashboard - HTMX Patterns

**How the dashboard uses HTMX: boosted navigation, the 422 and flash
contracts, failure surfacing, the async-partial, action-swap, live-filter,
polling and shared-section patterns, and the JSON data island.** Split out of
[UI.md](UI.md), which stays the index and the shared mechanics (URL map, auth,
error pages, document-level scripts). Same living-doc rule: a change to one of
these patterns updates this file in the same commit.

## Boosted navigation

`<body hx-boost="true">` - all in-dashboard `<a>` links and form submissions use HTMX fetch automatically (no full page reload). HTMX swaps the `<body>` and updates `<title>`; the `<head>` stays the first load's, so a boosted GET whose response names another build loads the whole page instead (`stale-build.js`, [UI.md](UI.md) § Document-level scripts, #586). A partial from another build gets a Reload toast instead (`X-Archiver-Build`, #589).

**A form the exe.dev proxy answers opts out with `hx-boost="false"`.** The topbar's Sign out posts to `/__exe.dev/logout`, which never reaches the app. Boosted, that XHR failed with "Could not reach the server" and left the operator signed in (#404, measured on 8001). Any other `/__exe.dev/` link or form needs the same opt-out.

## Inline validation errors (`hx-target-422`)

`<body hx-ext="response-targets">` enables the vendored
`htmx-ext-response-targets` extension, which lets a form send a failure response
somewhere other than its success target. A form that can 422 carries
`hx-target-422="#some-error"` and the route returns just that error `<div>`, so
the message lands beside the field instead of replacing the whole form. Both
forms in `info_items/_swap_primary.html` use it, as does the Rep Fields save on
the InfoItem detail screen (archiver#302); route entries elsewhere name only
their target id.

**A refusal the operator can override goes to the same target as a 409.** The
Rep Fields save carries `hx-target-409` beside `hx-target-422`: a valid bag that
moves where an assignment replicates comes back as a 409 fragment with a
confirm button, not as an error. That button re-sends the **exact payload it
warned about**, pinned in `hx-vals` (which overrides the enclosing form's
fields), plus the override flag, never the form's current values. Otherwise an
edit made after the warning would ride through on a confirmation given for
something else. When one target receives successes, refusals and confirmations
alike, it is the only live region (`aria-live="polite" aria-atomic="true"`), and
the fragments swapped into it carry no `role="alert"` of their own.

**Focus a swapped control only at `htmx:afterSettle`.** A focus script in a swap
response runs during the swap, but htmx binds the swapped-in forms in settle. An
Enter on a button focused before then submits its form natively: a second, plain
POST and a full-page reload, which drops focus to `<body>`. The Fetch Mode card's
Confirm hit this in Chromium on 8001 (archiver#379,
`tests/browser/test_render_confirm.py`), so it listens for `htmx:afterSettle`
once. Focusing a heading needs no wait: it submits nothing.

This is the form-level counterpart to the pagination clamp (see **Pagination
params are clamped, not validated**) - query-param errors are removed by
clamping, form-field errors are rendered.

The `hx-target-422` shape (extension vendored at v2.0.4):

```html
<form hx-post="/dashboard/path/to/action"
      hx-target-422="#my-error">
  <div id="my-error" role="alert" aria-live="polite" aria-atomic="true"></div>
  <!-- fields -->
</form>
```

Rules:
- `hx-target-422="#my-error"` routes 422 responses into `#my-error`. Requires the `response-targets` extension; without it the attribute is silently ignored and 4xx responses are discarded.
- The server returns `422` with an HTML fragment: `<div id="my-error" role="alert" aria-live="polite" aria-atomic="true"><p class="text-danger">…</p></div>`. Including the same `id` in the response preserves the element for subsequent submissions (default swap style is `outerHTML`).
- `aria-live="polite" aria-atomic="true"` is required on the error target so screen readers announce the complete message on each update.
- On success, the server returns `204` with an `HX-Redirect` header. HTMX follows it as a full-page navigation regardless of `hx-target` settings.
- Place the error div inside the same Alpine `x-show` container as the form so it stays in DOM when the panel is toggled. Placing it inside the `<form>` element satisfies this by default; outside-form placements (e.g. after `</form>` but within the same `<details>`) are valid if the enclosing container is under the same Alpine toggle.


## Flash messages

Server returns `HX-Trigger: {"showFlash": {"level": "success", "body": "Saved."}}` alongside a mutating response **whose outcome the swap does not already make obvious**. A swap that visibly replaces what the operator just acted on - the assignment-table deactivate, say - carries no toast; a swap whose result is a badge inside a re-rendered region does, and an *irreversible* action carries one on every outcome (see **Irreversible actions guard themselves twice**). The rule is "the operator must be able to tell what happened", not "every mutation toasts". `flash.js` (loaded in `base.html`) injects `.flash--*` divs into `#flash-region` - a `position: fixed` viewport overlay (a direct `<body>` child, outside `<main>`, so HTMX content swaps can't wipe live toasts) anchored top-right on desktop and full-width top on narrow viewports, so toasts stay visible at any scroll position (archiver#65). `flash.js` recreates `#flash-region` and both announcers if they are missing, so a swap that replaces the whole of `<body>` (the error page below) cannot silence the next toast. **Note:** `flash.js` must be in the `base.html` script list - if it is dropped, every `showFlash` is silently ignored site-wide (CannObserv/archiver#62). A detail may name an `action` (only `"reload"`, #589): a `.flash__action` button whose label and behaviour `flash.js` fixes, never the payload; the announcement stays the body, which names it.

Dismissal is severity-based: `success`/`info` auto-dismiss after 6 s; `error`/`warning` persist until the operator clicks `.flash__close` (failures must not vanish unseen). The visible overlay caps at 4 slots, with two overflow affordances (archiver#73):

- **Transient overflow.** A `success`/`info` that arrives while 4 persistent toasts fill the cap is *not* dropped - it shows as a single overflow lane below them (momentarily 5 visible) for the full 6 s, then auto-dismisses. Only the newest transient occupies the lane (last-write-wins); older surplus transients are evicted oldest-first.
- **Persistent overflow.** A 5th `error`/`warning` no longer evicts the oldest (which silently lost failures before #73). Instead the 4th slot becomes a `+N more` counter button: the newest 3 stay visible and older ones collapse behind it. Activating the counter (click/Enter) expands the overlay to show all and removes the counter - there is no re-collapse affordance; once engaged the operator dismisses each. The counter counts hidden *persistent* toasts only, and because it occupies a slot the smallest N is 2 (first seen at the 5th persistent toast). A fresh pile (after all toasts clear) starts collapsed again.

Accessibility: announcement is decoupled from the visible overlay (archiver#73). Two visually-hidden live regions declared in `base.html` - `#flash-announcer-assertive` (`aria-live="assertive"`, errors) and `#flash-announcer-polite` (`aria-live="polite"`, all other levels) - receive *every* message, so assistive tech hears it even when the visible cap suppresses or collapses the toast. Visible toasts therefore carry no live role. The `+N more` counter is a real `<button>` (`aria-expanded`, `aria-controls="flash-region"`, `aria-label="Show N more notifications"`); expanding moves focus to the first revealed toast's dismiss button. The `flash-in` animation is suppressed under `prefers-reduced-motion` via the global reduced-motion block in `dashboard.css`.

Levels: `"success"` | `"warning"` | `"error"` | `"info"`.

**A polled outcome toasts once, from the poll's response alone** (archiver#485, #491): never from a render that merely shows it, such as a section re-render or a reload, or the outcome replays. How a poll knows it saw the change: § *Blocks that share a section*. The toast is also how a screen reader hears the outcome: the announcers outlive every swap, and a live region that a swap inserts isn't reliably announced (#370 CR 4). So a polling block carries no `aria-live` of its own. `#watcher-section` still does, until #491's screen-reader run shows whether it doubles a toast. A polled request's levels: the request `info`; a success `success`; a failure the far side reports, or no answer, `warning`, which persists. `error`, which goes to the assertive announcer, stays for the dashboard's own refusals and failures.

## Live validation

SourceSpec and RepSpec editors use HTMX to POST to `/api/v1/tools/validate-source-spec` (or `-rep-spec`) on blur and render inline error feedback.

## Failures are surfaced, not swallowed

**htmx does not swap a non-2xx response** (archiver#178). With `hx-boost` on `<body>` that
covers nearly every interaction, so before #178 a failed request did *nothing at
all*: no error, no change, no clue the click was even received. Two halves fix
it, and neither works alone.

**Server - `src/dashboard/errors.py`.** Four exception classes are wrapped so a
`/dashboard` path gets HTML where the API keeps its JSON envelope: `Exception`
(the crash), `StarletteHTTPException` (FastAPI's own 404 on a mistyped URL, its
405, and any `raise_envelope` a dashboard route makes),
`RequestValidationError` (a `Form(...)` field that never arrived - the one arm
the pagination clamp ([SCREENS.md](SCREENS.md)) cannot close), and `DBAPIError`
(archiver#650: a NUL byte Postgres refused is a **400** page, or a toast on a
partial, with no incident id since it is the operator's input; any other
database error is re-raised to the crash arm). Each wrapper *delegates* the
non-dashboard case back to the API handler: there is one handler slot per
exception class app-wide, so adding rather than wrapping would have answered the
SDK with HTML. `register_dashboard(app)` must
therefore run **after** `register_error_handlers(app)`.

The response shape follows the request - `_error_body.html` (the block alone)
for a *partial* htmx request, `_error.html` (standalone document) for a hard
load and for a **boosted** one: htmx takes its `<body>` and `<title>` as it does
any page's, and its build `<meta>` lets `stale-build.js` reload a new release's
error page rather than swap it into an old `<head>` (#586,
[UI.md](UI.md) § Document-level scripts). Neither extends `base.html`:
that template needs `user`, and the session that would supply it may be what
failed; both include `_theme_boot.html`, so the operator's colour scheme
survives the failure. A 5xx page carries an **incident id**, printed once and
logged beside the traceback (`journalctl -u archiver | grep <id>`); the
exception text itself never reaches the page.

A *partial* failure also carries `HX-Trigger: showFlash` - the same flash
mechanism as any other outcome, because htmx raises those events **before** it
decides whether to swap, so they survive a response it discards
(`tests/js/htmx-error-trigger.test.js` drives the real library to prove it). A
hard load has no htmx to read the header, and a boosted request swaps the page
in, so neither carries one. Reusing the flash also makes a class of bug
unrepresentable: `json.dumps` escapes non-ASCII, where the hand-written header
this replaced was latin-1 and reached operators as `Something went wrong ?
incident a1b2c3d4`.

**Client - `static/htmx-errors.js`,** loaded from `base.html`. On
`htmx:beforeSwap` for a failed response:

- **boosted (full-page) request** → `shouldSwap = true`, `isError = false`, so
  the server's error page is shown. This is also what finally makes a 404
  visible: `DashboardNotFound` has rendered a page since long before #178, and
  every in-dashboard link to a stale ID discarded it. One from another build
  is cancelled before the swap by `stale-build.js` and loaded whole instead.
- **partial request** → the swap is left refused (a fragment must not replace
  the screen) and the server's `showFlash` has already toasted. The listener
  speaks only when the response carries no flash - a failure from outside
  `/dashboard`, or one that never reached the handler - since a refused swap
  that says nothing is the whole of this issue. That fallback is deferred by one
  task: htmx runs extension `onEvent` hooks *after* DOM listeners, so a form
  carrying `hx-target-422` has not been retargeted yet - by the timeout,
  `detail.shouldSwap` says whether response-targets claimed it, and a claimed
  failure is not toasted twice.

`htmx:sendError` and `htmx:timeout` toast as well: with no response at all
`htmx:responseError` never fires, and "the service is restarting" is the most
common way an operator meets this silence.

**What this does not change: a refusal is still a 200 with a flash.** Visible is
not the same as well-placed - a whole-screen error page in answer to a bad label
is worse than a toast over the form the operator is still looking at. Routes
that *decline* keep returning their partial at 200 with `HX-Trigger: showFlash`
(see **Flash messages** and `src/dashboard/replication_actions.py`). The error
page is for failures with no partial to return to.

---

## HTMX async partial pattern

For non-blocking page sections that call a slow or potentially unavailable service, load them after the page renders:

```html
<div id="target-id"
     hx-get="/dashboard/path/to/partial"
     hx-trigger="load"
     hx-swap="outerHTML"
     aria-live="polite" aria-atomic="false">
  <p class="text-muted text-sm">Loading…</p>
</div>
```

Rules:
- `hx-trigger="load"` fires once the page renders.
- `hx-swap="outerHTML"` replaces the placeholder. The partial **must** carry the same `id`, so later re-renders can re-target it.
- `aria-live="polite" aria-atomic="false"` is required on async content sections; an error target takes `aria-atomic="true"` (the 422 pattern above).
- The placeholder content degrades gracefully if JS is disabled or the request fails.

**Event-driven refresh variant.** To re-fetch on actions elsewhere on the page, add the event to the trigger: `hx-trigger="load, watcherUpdated from:body"` (`#watcher-section`). The server-side action endpoint (e.g. `POST /toggle-watch-active`) sends `HX-Trigger: {"watcherUpdated":{}}` in the response header. It bubbles from the triggering element to `body` and the section re-fetches: independent sections stay in sync without coupled endpoints.

## HTMX action-swaps-card pattern

For a mutating action on a detail page (submit a form, click a button) that should update just the affected card without a full-page reload, swap the card in place and toast the result. Used by clear-cache (`source_revisions/_detail_card.html`) and the Source Specs editor (`info_sources/_source_specs_card.html`).

```html
<form hx-post="/dashboard/path/to/action"
      hx-target="#the-card" hx-swap="outerHTML"
      method="POST" action="/dashboard/path/to/action">
  <!-- fields + submit -->
</form>
```

Rules:
- Extract the card into its own partial whose root carries the target `id` (e.g. `#the-card`). The route renders that same partial for HTMX requests so the swap re-targets cleanly on subsequent actions.
- **Progressive enhancement:** keep `method`/`action` (and, for buttons, a real submit) alongside the `hx-*` attributes so the action still works as a plain POST→303 when JS is disabled. Branch server-side on the `HX-Request` header: HTMX → partial; non-HTMX → 303 redirect (success) / full-page re-render (error).
- On success the route sends `HX-Trigger: {"showFlash": {...}}` for a toast, and moves focus to the card heading (`tabindex="-1"`, focused by an inline `<script>` gated on a `swapped` flag) so keyboard users are not dropped to `<body>` after the swap (archiver#78).
- **A swap that changes the page's title** answers a top-level `<title>` beside the partial; htmx 2 lifts it into `document.title`, but only at the response's top level. Take the suffix from `_title_suffix.html`, as `base.html` does (the InfoItem rename, archiver#474).
- **Validation errors** return the partial with the inline error at status **200** (not 422) so HTMX performs the swap - otherwise a 4xx is discarded unless the `response-targets` extension is wired (see the inline form error pattern above, which is the alternative when you want the error routed to a separate `#error` div rather than re-swapping the whole card). Give the inline error `<p>` `role="alert"` so screen readers announce it after the swap (focus lands on `<body>` otherwise), move focus to the card heading on the error swap too, and echo the operator's submitted input back into the field so a rejected edit isn't discarded.

## A list that filters itself

Each control applies itself; no Filter button (the notification log, archiver#632; the Domains list, #645; the Information Items list, #649). The `<form>` keeps `method="GET"`, `action` and a `<noscript>` submit, and adds `hx-get` to its own URL, `hx-target`/`hx-select` on the results wrapper, `outerHTML`, `hx-push-url="true"`, `hx-sync="this:replace"` and `hx-trigger="submit, change[target.tagName==='SELECT'], input changed delay:300ms from:#<input-id>"`: `changed` reads the listened element, and a form has no value. `hx-on::config-request` drops blank fields from `event.detail.formData`: the pushed URL names only set filters. The full page answers: no partial route. The wrapper holds Clear, table and pagination (and a visible count, if the page shows one); the form, outside it, keeps focus. The count is always announced, from an `sr-only` live region outside it (`hx-select-oob="#…:innerHTML"`). Back reloads (`historyCacheSize` 0): the form's values come from the URL.

## A column that sorts

The Domains list's Domain column (archiver#645); then the Information Items list (#649), where every `<th>` is a link opening its column at its natural direction (text and Status ascending, timestamps newest first), `NULLS LAST` both ways. The next sortable table follows these.

- **Params** `sort=<column>&dir=asc|desc`, checked against a dict of sortable columns; an unknown value is the default, never a 422 (SCREENS.md: the dashboard clamps). The query ends in the primary key: the #149 `order_by` guard can't read a column from a variable, and a non-unique column needs the tie-break.
- **The default leaves the URL:** both params are emitted together, and only off the default (`_sort_params`, `routes/domains.py`).
- **The `<th>` carries `aria-sort`,** which is what assistive tech reads; an `aria-hidden` ▲/▼ follows the label. The label is a plain boosted `<a>` to the same page with the filters and the flipped direction, so the full swap re-renders the form from the URL and filters and sort can't drift apart.
- **The form carries a non-default sort as hidden inputs,** so a live filter keeps it. Pagination carries filters and sort; Clear keeps the sort.

## A section that polls and takes actions

When a section both **re-reads itself** (`hx-trigger="every Ns"` on its root, swapping its own `outerHTML`) and is the **swap target of actions inside it**, the poll and the action race for one element. htmx resolves a request's target when the request is issued, and an `outerHTML` swap into a target an earlier swap removed is discarded - the swap, its focus script, and its `HX-Trigger` toast, which fires on the now-detached button and never reaches `document`. Unsynced, the loser is whichever response lands second, and that is often the action's: `hx-confirm` blocks the page, so the poll timer runs overdue while the dialog is open and fires just after the action is sent. If that poll also read before the action's commit, its render may be one that no longer polls, and the section stays wrong until reload (archiver#220, reproduced in Chromium on both screens that use this).

The poll must always be the one that loses:

```html
<div id="the-section"
     {% if poll.active %}hx-get="…" hx-trigger="every 2s" hx-swap="outerHTML"
     hx-sync="this:abort" hx-disinherit="hx-sync"{% endif %}>
  …
  <button hx-post="…" hx-target="#the-section" hx-swap="outerHTML"
          hx-sync="closest #the-section:drop">Act</button>
</div>
```

Rules:
- **`hx-sync="this:abort"` on the section.** An action synced here aborts an in-flight poll, and a tick that comes while an action holds the lock is dropped. htmx takes that lock *before* the native `confirm()`, so it spans the dialog too. The `every` timer reschedules itself whatever becomes of one request: an aborted tick needs no re-arming, and cancelling the dialog costs one tick.
- **`hx-disinherit="hx-sync"` on the section.** `hx-sync` inherits, and `this` resolves to the declaring ancestor, so without it every element inside - boosted links included - takes `this:abort` and is **dropped** mid-poll. The same inheritance is why `hx-sync` on the section alone is the wrong fix: it drops the click.
- **`hx-sync="closest #the-section:drop"` on every action inside.** An action with no `hx-sync` syncs on itself and never sees the poll. `drop` (the default strategy) still aborts an abortable poll. `abort` would drop the click. `replace` aborts an in-flight action, whose response - swap and toast - is lost though the server still commits it. `queue` parks the next action on the wrapper, where the first action's swap wipes it; if the first fails without swapping, the queued one fires later, behind a second confirm. The cost: a second action clicked while the first is in flight is dropped, and no confirm appears.
- **An action outside the section syncs on `#the-section:drop`** - `closest` finds nothing from outside (the picker's *Replicate now* prompt, archiver#308); `outside_action_sync_violations` checks it.
- Each screen asserts `poll_sync_violations(fragment, wrapper_id) == []` (`tests/dashboard/conftest.py`) against its poll fragment. That holds the templates to the attributes; `tests/js/htmx-poll-sync.test.js` holds the vendored htmx to what they are relied on to do. It has to: the `drop`-aborts-an-abortable-poll rule is htmx 2.0.8's implementation, not its documented contract - the docs say `drop` ignores a request while one is in flight - so a vendor bump could undo it with every Python test green.

Used by `info_items/_rep_spec_assignments.html`, `rep_specs/_assignments.html`, `info_sources/_capture_card.html` (archiver#380), and `info_items/_watch_check.html` (archiver#370, #485: a header control within the Watcher section, polling while its command is pending or unanswered). The Bus
triage sections (`bus_triage/_*_section.html`, archiver#271) take the action half without a
poll: every request inside, Re-list and paging included, syncs on `#<section>:drop`.

## Blocks that share a section

When one section holds several independently editable blocks (the InfoItem **Replication** section's Destinations, Path fields and Add a destination), make **each block its own swap target** and coordinate them with one event rather than one big swap (archiver#307):

```html
<div id="ii-rep-fields"
     hx-get="…/rep-fields"
     hx-trigger="replicationChanged[detail.source!=='fields'] from:body"
     hx-target="this" hx-swap="outerHTML" hx-disinherit="*">
  <h3 id="ii-rep-fields-heading" tabindex="-1">Path fields</h3>
  …
</div>
```

Rules:
- **An action answers with its own block**, and moves focus to that block's heading (the `swapped` focus script) - never to a sibling's.
- **An action that changes what a sibling renders also fires `HX-Trigger: {"replicationChanged": {"source": "<block>"}}`**; the siblings re-fetch on it. Sources: `assignments` (Deactivate), `fields` (a save), `picker` (Assign, with or without its *replicate now*), `org` (Link / Unlink, archiver#306). *Replicate now* fires nothing, anywhere: a re-fetch would discard unsaved Path fields input. Assign's replication rides its own `picker` event, whose Destinations re-fetch shows the new row `requested` and starts the poll (archiver#654). Fire on a real change, not on a click or a refusal.
- **Each listener skips its own source** (`[detail.source!=='<block>']`): the response already swapped the block, and a re-fetch too renders twice and can land the stale read second (`HX-Trigger` fires on receipt, before the swap).
- **A re-fetch never moves focus** (`swapped=False`): the operator acted in another block, and focus belongs there.
- **A polling block keeps its poll contract** (§ *A section that polls and takes actions*): it wraps no other block, and its poll fires nothing **except on the transition it exists to observe**. It listens through a hidden element inside the wrapper, synced like a row action.
- **A poll that announces an outcome** (check-now, archiver#485; the Viewport Capture card, #491) does it once per request. The URL carries what the page last rendered (`?command=…&shown=…`), and only that request on a new state toasts. A request spans the reaper's re-issue: capture's poll matches `reissue_of` one hop, so an answer to the new id still toasts. What answers an unchanged state is up to the block. Check-now returns a 204, with no swap and no trigger, because its re-render would fire a section refresh. The capture card re-renders silently, so *requested N min ago* and *attempt N of 3* keep moving. A changed state swaps the block in at that state, inert once terminal, and fires its one toast, plus check-now's section refresh. The block swaps on receipt, before the refresh it triggered lands, so no later tick can see the old state. The #220 rules still hold. The button is enabled after no answer, while the poll runs on, and it syncs `closest #watch-check:drop`, so a click still aborts a tick and a tick never beats it. One limit: a refresh fired by *another* block during an in-flight tick detaches it, and that tick's toast is lost. The re-rendered state still shows.
- **A poll that waits on the section's own state** (the Watcher toggle, archiver#604; the first report, #613's `?awaiting=report`, and a re-announcement's adoption, #618's `?awaiting=adoption`, which toast nothing) is a hidden element inside the section that targets the section, never the root's own `hx-trigger`, which also answers `watcherUpdated` and must always render. Its URL carries the state the page shows (`?pending=…`), so an unchanged one is a 204 and the first changed one is the section, without the poll if it is over. It fires no `watcherUpdated` (the swap is the refresh), but a landing toasts once from that answer, as any polled outcome does: the swap replaces the section's live region. A change that cleared the state without landing (a second toggle) toasts nothing. A tick waits while an editor in the section is open (an `hx-trigger` filter), as the swap would discard its unsaved input. It is bounded by a window, past which the section renders without it.
- **A block's own state rides its re-fetch URL**, so a sibling's event re-renders it as the operator left it (*Add a destination*'s `?add=1&spec=<id>`, archiver#654).
- **State a poll must not lose lives on a parent no swap replaces.** The Replication section holds `x-data="{ expanded: {} }"`, the open history rows. A polled row reads it on Alpine init and reopens itself, and htmx gives the toggle back its focus by id. A Show more page is not kept: the tick re-renders the first 10 (INFO_ITEM_DETAIL.md § 5).
- `hx-disinherit="*"` on a block root that declares its own `hx-target`/`hx-swap`, so they do not leak to the forms inside it. A polling block keeps its own section's `hx-sync` rules instead.

A save whose form targets an inline flash (so a 422/409 leaves the operator's input on screen) but whose success should replace the whole block answers 200 with `HX-Retarget: #<block>` + `HX-Reswap: outerHTML` - the swap style and target belong to the outcome, not the form.

`watcherUpdated` (§ *HTMX async partial pattern*) is the one-block form.

## JSON data island pattern

When an Alpine component needs server-rendered data at initialisation, place the data in a `<script type="application/json">` child element rather than embedding JSON inside the `x-data` attribute. Jinja2's `tojson` filter does **not** escape `"`, so JSON in a double-quoted attribute is silently truncated by the HTML parser; single-quoted attributes work but are fragile to copy. The data island avoids both problems:

```html
<div x-data="myComponent()">
  <script type="application/json">{{ my_data | tojson }}</script>
  ...
</div>
```

In `init()`, read it with:
```javascript
var el = this.$el.querySelector('script[type="application/json"]');
var data = el ? JSON.parse(el.textContent || "[]") : [];
```

Notes: `tojson` escapes `<` → `<`, so `</script>` inside JSON values cannot close the tag early. Browsers do not execute `<script type="application/json">`. Alpine and HTMX ignore it. Apply this pattern to any Alpine component that needs a non-trivial server-rendered data structure at startup.
