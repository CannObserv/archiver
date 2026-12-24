# Archiver Dashboard - Domain Pages

**The Domains list and Domain detail screens, and the routes behind them.** Split out of
[PAGES.md](PAGES.md), the per-page inventory, when that file passed its context budget
(archiver#647); same living-doc rule: a change to a `domains/` template or a
`/dashboard/domains/` route updates this file in the same commit. Shared mechanics:
[UI.md](UI.md), [HTMX.md](HTMX.md). What suspension and the policy fields do on the wire:
[DOMAINS.md](DOMAINS.md).

**GET `/dashboard/domains/`** - paginated list (#645). Columns: Domain (sorts, `sort=name&dir=asc|desc`: [HTMX.md](HTMX.md) § *A column that sorts*), Sources, Items (= the detail's **Information Items (n)**), Status. Live filters (§ *A list that filters itself*): `q`, a name substring or a pasted URL's host; `status=active|paused|archived` as the badge reads ("paused" is `is_active = false`, #647; legacy `status=inactive` and `is_active=` honoured). No match: "No domains match." plus Clear, which keeps the sort.

**GET `/dashboard/domains/{name}`** - detail. `.entity-card` header (SCREENS.md § **Header**, `#domain-heading`, #82): eyebrow "Domain", the plain name (no Copy, #647), `open_button` on `https://{name}` - `Domain` stores a hostname, not a URL (#176). Then `#domain-status` (`domains/_status_partial.html`, #647): a `.detail-grid` of Status and created_at UTC, plus, when the host is paused or archived, a muted line reading "Suspended: no item on this host is checked or retrieved."
- **Status** is a badge - `active`, `paused` (`is_active = false`) or `archived`, which wears `paused` as well when both hold, so Restore's outcome shows before the click - and one control beside it. An unarchived host gets **Pause** or **Resume** (`.btn--secondary btn--sm`, HTMX on `#domain-status`). Pause carries a static `hx-confirm` naming the items whose announced `active` moves: "Pause {name}? Its N watched items stop being checked. Nothing on it is retrieved until it resumes." ("It has no watched items." at 0), counted by `count_items_following_host`, so an item unwatched or archived on its own, or whose source is not extracted, is not counted. Resume asks nothing. An archived host gets **Restore** alone: recovery, not destruction, so it sits here rather than in the danger zone (#82).
- **Notes row**, inside the panel: read-only with an inline Edit toggle (`domainNotes`, COMPONENTS.md).
- **Fetch policy** (`domains/_policy_partial.html`, `#policy-section`, archiver#360): two `editableField` rows, a readout beside Edit flipping to the control beside Cancel + Save (#647); Cancel and Escape restore the value and focus Edit. **Minimum interval** (seconds, exact: `_seconds_text`; a number input) carries the hint "Least time between requests to this host." plus "Published on `content.fetch-policy`." where the #366 flag is set (production since F1), else "Stored only: this process doesn't publish it (#366)." **Default cadence** (its label, else `format_interval`'s "~13 hr", or "None (no domain default)"; the shared cadence control: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md) § `watch-cadence`) carries "How often this host's items are checked when they set no cadence of their own." Each row posts only its own field.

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

**POST `/dashboard/domains/{name}/archive`** - sets `archived_at` through `update_domain`, which announces the host's items `active=false` (archiver#360). Redirects 303 to detail. Triggered from the danger-zone Archive button.

**POST `/dashboard/domains/{name}/restore`** - clears `archived_at` through `update_domain`, which re-announces the host's items unless the domain is also paused. Redirects 303 to detail. Triggered from the header Restore button.

Templates: `domains/list.html`, `domains/detail.html`, `domains/_status_partial.html`, `domains/_notes_partial.html`, `domains/_policy_partial.html`.
