# Archiver Dashboard - Alpine.js Component Catalogue

**Every `Alpine.data` component the dashboard registers, its state, its methods,
and how templates wire it up.**

Where each component is used is in [PAGES.md](PAGES.md); the HTMX patterns they
sit alongside are in [HTMX.md](HTMX.md). The one-line summary table below is
the index into them; `docs/STYLE.md` carries the CSS classes they toggle.

> **AGENTS.md enforcement:** update this file in the same commit as any change
> to a JS module under `src/dashboard/static/`.
> The document-level scripts listed below are catalogued in [UI.md](UI.md)
> instead, so a change to one updates that file.

---

All components registered as `Alpine.data('name', factory)` in `main.js` before `Alpine.start()`. No inline `x-data="{ ... }"` blobs in templates.

`configureHtmx` empties `attributesToSettle`, or settle undoes `x-show` on id'd swapped elements (#358; why: SCREENS.md, HTMX mutations).

Five JS modules under `src/dashboard/static/` register **no** Alpine component
and are catalogued in [UI.md](UI.md) § Document-level scripts instead: `flash.js`,
`dark-mode.js`, `sidebar-drawer.js`, `htmx-errors.js`, and `stale-build.js`. They attach document-level listeners at
load and are wired only by their `<script>` tag in `base.html`.

## Catalogue index

