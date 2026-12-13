# Archiver Dashboard - Page Inventory

**What each dashboard screen renders, and the routes behind it.**

Shared mechanics live in [UI.md](UI.md) - the URL map, the proxy-header auth
gate; the HTMX swap patterns (flash messages, `hx-target-422`) are [HTMX.md](HTMX.md);
[SCREENS.md](SCREENS.md) holds the detail-screen conventions this
file refers to by name. Alpine components are
catalogued in [COMPONENTS.md](COMPONENTS.md).

Every route below is auth-gated, and every write route is also same-origin
checked; see UI.md § Authentication. The entries do not repeat either, nor the
transaction rule (UI.md § No transaction across an outbound wait).

Every page shares `base.html`'s topbar. Its Sign out posts to `/__exe.dev/logout`
with `hx-boost="false"`, because the proxy answers that path itself
([HTMX.md](HTMX.md) § Boosted navigation). Under 640 px the sidebar is a drawer
([UI.md](UI.md) § `sidebar-drawer.js`). Its assets carry the build, and its `<meta name="archiver-build">` names it, so a boosted click across a deploy loads whole (UI.md § Static assets, § `stale-build.js`).

> **AGENTS.md enforcement:** update this file in the same commit as any Jinja2
> template change or new/changed dashboard route.

---

## Home (`/dashboard/`)

