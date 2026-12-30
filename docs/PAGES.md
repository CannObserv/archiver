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

The list and detail screens and their routes: [DOMAIN_PAGES.md](DOMAIN_PAGES.md).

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
A document's `[full_page, raw_bytes]` is one chip (#714).

Step 2 is one column (`.stack`, #484): chips (`.selector-chip`, wrapping), then
the editor, preview, Back/Next.

**POST `/dashboard/register/preview`** - HTMX partial: attempts a preview
extraction for `url` + `source_specs`, through the extractor Processor would
dispatch for the response's media type (#317). A spec that extractor refuses
(`css` on XML, `jsonpath` on HTML, an invalid `xpath`) renders as an error, one `path: message` line per validation error.
A file `full_page` can't open (a PDF that needs a password) also points to `raw_bytes` alone (#714).
A non-2xx or unreachable target renders one line naming why, never "Retrieval successful." (#473). A
selector that matches nothing, or nothing with text (zero chunks), renders "The selector matched
no text", not an empty success (#356, #733); `full_page` with no text keeps "No content extracted" and suggests a
`raw_bytes` spec after it, or, when the list has one, says the file is compared by its digest
(#714). Only the first spec is previewed; the rest are validated first, `raw_bytes`'s place
included, so a list that saving would refuse for either is an error here. Step 2's
help text names those limits: CSS for HTML pages, XPath for HTML pages, XML and
feeds, JSONPath for JSON only (#356), full-page for anything (on JSON: keys sorted, compacted), `raw_bytes` after full-page for a document (#714), and that JSONPath and full-page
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

**GET `/dashboard/info-items/`** - paginated list (archiver#649).

- **Filters apply themselves** (HTMX.md § *A list that filters itself*):
  - **Search** (`q`) is a case-insensitive, literal (`%`/`_` escaped) substring of the title or the active source's URL. A pasted URL also matches in its canonical form. An identifier value (a pasted `co_ulid`) matches exactly (archiver#664, [IDENTIFIERS_ROW.md](IDENTIFIERS_ROW.md)). `name_contains` is the pre-#649 name, read when `q` is absent.
  - **Status** (`status=<key>`).
- **Columns**, each sortable (HTMX.md § *A column that sorts*; `sort=name|source|status|last_observed|last_changed`, `dir=asc|desc`):
  - **Name**, a link to the item's detail page.
  - **Information Source**: the active source's URL, linked to its detail page; `-` if none.
  - **Status**: a badge from INFO_ITEM_DETAIL.md § *The list's Status*. `archived` left the Name cell for it.
  - **Last Observed**: `watch_status.last_observed_at`, Watcher's last look.
  - **Last Changed**: the active source's latest `captured_at`. Until #649 this column was titled "Observed".
- **Sort order:** the default is Last Observed, newest first, with no params in the URL. Missing values sort last both ways, and ties break on `info_item_id`.
- **Times** are UTC `%Y-%m-%d %H:%M`, `-` when missing.
- **One query** (`src/dashboard/item_list.py`, over `src/core/services/item_status.py`'s joins): every join is to-one, so search, filter, sort and paging all happen in SQL.

**GET `/dashboard/info-items/new`** - 301 redirect to `/dashboard/register`.

**POST `/dashboard/info-items/new`** - legacy direct-create, still live. Form fields: `name`, `description`, `owner`, `rep_fields` (JSON), `initial_url` (string), `initial_source_specs` (JSON array; with a URL a blank box is refused and a typed `[]` binds a not-extracted source, archiver#696). 303 to detail on success; 422 re-rendering `info_items/new.html` on validation error, including a `rep_fields` bag that is not Rep Fields v1 (archiver#302). With `initial_url` it binds through `bind_info_source`, so it emits `info_item_primary_changed` with a null `old_info_source_id` (archiver#390). Interactive registration goes through `/dashboard/register`.

**GET `/dashboard/info-items/{id}`** - the 6-section hub page
(`info_items/detail.html`). Its anatomy, partials, swap targets and **Action-route
contracts** (the shared Watcher-POST contract, the three routes retired with the
SDK, the always-200 always-flash replication outcome rule) are
[docs/INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) and [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md), needed only when working on
that screen. `?org_link=` (archiver#471) adds the register wizard's unlinked-org
toast: [ORG_ROW.md](ORG_ROW.md). A media assignment's Destinations row, Path fields line and
picker entry, and the Media section (preservations, processing requests; no route of its own):
[MEDIA_PAGES.md](MEDIA_PAGES.md). The entries below stay the inventory line for each route.

**GET `/dashboard/info-items/{id}/watcher-section`** - the section 3 partial (its anatomy is in [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md)), same local render. Loaded on page init via `hx-trigger="load"` and re-fetched on the `watcherUpdated` body event. Health renders through the `watch_health` macro, and Last observed adds the age of the last 200 when it is more than 5 min older (archiver#371; one cycle stamps the two ~1-2 s apart). The section's `<h2>` is a plain heading (its Watcher deeplink retired with archiver#142). `?pending=<start|stop>` is the toggle poll's (archiver#604): a 204 while that direction is still pending and inside its window, else the section, plus a one-off `success` toast when Watcher applied it. `?awaiting=report` (Watcher's first report, archiver#613) and `?awaiting=adoption` (a re-announcement it trails, no pending toggle, #618): a 204 until it lands or the window closes, else the section, untoasted. Neither renders while Check now polls: the swap would cost its toast.

**POST `/dashboard/info-items/{id}/toggle-watch-active`** - starts or stops watching by writing `info_items.watch_active` and announcing it (archiver#158); no SDK call. Form field `active` is the desired target state ("true" → start, anything else → stop); the button submits the opposite of the current *applied* state, or before Watcher's first report the opposite of the *announced* one (archiver#613). Answers an empty 200 + `watcherUpdated` (archiver#479; the status strip and its `GET …/watcher-status` were removed). On an unannounceable item (no active source with specs) it writes nothing and flashes an error (archiver#167). Gating, applied-state lag, and the failure path: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/archive`**, **`…/restore`** - watch lifecycle (#361); 303 to detail. [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/watch-cadence`** - replaces `info_items.watch_spec` and announces it (archiver#158). Form fields `interval` and `interval_other` (Other…, archiver#614); empty means *delegate* (document keeps only `schema_version`, consumer applies its own default). Refused like `toggle-watch-active` on an unannounceable item (archiver#167). Replace-vs-merge reasoning and the vocabulary gate: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/check-now`**, **GET `…/watch-check`** - check-now (archiver#370): the POST outboxes one `info.watch-check` command and answers `watcherUpdated` plus a "Check requested" toast, a click while one is pending a warning flash and no write, as is one on an archived item or a suspended host, with the reason (archiver#714); the GET (`?command=&shown=`) is the header control's poll: 204 while unchanged, else the control, `watcherUpdated` and the outcome's one toast (#485). Both 404 while `ARCHIVER_WATCH_CHECK_ENABLED` is off. [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/temporal-profile`**, **`…/temporal-profile/delete`** - save or delete the item's temporal profile through the API's service (archiver#365); answer with the section and `watcherUpdated`, a refusal as a flash. [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**POST `/dashboard/info-items/{id}/swap-primary-source`** - inline primary-source swap: creates a new InfoSource (form fields: `url`, `source_specs` JSON array), then runs `swap_primary_source`, the core tool behind `PUT /api/v1/info-items/{id}/primary-source` (archiver#45). It deactivates the old active binding, binds the new source, emits `info_item_primary_changed` and announces the whole swap as one `info.registry` frame. 204 + `HX-Redirect` to detail on success; 422 with a `<div id="swap-error">` fragment on validation error. Template: `info_items/_swap_primary.html`.

**POST `/dashboard/info-items/{id}/swap-primary-by-id`** - the same swap (`swap_primary_source`) for an existing InfoSource (form field: `info_source_id` ULID). Deactivates the old binding, binds the new source, emits `info_item_primary_changed`, announces once. 204 + `HX-Redirect`; the current primary is a 204 that writes nothing, and an earlier primary of this item starts a new tenure (a new binding row, archiver#392). A ULID validation error returns 422 with a `<div id="swap-by-id-error">` fragment.

**POST `/dashboard/info-items/{id}/bind-source`** - binds an existing InfoSource (form field: `info_source_id`). Emits `info_item_primary_changed`, naming the item's latest closed tenure as `old_info_source_id` (archiver#390), and announces. 303 to detail; 409 if an active binding already exists. Not linked from the dashboard UI - interactive use goes through swap-primary-by-id.

**DELETE `/dashboard/info-items/{id}/info-sources/{source_id}`** - HTMX delete (form POST + route handler); sets `deactivated_at = now()`. Response triggers an HTMX redirect to detail.

**GET `/dashboard/info-items/{id}/rep-spec-picker`** - the *Add a destination* block (`#ii-rep-spec-picker`, archiver#308, #654): collapsed, `add=1` open, `spec=<id>` picked; `focus=1` (open, Cancel) moves focus. Re-fetched on a sibling's `replicationChanged` with its state in the URL; `no-store`. Readiness and path read the linked Power Map org (archiver#304).

**GET `/dashboard/info-items/{id}/rep-spec-picker/readout`** - the picked spec's live readout: `spec` and the unsaved `field_*` lists in, merged as Assign would; status cells, readiness and path out of band. Writes and fires nothing (archiver#654).

**POST `/dashboard/info-items/{id}/rep-spec-picker/assign`** - in one transaction, saves the picked spec's fields (merged by `field_scope`, through `set_rep_fields`), assigns `rep_spec_id` through `assign_rep_spec`, and with `replicate_now` issues a manual occasion (archiver#654). Success answers with the block collapsed, fires `replicationChanged` and toasts once for both; a fields 422/409 renders `_move_flash.html` into `#rf-add-flash`; an assign refusal is a 200 naming the reason in `#picker-refusal` and keeps none of the fields (archiver#301, #312, #334). Replaced the full-page `POST …/assign-rep-spec` (archiver#308). Contract: [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) section 5.

**DELETE `/dashboard/info-items/{id}/rep-spec-assignments/{aid}`** - HTMX delete; sets `deactivated_at = now()`, idempotent (skipped if already deactivated). Returns the re-rendered `info_items/_rep_spec_assignments.html` fragment (targets `#ii-rep-spec-assignments`), which updates the table/empty-state and moves focus to the section heading. Fires `HX-Trigger` `replicationChanged` (`{"source": "assignments"}`): the Path fields groups come from the active assignments (archiver#307).

**GET `/dashboard/info-items/{id}/rep-spec-assignments/{aid}/history`** - a destination's *Show more*: `before=<command_id>` pages earlier occasions (`HISTORY_PAGE`, keyed on the command), rows only (`_rep_history_rows.html`), ending in another Show more while older ones remain; `no-store`; a foreign `aid` is a 404 (archiver#654).

**POST `/dashboard/info-items/{id}/rep-spec-assignments/{aid}/replicate`** - issues one replication occasion for this assignment against the InfoItem's latest SourceRevision (archiver#171), recording `trigger='manual'` and the clicking operator as `requested_by` on every row it writes, a skip included (archiver#653). Returns the re-rendered `info_items/_rep_spec_assignments.html` fragment (targets `#ii-rep-spec-assignments`) and moves focus to the section heading - the swap destroys the clicked button, exactly as the Deactivate beside it does. Double guard: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md). Both buttons `hx-sync` on the section so its poll yields to them (archiver#220, [HTMX.md](HTMX.md) § *A section that polls and takes actions*). Fires no `replicationChanged`: an occasion changes nothing a sibling block renders, and the Path fields block's re-fetch would discard unsaved input there (archiver#307).

**GET `/dashboard/info-items/{id}/rep-fields`** - the Path fields block (`#ii-rep-fields`): one group per destination needing fields, then Advanced (archiver#307, #654). Re-fetched on a sibling's `replicationChanged`; `no-store`, never moves focus. A linked Power Map org's keys render read-only as *from Power Map* (archiver#304).

**GET `/dashboard/info-items/{id}/rep-fields/readout`** - one group's live readout: `group=<aid>` and its unsaved `field_*` lists in, merged as Save would; its status cells and path out of band. Writes and fires nothing (archiver#307, #654).

**PATCH `/dashboard/info-items/{id}/rep-fields`** - saves `rep_fields` through `set_rep_fields`, from a form's `field_key`/`field_value`/`field_type` lists, merged over the stored bag for the keys `field_scope` names (archiver#654), or a `rep_fields` JSON string, which replaces it. 200 re-renders the block (`HX-Retarget`) and fires `replicationChanged`; 422 and 409 (paths as the picker's, #333) render `_move_flash.html` into the posting form's flash (`flash_id`: `#rf-flash-<aid>`, else `#rep-fields-flash`; #302, #307); a linked item's `org.title`/`org.acronym` is a 422 naming the org (archiver#304). Contract: [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) section 5.


**PUT `…/{id}/org`**, **GET `/dashboard/power-map/orgs`** - Organization row Link / Unlink and type-ahead (also the register wizard's, by `url`, #471): [ORG_ROW.md](ORG_ROW.md) (archiver#306).

**POST `…/{id}/tags`**, **`…/{id}/tags/remove`** - Tags row add (comma-separated) and remove: [TAGS_ROW.md](TAGS_ROW.md) (archiver#362).

**POST `…/{id}/identifiers`**, **`…/{id}/identifiers/{identifier_id}/remove`** - Identifiers row add (a catalog type and a value) and remove (a mutable type's only): [IDENTIFIERS_ROW.md](IDENTIFIERS_ROW.md) (archiver#664).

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