| Component | File | Description |
|---|---|---|
| `sortableChips` | `main.js` | Chip strip for selector suggestions with client-side sort. Uses JSON data island: `x-data="sortableChips('frequency')"` with `<script type="application/json">{{ chips \| tojson }}</script>` inside. Optional `value` field on each chip overrides the dispatch payload. Clicking dispatches `chip-insert` window event; caller listens with `@chip-insert.window`. |
| `repFieldsForm` | `main.js` | The Replication section's Path fields and *Add a destination* blocks (archiver#307, #654): adds and removes whole Other-field rows, blanks an override, and fills the `info_item.name` suggestion, each as if typed, so the live readout re-slugs it. Usage: `x-data="repFieldsForm"` on `#ii-rep-fields` and `#ii-rep-spec-picker`. |
| `orgCombobox` | `main.js` | The InfoItem Organization row's type-ahead (archiver#306), reused by the register wizard (#471): an ARIA combobox over a server-rendered listbox. Keyboard model, `prefill`, `org-change` and invariants: [ORG_ROW.md](ORG_ROW.md). |
| `repSpecEditor` | `main.js` | JSON editor for RepSpec documents on the create form. |
| `apiKeyReveal` | `main.js` | One-time raw key display after API key creation. |
| `domainNotes` | `main.js` | Edit/view toggle for the notes row in the domain detail header panel (#176). Cancel resets the textarea to its `defaultValue`. |
| `editableField` | `main.js` | Row-level edit/view toggle for a single field, agnostic about the control it wraps (#181). The Watcher panel's editable rows, the InfoItem Name and Organization rows, and the Domain page's two Fetch policy rows (#647) use it. Cancel restores the server-rendered value through `$refs.field`. |
| `registerWizard` | `main.js` | 4-step registration wizard state: step navigation, field state synced from server-rendered values in `init()` (every `x-model` field must be synced there or validation re-renders wipe it - #53), rolling step-summary bar getters (`urlHostname`, `domainSummary`, `selectorSummary`), Case B source choice (`chooseSource`, `needsSourceChoice`, `sourceChoiceLabel`; #51), Organization (`orgSummary`, `onOrgChange`; #471). |
| `previewNameDispatch` | `main.js` | One-shot dispatcher: bubbles a `preview-name` event from a JSON data island inside the preview-result fragment. |
| `urlCheckDispatch` | `main.js` | One-shot dispatcher (#53): bubbles a `url-check` event (`{hostname, case, domain_known}`, plus `source_choice` and `candidates` in Case B, #51) from a JSON data island inside the `_url_check.html` fragment; feeds the wizard's rolling summary bar and Case B choice. |

---

## `apiKeyCreate`

Create-form toggle for the API Keys settings page.

**State:**
- `showForm: boolean` - whether the create-key panel is expanded.

**Usage:** `x-data="apiKeyCreate"` on the outer `<div class="entity-section">`. A `<button @click="showForm = !showForm">` in the header toggles the form. The form panel uses `x-show="showForm" x-cloak` to hide before Alpine initialises. After a full-page POST response, `showForm` resets to its initial `false` state automatically (form collapses; the new-key reveal panel appears instead).

## `apiKeyRow`

Inline edit/view toggle for a single API key table row.

**State:**
- `editing: boolean` - whether the row is in edit mode.

**Methods:**
- `cancelEdit()` - set `editing = false` without a server call, and reset the label input to its server-rendered value via `$refs.labelInput.defaultValue` so an abandoned edit is discarded rather than lingering in the hidden input.

**Usage:** `x-data="apiKeyRow"` on each `<tr id="key-row-{id}">`. View mode shows the label as text with Edit + Delete buttons. Edit mode reveals a label input (`x-ref="labelInput"`) and Save + Cancel buttons. Save uses HTMX `hx-patch` with `hx-include="#label-{id}"` to send the updated label; the server returns a fresh `_api_key_row.html` fragment that initialises with `editing: false`. Cancel calls `cancelEdit()`. Edit-mode elements carry `style="display:none;"` as an initial-state hint to prevent FOUC before Alpine runs.

## `domainNotes`

Edit/view toggle for the operator-notes row in the Domain detail header panel.

**State:**
- `editing: boolean` - whether the row shows the textarea instead of the read-only readout.

**Methods:**
- `cancelEdit()` - set `editing = false` without a server call, and reset the textarea to its server-rendered value via `$refs.notesBox.defaultValue` so an abandoned edit is discarded rather than lingering in the next Save.

**Usage:** `x-data="domainNotes"` on `#notes-section` in `domains/_notes_partial.html`. View mode (`x-show="!editing"`) renders the stored notes in a `.notes-readout` beside an Edit button; edit mode (`x-show="editing"`) reveals `<textarea x-ref="notesBox">` beside Cancel + Save. Save posts via HTMX (`hx-target="#notes-section" hx-swap="outerHTML"`), and the returned partial re-initialises with `editing: false` - so a saved edit lands back in view mode without any client-side bookkeeping. The edit form deliberately carries **no** inline `display:none` FOUC hint - unlike `apiKeyRow`, whose row has no no-JS edit path to lose. Hiding it inline would also hide it when Alpine never runs, stranding the `method`/`action` fallback; both halves rendering for a frame is the price of Save still working without JS, and the route answers a non-HTMX POST with a 303 rather than a bare fragment.

`defaultValue` is the right canonical source here, where `sourceSpecsCard` needs a JSON data island: notes have no validation-error re-render path, so the server-rendered value is always the stored one.

## `editableField`

Row-level edit/view toggle for a single editable field. The generalisation of
`domainNotes`: same `editing` flag and same discard-on-cancel, but with no
opinion about the control it wraps, so several fields on one panel can share it.

**State:**
- `editing: boolean` - whether the row shows the control instead of the read-only readout.

**Methods:**
- `cancelEdit()` - set `editing = false` without a server call and restore the server-rendered value through `$refs.field`. A `<select>` has no `defaultValue`, so it restores from the `selected` **attribute** - the server-rendered choice by definition, and unlike the `defaultSelected` property it is implemented in jsdom, so `tests/js/editable-field.test.js` can cover it. It assigns `selectedIndex` once rather than walking `option.selected`: that walk is order-dependent, and its last iteration deselecting an option asks the select for a reset that lands on index 0. Anything else falls back to `el.value = el.defaultValue`. A cadence select (`data-cadence-choice`, archiver#614) also restores its Other… field's text and visibility (`syncCadenceOther`).

**Usage:** `x-data="editableField"` on the `.field-row-group` wrapper in
`info_items/_cadence_editor.html`. View mode (`x-show="!editing"`) renders the
current cadence label in a `.field-row__readout` beside Edit; edit mode
(`x-show="editing"`) reveals `<select x-ref="field">` beside Cancel + Save. Save
posts over HTMX with `hx-swap="none"`, and the response's
`HX-Trigger: {"watcherUpdated":{}}` re-renders `#watcher-section` once - so a
saved edit lands back in view mode because the whole panel is replaced, not
because the component reset itself.

Unlike `domainNotes`, the edit half **does** carry the inline `display:none`
FOUC hint - the `apiKeyRow` trade. There is no no-JS save path to strand:
`watch-cadence` answers with a bare fragment rather than a 303, and the form
only ever posted over HTMX.

The Domain page's Fetch policy rows (`domains/_policy_partial.html`, #647) take
the other trade, `domainNotes`'s: no inline `display:none`, because
`fetch-policy` answers a non-HTMX POST with a 303 and each row's form keeps its
`method`/`action` fallback. Each row is its own component, so each Cancel
restores only its own field; Save swaps `#policy-section` whole.

## `apiKeyReveal`

Reveal-once panel for a newly created API key.

**State:**
- `copied: boolean` - clipboard copy feedback.

**Methods:**
- `copy()` - write the text of `x-ref="key"` to the clipboard, set `copied = true` for 2 s.

**Usage:** `x-data="apiKeyReveal"` on the reveal section returned by `POST /dashboard/settings/api-keys`, holding `<code x-ref="key">{{ new_raw_key }}</code>`. The key is server-rendered text (autoescaped), so it shows without JS and Copy reads exactly what is shown. Never quote it into an Alpine expression: `x-init="rawKey = {{ new_raw_key | tojson }}"` ended the attribute at `tojson`'s opening double quote, so the box rendered empty from #37 until the fix (`tests/js/api-key-reveal.test.js`). It is not stored client-side beyond the DOM lifetime.

## `infoItemWizard`

3-step create form for Information Items, on `info_items/new.html`. Interactive
registration goes through `/dashboard/register` instead; this template is reached
only as the 422 re-render of the legacy `POST /dashboard/info-items/new`.

**State:**
- `step: number` - current step (1 = Basics, 2 = Source, 3 = Review).
- `name: string`, `description: string`, `owner: string` - form field values.
- `repFieldsRaw: string` - raw JSON string for `rep_fields`, written by a nested `jsonFieldEditor`.
- `initialUrl: string` - URL for the optional initial InfoSource.
- `initialSourceSpecsRaw: string` - raw JSON array string for `initial_source_specs`, bound via `x-model="initialSourceSpecsRaw"` on the step-2 textarea rather than a `jsonFieldEditor` (arrays are not objects). That textarea also carries `name="initial_source_specs"`, so the form POST captures it without a hidden input.

**Methods:**
- `nextStep()` - advance a step; step 1 guards that `name` is non-empty.
- `prepareSubmit()` - form-submit hook; a no-op, since editors write into root props on blur and `initialSourceSpecsRaw` stays in sync via `x-model`.

**Usage:** `x-data="infoItemWizard"` on the outer `<div>`. Step 2 shows the
`initial_url` text input and the `initial_source_specs` JSON array textarea.

## `sourceSpecEditor`

Registered in `main.js` but bound by no template: the InfoSource new/edit forms
use a plain `<textarea name="source_specs">` with inline error display, and the
detail-page editor is `sourceSpecsCard`. Slated for removal - archiver#135.

## `jsonFieldEditor`

Textarea-based JSON object editor with format-on-blur and inline validation.

**Parameters (factory args):**
- `rootProp: string` - name of a property on `$root` to write the formatted JSON string into on each valid blur.
- `_errorKey: string` - reserved for API symmetry; error state is component-local.

**State:**
- `raw: string` - raw textarea value.
- `hasError: boolean` - true when the current value is not a valid JSON object.
- `errorMsg: string` - human-readable parse error.

**Methods:**
- `formatAndValidate()` - called on `@blur`. Parses `raw`, pretty-prints valid objects, writes into `$root[rootProp]`, sets `hasError`/`errorMsg`.

**Usage:** `x-data="jsonFieldEditor('repFieldsRaw', 'rep_fields_error')"` on a wrapper element containing the `<textarea x-model="raw" @blur="formatAndValidate()">`.

---
## `repSpecEditor`

Single-field document editor with client-side JSON parse validation on blur.

**Parameters (factory args):**
- `initialValue: string` - initial document JSON string (pass `{{ document_raw | tojson }}`).
- `initialProvider: string` - initially selected provider (pass `{{ (selected_provider or "") | tojson }}`).

**State:** `provider: string`, `raw: string`, `hasError: boolean`, `errorMsg: string`.

**Methods:** `validate()` - called on `@blur`; attempts `JSON.parse(raw)`, sets `hasError`/`errorMsg`.

**Usage:** `x-data='repSpecEditor({{ document_raw | tojson }}, {{ (selected_provider or "") | tojson }})'` on the create form wrapper, passing server-rendered initial values so Alpine's `x-model` initialises correctly on re-render. Provider `<select x-model="provider">` drives `provider` state for optional template reactions.

## `sortableChips`

Chip strip for selector suggestions with client-side re-sort. Used by the registration wizard (`register/_spec_suggestions.html`) only: the InfoSource Source Specification card borrows its JSON data island pattern but renders no chips, and the InfoItem screen's rep-field chips retired with archiver#307.

**Chip markup** (#484): each chip is `.btn .btn--secondary .btn--sm .selector-chip`, holding a `.selector-chip__label` that wraps and a `.selector-chip__count` (`×N`) that doesn't, so a long xpath never widens the page ([STYLE.md](STYLE.md)).

Uses the **JSON data island** pattern: chip data is placed in a `<script type="application/json">` child element so JSON never appears inside an HTML attribute (which would require escaping `"` and is fragile). `init()` reads and parses the script element on startup.

**Parameters (factory args):**
- `defaultSort: string` - initial sort mode: `'frequency'` (default), `'asc'`, or `'desc'`.

**State:** `sort: string`, `chips: Array<{label, frequency, value?}>` (reactive, re-sorted on sort change).

**Chip shape:** `{label: string, frequency: number, value?: string}`. The optional `value` field is the dispatch payload when it differs from the display `label` (e.g. a full spec JSON array string vs a human-readable `"algorithm: selector"` label).

**Methods:**
- `setSort(mode)` - sets `sort` and re-sorts `chips` in place.
- `insertChip(label, value?)` - dispatches a `chip-insert` `CustomEvent` on `window` with `{ detail: { label: value ?? label } }`. Parent scopes listen via `@chip-insert.window`.
- `init()` - parses chip data from `<script type="application/json">` inside `$el`; falls back to reading `[data-label]`/`[data-frequency]` DOM attributes.

**Sort controls:** Three pill buttons - `[Frequency ▾]`, `[A → Z]`, `[Z → A]`. Active button gets `.btn--active .btn--sm`; others get `.btn--secondary .btn--sm`. Sort is purely client-side; no server round-trip.

**Usage:** `register/_spec_suggestions.html` is the one binding: the island, the three sort pills, and a `<template x-for>` of chips calling `insertChip(chip.label, chip.value)`, inside a parent listening with `@chip-insert.window`.

JS tests in `tests/js/sortable-chips.test.js` (Vitest).

## `registerWizard`

Multi-step Information Item registration wizard. Manages step navigation and form state across the 4-step URL → Selector → Metadata → Review flow. Used on `GET /dashboard/register` (see PAGES.md § **Registration flow**).

**Factory args:**
- `initialStep: number` - starting step (1-4; defaults to `1`). The server passes a non-1 value on validation re-renders to re-open at the failing step.

**State:** `step: number`, `url: string`, `sourceSpecs: string`, `itemName: string`, `description: string`, `cadence: string` (the announced `watch_spec` interval, default `"1d"` - Archiver's own policy as of archiver#158, written locally at registration rather than forwarded to Watcher; editable afterwards from the InfoItem detail panel), `watchActive: boolean` (default `true`; "Watch for changes" - false: nothing is checked on a schedule), `checkHostname: string` / `checkDomainKnown: boolean|null` (last url-check result, fed by `urlCheckDispatch`; `null` = no check landed yet) *(#53)*, `caseB: boolean` / `candidates: {id: {specs, revisions}}` / `sourceChoice: string` (`""` none, `"new"` the opt-out, else an InfoSource ULID) / `prefilledSpecs: string` (the last pre-fill, so one never overwrites an edit) *(#51)*, `orgId: string` / `orgLabel: string` (the step-3 org as `orgCombobox` last reported it; `""` unlinked) *(#471)*.

**Getters:**
- `cadenceLabel` - returns the human-readable label for the selected cadence by reading the text of the matching `<option>` in `$refs.cadenceInput` (no hardcoded map; the server-rendered options are the single source). Shown in the Step 4 review row.
- `watchActiveLabel` - returns "Watched" / "Not watched" for the Step 4 review row.
- `urlHostname` *(#53)* - hostname parsed client-side from `url` via `new URL()`; `""` when the URL doesn't parse.
- `domainSummary` *(#53)* - `"known domain"` / `"new domain"` when the last url-check result matches the *current* `urlHostname` (guards against stale checks after the user edits the URL), else `""`.
- `needsSourceChoice` *(#51)* - Case B with nothing chosen; disables step 1's Next (the server refuses an unchosen submit too).
- `orgSummary` *(#471)* - `orgLabel`, or "Not linked": the Organization chip and step-4 row.
- `sourceChoiceLabel` *(#51)* - the step-4 Information Source row: "Reuse the existing source (N earlier revisions will appear)" or "A new source".
- `selectorSummary` *(#53)* - compact human summary of the `sourceSpecs` JSON: `css: .rule-title` (single spec), `full_page` (no selector), `2 specs (css + full_page)` (multiple). Falls back to the raw text truncated to 80 chars + `…` while the JSON doesn't parse (operator mid-edit). Used by the summary bar and the Step 4 review Selector row (where `:title="sourceSpecs"` keeps the full JSON inspectable as a tooltip).

**Methods:**
- `init()` - copies **all** server-rendered field values into Alpine state via `$refs`: `urlInput` → `url`, `sourceSpecsInput` → `sourceSpecs`, `nameInput` → `itemName`, `descriptionInput` → `description`, `cadenceInput` → `cadence`, `watchActiveInput.checked` → `watchActive`. **Every `x-model`-bound field must be synced here** - `x-model` is data-authoritative at bind time, so any unsynced server-rendered value is wiped to `""` on validation-error re-renders (#53 regression; pinned by `tests/js/register-wizard-alpine.test.js` against the real Alpine build).
- `onUrlCheck(detail)` *(#53)* - stores a bubbled url-check result (`{hostname, case, domain_known}`) into `checkHostname` / `checkDomainKnown`. On every check it also resets `caseB` / `candidates` / `sourceChoice`, so leaving Case B drops a stale choice; in Case B it stores `candidates` and applies the pre-selected `source_choice` through `chooseSource` *(#51)*. When the payload has `org_default` (only the url-check's, never a re-render's), it dispatches it on `window` as `org-prefill` for `orgCombobox.prefill` *(#471)*.
- `onOrgChange(detail)` *(#471)* - the combobox's `org-change`: sets `orgId` / `orgLabel`.
- `chooseSource(value)` *(#51)* - a Case B radio's `@change`. Sets `sourceChoice`, and for a reuse candidate copies its stored specs into `sourceSpecs` only while the textarea is empty or still holds the last pre-fill.
- `loadSuggestions()` - fires an HTMX GET to `/dashboard/register/suggest-specs?url=<encoded>`, targeting `#spec-suggestions-panel`. Called by the step-1 "Next" button.
- `prepareSubmit()` - no-op; `x-model` keeps the textarea in sync without a manual step.

**Events:**
- `@chip-insert.window` - receives chip inserts from `sortableChips` and writes the chip value into `sourceSpecs`. Wired on the root element.
- `@preview-name` - receives bubbled `preview-name` events from `previewNameDispatch` children. Pre-fills `itemName` if still blank: `if (!itemName.trim()) itemName = $event.detail.name`. Wired on the root element.
- `@url-check.window` *(#53)* - receives bubbled `url-check` events from `urlCheckDispatch` islands: `onUrlCheck($event.detail)`. Wired on the root element.
- `@org-change` *(#471)* - from the step-3 `orgCombobox`: `onOrgChange($event.detail)`. Wired on the root element.

**Usage:** `x-data="registerWizard({{ initial_step|default(1) }})"` on `register/index.html`'s `.entity-section`, with the listeners above on the same element and the `x-ref`s `init()` names on the fields.

JS tests: `tests/js/register-wizard.test.js` (unit, stub Alpine) and `tests/js/register-wizard-alpine.test.js` (init-sync regression against the real vendored Alpine).

## `urlCheckDispatch`

One-shot event dispatcher, identical in shape to `previewNameDispatch`: reads the url-check result from a JSON data island child element and fires a bubbling `url-check` custom event. Emitted by the `_url_check.html` HTMX partial (all non-error branches) so the wizard's rolling summary bar can show `known domain` / `new domain` beside the URL after step 1.

**Events dispatched:** `url-check` (bubbles) with payload `{ hostname: string, case: "A"|"B"|"new", domain_known: boolean }`, plus Case B's fields and, from the url-check route only, `org_default: {pm_org_id, label} | null` (#471).

**Usage:** the top of `_url_check.html`, outside `error`: `<div x-data="urlCheckDispatch">` holding `<script type="application/json">{{ island | tojson }}</script>`; `_card()` (`routes/register.py`) builds `island`.

## `previewNameDispatch`

One-shot event dispatcher that reads a suggested page title from a JSON data island child element and fires a bubbling `preview-name` custom event. Used inside the `_preview_result.html` HTMX partial so that a successful preview auto-fills the Name field on step 3.

Uses the **JSON data island** pattern (`sortableChips` above; the reason it exists is `docs/HTMX.md` § **JSON data island pattern**) - the title is placed in a `<script type="application/json">` child rather than an HTML attribute, avoiding double-quote escaping hazards from `tojson`.

**Events dispatched:** `preview-name` (bubbles) with payload `{ name: string }`.

**Usage:**
```html
{# Inside _preview_result.html, swapped into step 2 via HTMX #}
{% if suggested_name %}
<div x-data="previewNameDispatch">
  <script type="application/json">{{ suggested_name | tojson }}</script>
</div>
{% endif %}
```

The parent `registerWizard` root element catches the event:
```html
@preview-name="if (!itemName.trim()) itemName = $event.detail.name"
```

**Note:** `init()` fires synchronously during Alpine component initialisation (triggered by the MutationObserver on HTMX swap). The event bubbles up the live DOM tree to the `registerWizard` listener. No listener is needed on `previewNameDispatch` itself.

## `repFieldsForm`

The Replication section's **Path fields** and **Add a destination** blocks on the InfoItem detail screen (archiver#307, #654). Replaced `repFieldsEditor` (chip keys merged into the JSON textarea, which now sits in an "Edit as JSON" `<details>`).

The form posts **parallel lists** - `field_key`, `field_type`, `field_value` - one entry per row, so a row is only ever added or removed whole: a stray input would shift every later value onto the wrong key. Rows carry `[data-field-row]`.

**Refs:** `otherRows` (where added rows go), `blankRow` (a `<template>` holding one empty row), `addButton`.

**Methods:**
- `addField()` - clones `blankRow` into `otherRows` and focuses the new row's name input.
- `removeField(button)` - removes the button's `[data-field-row]`, dispatches `fields-changed` on the form, and moves focus to `addButton` (the clicked button is gone).
- `clearField(button)` - blanks the `field_value` in the button's `[data-field-row]` (an override) and dispatches `input` on it, then focuses it. Blank means "not set", so Save drops the key; the row stays, so Cancel's `form.reset()` brings the value back.
- `useSuggestion(inputId, value)` - writes `value` into the input and dispatches `input` on it, then focuses it.

**Why the events.** The live readout re-slugs on `input` and `fields-changed` from the form. A change that is not typing raises neither, so each method raises one; otherwise the readout shows the slug of a row that is gone.

**Usage:** `info_items/_rep_fields.html` (each destination's group nests its own `x-data="{ editing }"` inside) and `info_items/_rep_spec_picker.html`; the first is the reference markup.

JS tests in `tests/js/rep-fields-form.test.js` (Vitest, real `main.js` + vendored Alpine).

---