**GET `/dashboard/`** - summary dashboard, top to bottom: header (`<h1>`, Register Information Item `btn--primary` in its action slot; no Browse link or Domains table, archiver#627), health row, four count tiles in nav order, each linking to its list page. Recent Activity: last 10 SourceRevisions by `captured_at desc, source_revision_id desc` (archiver#149); columns Item (bound InfoItem or `-`), Source (URL), Revision (truncated fingerprint), Observed (`%Y-%m-%d %H:%M`); the first three link to detail.

**The health row** - the badges behind **GET `/dashboard/health`**,
**`/dashboard/health/redis`**, **`/dashboard/health/outbox`**,
**`/dashboard/health/consumers`** and **`/dashboard/health/registry`**, each its own
`hx-trigger="load"` partial - is
[docs/HEALTH_ROW.md](HEALTH_ROW.md): what each badge reports, its state ladder,
and why the lag probe is bounded where it is. Needed only when working on that
row; this entry stays the inventory line for its routes.

**GET `/dashboard/registry-audit`** (`registry_audit.html`, archiver#164) - the page the
Registry badge links to: every stored document the current schemas reject, one row per
document - kind (a source spec carries its list index), the row's id linked to its detail
page, the validator's messages, and the remedy (`src/dashboard/stored_documents.py`; an
assigned RepSpec's is "clone it", #83; a domain cadence links to the Domains list, its id
being the row's ULID). Every swept kind must be mapped there (guard test). Empty state "Every stored document validates."
The same sweep the badge runs, once per load.

**GET `/dashboard/bus-triage`** (`bus_triage/index.html` + `_outbox_section.html` /
`_dlq_section.html`, archiver#271) - the page the Outbox and Consumers badges link to in
every state: one section for dead-lettered outbox rows, one per
`TRIAGE_DLQS` queue. Section partials **GET `/dashboard/bus-triage/outbox`** and
**`/dashboard/bus-triage/dlq/{dlq}`**; row actions **POST `.../outbox/{row_id}/rearm`**,
**`.../outbox/{row_id}/discard`**, **`.../dlq/{dlq}/{entry_id}/reprocess`** and
**`.../dlq/{dlq}/{entry_id}/discard`**. What each section renders, its states, the flash
per outcome and the audit line: [BUS_TRIAGE.md](BUS_TRIAGE.md).

**Stored-document notice** (`stored_document_notice` macro, `#stored-document-notice`,
archiver#164) - an `.alert--warning` at the top of the InfoSource, InfoItem and RepSpec
detail pages when a document stored on that row fails its current schema: kind, messages,
remedy. It judges only that row, never a sweep. Page-level and rendered on load, so an
in-place save that fixes the document clears it on the next reload, not in the swap.

## Domain pages (`/dashboard/domains/`)

**GET `/dashboard/domains/`** - paginated list (#645). Columns: Domain (sorts, `sort=name&dir=asc|desc`: [HTMX.md](HTMX.md) § *A column that sorts*), Sources, Items (= the detail's **Information Items (n)**), Status. Live filters (§ *A list that filters itself*): `q`, a name substring or a pasted URL's host; `status=active|paused|archived` as the badge reads ("paused" is `is_active = false`, #647; legacy `status=inactive` and `is_active=` honoured). No match: "No domains match." plus Clear, which keeps the sort.

**GET `/dashboard/domains/{name}`** - detail. `.entity-card` header (SCREENS.md § **Header**, `#domain-heading`, #82): eyebrow "Domain", the plain name (no Copy, #647), `open_button` on `https://{name}` - `Domain` stores a hostname, not a URL (#176). Then `#domain-status` (`domains/_status_partial.html`, #647): a `.detail-grid` of Status and created_at UTC, plus, when the host is paused or archived, a muted line reading "Suspended: every item on this host is announced paused."
- **Status** is a badge - `active`, `paused` (`is_active = false`) or `archived`, which wears `paused` as well when both hold, so Restore's outcome shows before the click - and one control beside it. An unarchived host gets **Pause** or **Resume** (`.btn--secondary btn--sm`, HTMX on `#domain-status`). Pause carries a static `hx-confirm` naming the items whose announced `active` moves: "Pause {name}? Its N watched item(s) will be announced paused." ("No watched items…" at 0), counted by `count_items_following_host`, so an item paused or archived on its own is not counted. Resume asks nothing. An archived host gets **Restore** alone: recovery, not destruction, so it sits here rather than in the danger zone (#82).
- **Notes row**, inside the panel: read-only with an inline Edit toggle (`domainNotes`, COMPONENTS.md).
- **Fetch policy** (`domains/_policy_partial.html`, `#policy-section`, archiver#360): two `editableField` rows, a readout beside Edit flipping to the control beside Cancel + Save (#647); Cancel and Escape restore the value and focus Edit. **Minimum interval** (seconds, exact: `_seconds_text`; a number input) carries the hint "Least time between requests to this host." plus "Published on `content.fetch-policy`." where the #366 flag is set (production since F1), else "Stored only: this process doesn't publish it (#366)." **Default cadence** (its label, the stored interval, or "None (no domain default)"; the shared cadence control: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md) § `watch-cadence`) carries "How often this host's items are checked when they set no cadence of their own." Each row posts only its own field.

Below the card, in order:
- **Notification subscriptions (n)**: a table (Title, Status) of the domain-scoped rows, active or not, then an "Add a subscription for this domain" link (archiver#363, [NOTIFICATIONS.md](NOTIFICATIONS.md)).
- **Information Items**: bound to this domain's sources by an active `info_item_sources` row; `archived` badge, #361.
- **Information Sources**: source URLs carrying `open_button`.

Both Items and Sources count from a route `COUNT` in their headings (#82), both keep their own `limit+1` `has_more` probe, and they page independently on `limit`/`offset` and `item_limit`/`item_offset` (#176) - SCREENS.md §§ **Related-collection tables**, **Two paginated tables on one screen get two windows**. Each has two empty states: an overshot offset gives "No sources/items on this page" plus a link back to that table's first page, an empty collection "No Information Sources registered for this domain yet" / "No Information Items bound to this domain yet". **Archive** is a `.danger-zone` block at the bottom, shown only while unarchived (`.btn--danger` + static confirm), and hidden entirely once archived. Archive and Restore stay full-page POST→303 by design - the *allowed variant* note under SCREENS.md § **HTMX mutations**. Pause/Resume swaps: its effect stays inside `#domain-status`.

**POST `/dashboard/domains/{name}/active`** - form field `active=false|true`: pause or resume, writing `is_active` through `update_domain`, which announces on `info.registry` the host's items whose resolved `active` moves (archiver#360, #647).
- **Refused, writing nothing:** an archived host ("restore it first": the archive suspends it either way), or any other `active` value.
- **HTMX:** swaps `#domain-status` with `swapped=True` (focus to `#domain-heading`) plus a `showFlash` toast, success or error.
- **Non-HTMX:** 303 to detail. A refusal is then silent.

**POST `/dashboard/domains/{name}/notes`** - saves notes. HTMX: swaps `#notes-section` with `domains/_notes_partial.html` in read-only mode, `swapped=True` (focus move) plus a `showFlash` toast. Non-HTMX: 303 to detail, so the form's no-JS fallback lands (SCREENS.md § **HTMX mutations**).

**POST `/dashboard/domains/{name}/fetch-policy`** - form fields `min_interval_seconds`, `default_interval` (`""` clears the cadence) and `default_interval_other`, parsed by `resolve_cadence`. Each row posts one field; a field absent from the post is left as stored (#647). It saves through `update_domain` (archiver#360).
- **Refused, writing nothing:** neither field posted, a non-number, a negative, `inf` or `nan`, or an interval outside the vocabulary that isn't the one already stored.
- **HTMX:** swaps `#policy-section` with `swapped=True` (focus to `#domain-policy-heading`) plus a `showFlash` toast, success or error.
- **Non-HTMX:** 303 to detail. A refusal is then silent.

**POST `/dashboard/domains/{name}/archive`** - sets `archived_at` through `update_domain`, which announces the host's items paused (archiver#360). Redirects 303 to detail. Triggered from the danger-zone Archive button.

**POST `/dashboard/domains/{name}/restore`** - clears `archived_at` through `update_domain`, which re-announces the host's items unless the domain is also paused. Redirects 303 to detail. Triggered from the header Restore button.

Templates: `domains/list.html`, `domains/detail.html`, `domains/_status_partial.html`, `domains/_notes_partial.html`, `domains/_policy_partial.html`.

## Registration flow (`/dashboard/register`)

4-step flow (#49): URL → Selector → Metadata → Review & Submit. Full spec:
`docs/plans/2026-06-04-dashboard-ux-redesign-design.md`. State lives in the
`registerWizard` component ([COMPONENTS.md](COMPONENTS.md)). Its routes:

**GET `/dashboard/register`** - renders the wizard (step 1: URL input).

**GET `/dashboard/register/url-check?url=`** - HTMX partial: domain badge +
Case A/B/C card for the URL; empty body when `url` is blank. Case B's card is
the reuse choice; with Power Map configured it also carries the host's org
suggestions out of band and the island's `org_default` (#471, [REGISTER.md](REGISTER.md)).

**GET `/dashboard/register/suggest-specs?url=`** - HTMX partial: top-5 selector
suggestions from the URL's domain, grouped by algorithm, selector and
`ignore_selectors` (#378), so a chip never carries another spec's exclusions.

Step 2 is one column (`.stack`, #484): chips (`.selector-chip`, wrapping), then
the editor, preview, Back/Next.

**POST `/dashboard/register/preview`** - HTMX partial: attempts a preview
extraction for `url` + `source_specs`, through the extractor Processor would
dispatch for the response's media type (#317). A spec that extractor refuses
(`css` on XML, `jsonpath` on HTML, an invalid `xpath`) renders as an error, one `path: message` line per validation error.
A non-2xx or unreachable target renders one line naming why, never "Retrieval successful." (#473). A
selector that matches nothing (zero chunks) renders "The selector matched nothing", not an empty
success (#356); `full_page` with no text keeps "No content extracted". Step 2's
help text names those limits: CSS for HTML pages, XPath for HTML pages, XML and
feeds, JSONPath for JSON only (#356), full-page for anything (on JSON: keys sorted, compacted), and that JSONPath and full-page
don't give the same text for a JSON string. It also names `extraction.ignore_selectors` (#378),
typed into the JSON: HTML only, never with JSONPath, and left out rather than `[]`. Step 2 has no field
of its own for it; a structured editor is #54's.

**POST `/dashboard/register`** - the submit. Form fields `url`, `source_specs`,
`name`, `description`, `cadence`, `watch_active`, `source_choice` (Case B: an
InfoSource ULID to reuse, or `new`; archiver#51), `pm_org_id` + `q` (the org and
its label, #471). Atomic create-source (or reuse and save its specs) →
create-item → bind → link, 303 to detail (`?org_link=` when Power Map left it
unlinked); 422 re-renders the wizard, and so does a 409 when the reused source
was bound since the check.

**The wizard's rolling step-summary bar, its Step 1 Case B choice and its Step 3
(Metadata) Organization and Watcher settings** - the chip anatomy, the reuse radios, the org default, the cadence
`<select>` and its vocabulary, and the watch-active checkbox - are
[docs/REGISTER.md](REGISTER.md), needed only
when working on that screen. The entries above stay the inventory line for
each route.

---

## Information Items (`/dashboard/info-items/`)

**GET `/dashboard/info-items/`** - paginated list with optional `name_contains` search. Filter panel: search input (flex-fill) + Search button (right-aligned via `margin-left:auto`). Columns: name (link to detail; `archived` badge, #361), Information Source (primary source URL linked to InfoSource detail; `-` if none), Observed (max `captured_at` of the primary source's revisions, `%Y-%m-%d %H:%M`; `-` if none).

**GET `/dashboard/info-items/new`** - 301 redirect to `/dashboard/register`.

**POST `/dashboard/info-items/new`** - legacy direct-create, still live. Form fields: `name`, `description`, `owner`, `rep_fields` (JSON), `initial_url` (string), `initial_source_specs` (JSON array). 303 to detail on success; 422 re-rendering `info_items/new.html` on validation error, including a `rep_fields` bag that is not Rep Fields v1 (archiver#302). With `initial_url` it binds through `bind_info_source`, so it emits `info_item_primary_changed` with a null `old_info_source_id` (archiver#390). Interactive registration goes through `/dashboard/register`.

**GET `/dashboard/info-items/{id}`** - the 5-section hub page
(`info_items/detail.html`). Its anatomy, partials, swap targets and **Action-route
contracts** (the shared Watcher-POST contract, the three routes retired with the
SDK, the always-200 always-flash replication outcome rule) are
[docs/INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) and [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md), needed only when working on
that screen. `?org_link=` (archiver#471) adds the register wizard's unlinked-org
toast: [ORG_ROW.md](ORG_ROW.md). The entries below stay the inventory line for each route.

**GET `/dashboard/info-items/{id}/watcher-section`** - the section 3 partial (its anatomy is in [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md)), same local render. Loaded on page init via `hx-trigger="load"` and re-fetched on the `watcherUpdated` body event. Health renders through the `watch_health` macro, and Last observed adds the age of the last 200 when it is more than 5 min older (archiver#371; one cycle stamps the two ~1-2 s apart). The section's `<h2>` is a plain heading (its Watcher deeplink retired with archiver#142). `?pending=<resume|pause>` is the toggle poll's (archiver#604): a 204 while that direction is still pending and inside its window, else the section, plus a one-off `success` toast when Watcher applied it. `?awaiting=report` (Watcher's first report, archiver#613) and `?awaiting=adoption` (a re-announcement it trails, no pending toggle, #618): a 204 until it lands or the window closes, else the section, untoasted. Neither renders while Check now polls: the swap would cost its toast.

**POST `/dashboard/info-items/{id}/toggle-watch-active`** - pauses or resumes by writing `info_items.watch_active` and announcing it (archiver#158); no SDK call. Form field `active` is the desired target state ("true" → resume, anything else → pause); the button submits the opposite of the current *applied* state, or before Watcher's first report the opposite of the *announced* one (archiver#613). Answers an empty 200 + `watcherUpdated` (archiver#479; the status strip and its `GET …/watcher-status` were removed). On an unannounceable item (no active source with specs) it writes nothing and flashes an error (archiver#167). Gating, applied-state lag, and the failure path: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/archive`**, **`…/restore`** - watch lifecycle (#361); 303 to detail. [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/watch-cadence`** - replaces `info_items.watch_spec` and announces it (archiver#158). Form fields `interval` and `interval_other` (Other…, archiver#614); empty means *delegate* (document keeps only `schema_version`, consumer applies its own default). Refused like `toggle-watch-active` on an unannounceable item (archiver#167). Replace-vs-merge reasoning and the vocabulary gate: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/check-now`**, **GET `…/watch-check`** - check-now (archiver#370): the POST outboxes one `info.watch-check` command and answers `watcherUpdated` plus a "Check requested" toast, a click while one is pending a warning flash and no write, as is a click on a paused item, with the block's reason (archiver#603); the GET (`?command=&shown=`) is the header control's poll: 204 while unchanged, else the control, `watcherUpdated` and the outcome's one toast (#485). Both 404 while `ARCHIVER_WATCH_CHECK_ENABLED` is off. [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/temporal-profile`**, **`…/temporal-profile/delete`** - save or delete the item's temporal profile through the API's service (archiver#365); answer with the section and `watcherUpdated`, a refusal as a flash. [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/swap-primary-source`** - inline primary-source swap: creates a new InfoSource (form fields: `url`, `source_specs` JSON array), then runs `swap_primary_source`, the core tool behind `PUT /api/v1/info-items/{id}/primary-source` (archiver#45). It deactivates the old active binding, binds the new source, emits `info_item_primary_changed` and announces the whole swap as one `info.registry` frame. 204 + `HX-Redirect` to detail on success; 422 with a `<div id="swap-error">` fragment on validation error. Template: `info_items/_swap_primary.html`.

**POST `/dashboard/info-items/{id}/swap-primary-by-id`** - the same swap (`swap_primary_source`) for an existing InfoSource (form field: `info_source_id` ULID). Deactivates the old binding, binds the new source, emits `info_item_primary_changed`, announces once. 204 + `HX-Redirect`; the current primary is a 204 that writes nothing, and an earlier primary of this item starts a new tenure (a new binding row, archiver#392). A ULID validation error returns 422 with a `<div id="swap-by-id-error">` fragment.

**POST `/dashboard/info-items/{id}/bind-source`** - binds an existing InfoSource (form field: `info_source_id`). Emits `info_item_primary_changed`, naming the item's latest closed tenure as `old_info_source_id` (archiver#390), and announces. 303 to detail; 409 if an active binding already exists. Not linked from the dashboard UI - interactive use goes through swap-primary-by-id.

**DELETE `/dashboard/info-items/{id}/info-sources/{source_id}`** - HTMX delete (form POST + route handler); sets `deactivated_at = now()`. Response triggers an HTMX redirect to detail.

**GET `/dashboard/info-items/{id}/rep-spec-picker`** - the *Add a spec* picker (`#ii-rep-spec-picker`), re-fetched on a sibling's `replicationChanged`; `no-store`, never moves focus (archiver#308). Readiness and path read the linked Power Map org (archiver#304).

**POST `/dashboard/info-items/{id}/rep-spec-picker/assign`** - assigns a RepSpec (`rep_spec_id`) through `assign_rep_spec`; answers with the picker. Success fires `replicationChanged` + a toast and prompts to replicate; a refusal is a 200 naming the reason in `#picker-refusal` (archiver#301, #312, #334). Replaced the full-page `POST …/assign-rep-spec` (archiver#308). Contract: [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) section 5.

**DELETE `/dashboard/info-items/{id}/rep-spec-assignments/{aid}`** - HTMX delete; sets `deactivated_at = now()`, idempotent (skipped if already deactivated). Returns the re-rendered `info_items/_rep_spec_assignments.html` fragment (targets `#ii-rep-spec-assignments`), which updates the table/empty-state and moves focus to the section heading. Fires `HX-Trigger` `replicationChanged` (`{"source": "assignments"}`): the Fields block's rows come from the active assignments (archiver#307).

**POST `/dashboard/info-items/{id}/rep-spec-assignments/{aid}/replicate`** - issues one replication occasion for this assignment against the InfoItem's latest SourceRevision (archiver#171). Returns the re-rendered `info_items/_rep_spec_assignments.html` fragment (targets `#ii-rep-spec-assignments`) and moves focus to the section heading - the swap destroys the clicked button, exactly as the Deactivate beside it does. Double guard: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md). Both buttons `hx-sync` on the section so its poll yields to them (archiver#220, [HTMX.md](HTMX.md) § *A section that polls and takes actions*). Fires no `replicationChanged`: an occasion changes nothing a sibling block renders, and the Fields block's re-fetch would discard unsaved input there (archiver#307).

**GET `/dashboard/info-items/{id}/rep-fields`** - the Fields block (`#ii-rep-fields`), re-fetched on a sibling's `replicationChanged`; `no-store`, never moves focus (archiver#307). `selected_spec` adds an unassigned spec's keys; `focus=true` (the picker's Select) focuses the first one it needs (archiver#308). A linked Power Map org's keys render read-only as *from Power Map* (archiver#304).

**GET `/dashboard/info-items/{id}/rep-fields/readout`** - the Fields block's live readout: unsaved `field_*` lists (and `selected_spec`) in, each row's status cell out of band. Writes and fires nothing (archiver#307).

**PATCH `/dashboard/info-items/{id}/rep-fields`** - saves `rep_fields` through `set_rep_fields`, from the Fields form's `field_key`/`field_value`/`field_type` lists or a `rep_fields` JSON string. 200 re-renders the block (`HX-Retarget`) and fires `replicationChanged`; 422 and 409 (paths as the picker's, #333) render `_move_flash.html` into `#rep-fields-flash` (#302, #307); a linked item's `org.title`/`org.acronym` is a 422 naming the org (archiver#304). A posted `selected_spec` keeps the picker's selection (archiver#308). Contract: [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) section 5.


**PUT `…/{id}/org`**, **GET `/dashboard/power-map/orgs`** - Organization row Link / Unlink and type-ahead (also the register wizard's, by `url`, #471): [ORG_ROW.md](ORG_ROW.md) (archiver#306).

**POST `…/{id}/tags`**, **`…/{id}/tags/remove`** - Tags row add (comma-separated) and remove: [TAGS_ROW.md](TAGS_ROW.md) (archiver#362).

**PUT `…/{id}/name`** - rename in place in the Overview's Name row; answers the row, the `<h1>` out of band and the page's `<title>` (suffix from `_title_suffix.html`, as `base.html`'s): [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md) (archiver#474).

## Notifications (`/dashboard/notifications/`)

The list grouped by scope, `GET`/`POST /new`, `GET`/`POST /{id}/edit` and `POST /{id}/delete` (archiver#363): full-page POST→303, a refusal re-renders with 422 and keeps what was typed. Templates `notifications/list.html`, `notifications/form.html`. Each content block has Jinja title and body fields (archiver#367).

**Notifier read** (archiver#368, #630): one `list_channels` per view, before any query. Scope tables: Title, [Domain|Item], Type (kind chip), Events, Channel (name over id), Status; an unlisted id is `badge--warning` "unknown channel". Then **Notifier channels** (`#notifier-channels`, linked from the form's id hint): base URL, key source (never the key), Name, Type, Channel id of every channel. Dormant or unavailable (`data-notifier-status`): a notice above the tables (`alert--error` with the reason when unavailable), Type "—", all tables render.

**POST `/preview`** - the live preview beside those fields: the form's `hx-post` panel (`load`, then `input`/`change` from the form, 500 ms delay, `hx-sync="this:replace"`) swaps `#notif-preview` (`outerHTML`) with `notifications/_preview.html`. Strict render against canned fixtures, no Notifier call, no DB; errors show in an `alert--error`. An Event select picks which event it previews. Two `<details>` beneath list the template variables and the default templates.

**GET `/log`** - the notification log (archiver#369 D6, #632), `notifications/log.html`, linked from the list: every `notification_dispatches` row, newest first. Columns: Recorded, Occurred (UTC: `created_at`, `occurred_at`), Item, Event (+ reminder), Subscription (or "deleted"), Mode, Status (attempts, dispatch id, reason), Notification (title, body in `<details>`). Filters `item_name` (name substring, any case), `event`, `mode`, `status` apply live into `#log-results` ([HTMX.md](HTMX.md)); `item` (a ULID) is URL-only, ANDed. An unknown value is ignored (no 422); filters ride pagination. The heading counts every match. Read only. Contract: [NOTIFICATIONS.md](NOTIFICATIONS.md#dispatch-on-events-archiver369).

**POST `/{id}/test-send`** - edit page only, a `.btn--secondary` with a static `hx-confirm` naming the channel id. One dispatch of the saved options; the outcome swaps into `#test-send-result` (`notifications/_test_send_result.html`, `role="status"`) and flashes at `success`, `warning` (delivery not succeeded) or `error` (refused, or no Notifier). Contract: [NOTIFICATIONS.md](NOTIFICATIONS.md), [NOTIFICATION_COMPOSER.md](NOTIFICATION_COMPOSER.md).

## Information Sources and Revisions (`/dashboard/info-sources/`, `/dashboard/source-revisions/`)

The list and detail screens and their routes: [SOURCE_PAGES.md](SOURCE_PAGES.md).

## Replication Specifications (`/dashboard/rep-specs/`)

The list, create form, detail screen and their routes:
[REP_SPEC_PAGES.md](REP_SPEC_PAGES.md).

## Settings - API Keys (`/dashboard/settings/api-keys`)

The list (Label, Prefix, Scope, Last Used), the create form's label and scope,
rename, delete, and what each scope reaches: [API_KEYS.md](API_KEYS.md).

## Error pages (no route of their own)

Rendered by the exception handlers in `src/dashboard/errors.py`, not by a route,
so they appear under no URL above - any `/dashboard` path can produce them.
Templates and the rendering contract: [UI.md](UI.md) § **Error pages** A boosted failure gets the standalone page, a partial the block (#586).
