# Register Screen - Wizard Anatomy

**The `/dashboard/register` wizard's summary bar, its Step 1 Case B choice and
its Step 3 controls, the Organization among them.**
Needed only when working on that screen; [PAGES.md](PAGES.md) § **Registration
flow** stays the inventory line for each route, and the component state lives in
`registerWizard` ([COMPONENTS.md](COMPONENTS.md)).

**Rolling step-summary bar**: `#wizard-summary` (`role="group"`,
`aria-label="Completed steps"`), rendered between the step-indicator badges and
the form, visible from step 2 on (`x-show="step>=2"`). Completed steps show as
clickable chips (`.btn.btn--secondary.btn--sm`) that jump back to their step -
same semantics as the step-4 Edit buttons:

- **URL chip** (step ≥ 2) - the entered URL (CSS-truncated at 20rem, full value
  in `title`) plus a parenthesised domain note: `(known domain: <host>)` /
  `(new domain: <host>)` when a url-check result has landed for the current
  hostname (`domainSummary`), else just `(<host>)` (`urlHostname`).
- **Selector chip** (step ≥ 3) - `selectorSummary`, also reused for the step-4
  review Selector row.
- **Name chip** (step ≥ 4) - `itemName`.
- **Organization chip** (step ≥ 4) - `orgSummary`: the chosen org's label or
  "Not linked"; also the step-4 review's Organization row.

**Refused fields** (archiver#600). A 4xx re-render shows one message,
`<p id="reg-<field>-error" role="alert">`. The boosted 422 swaps the whole page
and moves no focus, so the alert is what speaks. Placement:
`reg-url-error`, `reg-source-specs-error` and `reg-name-error` top their step;
`reg-source-choice-error` sits under the url-check card; `reg-org-error` sits
under the Organization label. The refused control names the error id in
`aria-describedby`, ahead of a hint id it always carries (Organization:
`reg-org-hint`). It is also `aria-invalid="true"` and takes its `--error` class.
Each of those is rendered only with the error, so nothing references a missing
id. On Case B, the `<fieldset>` names `reg-source-choice-error`. The marks are
server-rendered, so they clear on the next submit, not as the operator types.
A new wizard field follows the same convention.

**Step 1 - Case B: reuse the existing source** (archiver#51). The url-check card
(`_url_check.html`) is Case B when the URL has InfoSources and none is actively
bound. The new item **reuses one by default**: `source_revisions` hang off
`info_source_id`, so the source's revision history and fingerprint chain carry
over, and the item detail lists the earlier revisions at once. An unbound source
belongs to no other item, so editing its specs affects no one.

- **The choice** is a `source_choice` radio group in the card's `<fieldset>`:
  one radio per source (its `created_at`, a specs summary, "N earlier revisions
  will appear", a link to the source), then **Create a new source instead**
  (`value="new"`), which keeps the create path. With **one** source it is
  pre-selected. With **several**, none is, and step 1's Next stays disabled
  (`needsSourceChoice`) until the operator picks.
- **Stored specs the current schema rejects** (#164): the card runs
  `validate_source_spec` over each source and names the errors under it. A
  reused source's specs are saved through `update_info_source_specs`, which
  runs the same validator, so an unfixed stored spec reopens step 2 with the
  same `errors.source_specs` line an edited one gets. The browser can't call
  `/api/v1/tools/validate-source-spec`, which needs an API key.
- **A blank specs box is refused** (#696), through `src/dashboard/specs_field.py`
  like the source forms: a typed `[]` registers a not-extracted item, an empty
  box never does by accident.
- **Pre-fill**: choosing a source copies its stored specs into step 2's
  textarea (`chooseSource`), but only while the textarea is empty or still holds
  the last pre-fill. An edit, or specs a validation re-render brought back, are
  never overwritten. The opt-out leaves the specs as they are.
- **Review**: the step-4 **Information Source** row (`sourceChoiceLabel`) reads
  "Reuse the existing source (N earlier revisions will appear)" or "A new
  source".
- **The server re-derives the case** and doesn't trust the card. Every refusal
  at a valid URL re-renders the wizard with the card included server-side and
  the choice still checked, because htmx fetches the card only on the URL's
  `change` (an invalid URL has no card to show):
  - Case B with no `source_choice` is a 422 at step 1.
  - A `source_choice` naming a source not at this URL is a 422.
  - A source bound since the check is a **409** at step 1: the bind takes
    `require_unbound_source`, which locks the source, so two registrations
    can't both take it.
- **Side effects** (measured on 8001, archiver#51): reusing a source issues
  **no** `content.replicate` and **no** `content.persist`. Both are issued on a
  newly recorded revision, and binding records none. `source_revisions` is
  unique on `(info_source_id, content_fingerprint)`, so Watcher's first fetch of
  unchanged content records nothing, and a RepSpec assigned to the new item
  waits for a content change or the operator's **Replicate now**. Earlier
  revisions are never replicated on the new item's behalf.

**Step 3 - Organization** (archiver#471). Under Description, the Org row's
`orgCombobox` type-ahead ([ORG_ROW.md](ORG_ROW.md)), so the item is registered
already linked. Power Map not configured: the status line "Power Map not
configured: linking is unavailable." instead, and the item registers unlinked.

- **Default.** The url-check (`GET …/url-check`) lists the orgs linked on the
  URL's **exact** host (`domain_org_options`: no parent-domain inference, so
  `governor.wa.gov` never suggests `wa.gov`'s org), out of band into
  `#reg-org-results`. Exactly one org: its island's `org_default` pre-fills it;
  two or more: listed most-linked first, none chosen (Case B's rule); none: an
  empty field, and two characters search Power Map.
- **A changed URL** re-checks and re-defaults, but `prefill` overwrites only an
  empty field or the last default left unchanged; a choice the operator made or
  text they typed stays. A validation re-render's island carries no
  `org_default`: the choice it renders (`pm_org_id`, label in `q`) is the
  operator's, and a cleared default stays cleared.
- **Enter** in the field never submits the registration
  (`data-enter-submits="false"`); it chooses an active option or does nothing.
- **The submit re-derives it.** A blank `pm_org_id` registers unlinked with no
  Power Map call. Otherwise, after its validation reads, the submit commits
  (no transaction open across Power Map, #405), fetches with
  `fetch_linkable_org`, then writes create + bind + `apply_org_link` in one
  savepoint, both paths, so a refusal there undoes it all. Linked: `pm_org_id` set, the
  `pm_organizations` snapshot upserted, no `org.*` in the stored bag, and the
  journal's "Power Map org linked". An org Power Map lacks, or one with no
  name (`apply_org_snapshot`'s own refusal), re-opens step 3 with a **422** and nothing written. Power Map down or
  dormant registers the item **unlinked** and 303s to
  `…?org_link=unavailable|not-configured`: the detail page's warning toast
  says so ([ORG_ROW.md](ORG_ROW.md)). The `info.registry` frame carries no
  org, so linking here changes no bus contract.

**Step 3 (Metadata) - Watcher settings (advanced)**: a collapsed `<details>`
block exposes two controls.

A **Fetch cadence** `<select.form-select>` (`name="cadence"`,
`x-model="cadence"`, `x-ref="cadenceInput"`). Options and default are rendered
server-side from the shared cadence vocabulary (`src/dashboard/cadence.py`:
Every 15 minutes `15m` / Every 30 minutes `30m` / Hourly `1h` / Every 6 hours
`6h` / Daily `1d` (default) / Weekly `7d`, then **Other…**), injected as the
`cadence_labels` / `default_cadence` Jinja globals and rendered by the shared
`cadence_choice` macro (archiver#614): Other… shows a `cadence_other` text field.
On submit `resolve_cadence` parses the pair - a listed value, or Other… held to
the schema grammar, a one-minute floor and a 366-day ceiling ([INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md)
§ `watch-cadence`) - and the server writes `{"schema_version": 1, "interval":
<value>}` to `info_items.watch_spec`. A refusal re-renders step 3 with the reason
(`#reg-cadence-error`, the invalid control `aria-invalid`) and the `<details>`
opened, so it is seen. No field at all leaves the column default standing,
which spells "the consumer applies its own default" - the handler never
fabricates a cadence. That
column is what the `info.registry` announcement carries, and since archiver#142
the announcement is the only path to Watcher. The
selection is sticky across validation re-renders (`cadence_value` → `selected`
attribute; `cadence_other_value` → the field). Step 4 review shows the label via
`cadenceLabel`, or the typed interval for Other…; `init()` syncs `cadenceOther`
from the field, or `x-model` would wipe it (#53). The same vocabulary
backs `_format_cadence` on the InfoItem Watcher section, so recognised cadences
display with the same friendly labels in both places.

A **Watch for changes** checkbox (`<input type="checkbox"
id="reg-watch-active" name="watch_active" value="on"`, `x-model="watchActive"`,
`x-ref="watchActiveInput"`), checked by default. Checked → the server writes
`watch_active=True`; unchecked (the checkbox sends nothing) → `watch_active=False`,
so Watcher never schedules the item. Either way registering queues one
retrieval, unless the source's file is already kept or its specs are `[]` (archiver#714,
[RETRIEVAL.md](RETRIEVAL.md)); the help text says so. Both are written before the announcement, so the
item's very first `info.registry` frame carries the policy the operator chose.
The submit binds through `bind_info_source`, so a registration also stages one
`info_item_primary_changed` on `info.changes` with a null `old_info_source_id`
(archiver#390), in the same transaction.
Sticky across validation re-renders (`watch_active_value` → `checked` attribute,
defaulting to checked via `|default(true)`). Step 4 review shows "Watched" /
"Not watched" via `watchActiveLabel`.
