# InfoItem Detail - Identifiers Row

**The InfoItem Overview's Identifiers row (archiver#664): what it shows, add
and remove, and the list search that finds an item by one.** Needed only when
working on that row. [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) § Overview
names it; [PAGES.md](PAGES.md) keeps the inventory lines for its two routes.
The identifier contract (the catalog, `co_ulid`, the refusals) is
[IDENTIFIERS.md](IDENTIFIERS.md)'s; the tables are [SCHEMA.md](SCHEMA.md)'s.

## The row

`info_items/_identifiers_row.html` (`#ii-identifiers`, label
`#ii-identifiers-heading`), a full-width `.detail-grid` cell between
Organization and Tags. Its context is `_identifiers_row_context` (`item`,
`identifiers`, `identifier_types`), registered in
`tests/dashboard/test_partial_contracts.py`: the page and both swaps spread it.

- **Each identifier** is one `.identifier-list__item` of a `.identifier-list`, by
  type slug then value: the type's `display_name` (`.identifier-list__type`,
  semibold), the value verbatim in the shared `copyable` macro (`<code>` +
  Copy; a long value breaks anywhere), then either a
  `.tag-chip__remove` × whose `aria-label` names type and value, or, for an
  immutable type (`co_ulid`), the muted note "Locked: never removed once set".
  No disabled button: the note says why there is none. No identifiers is a
  muted "No identifiers".
- **Add**, the `.identifier-add` form: a `form-select--sm` of the whole catalog
  (`info_item_identifiers.all_types`, by slug, each option its `display_name`),
  then `.identifier-add__value`, the value input (`#ii-identifiers-value`) and
  **Add** as one group. Its 14rem basis wraps the group below the select once
  both no longer fit, rather than squeezing the input (320 px).
  `tests/browser/test_item_identifiers_row.py` pins the fit at 1280, 390 and
  320 px. With an empty catalog there is no form.

No edit gesture: the row is always editable, on an archived item too (archive
is watch-only), as the Tags row is.

## Add and remove

Both go through `src/core/services/info_item_identifiers.py`, the service the
API writes through, so every rule is the API's, the item-row lock included.
Nothing announces (identifiers ride no stream) and nothing toasts: the swap
shows the result.

- **POST `…/{id}/identifiers`** (form `type_slug`, `value`): the value is
  `free_text`'d, trimmed and NUL-free, as every dashboard text input is, so a
  pasted value's whitespace never reaches the pattern check. The API stores
  what it is sent; the dashboard trims first. A pair the item already holds
  changes nothing. 200 answers with the row (`hx-target="#ii-identifiers"`,
  `outerHTML`), the type just used still selected (`chosen_type`), focus back
  in the value input.
- **POST `…/{id}/identifiers/{identifier_id}/remove`** (× per mutable value):
  one already gone, or an id that is not a ULID (a stale tab), changes nothing.
  200 answers with the row, focus on its label: the × that was clicked is gone.

**A refusal is a 422** into `#ii-identifiers-error` (`hx-target-422`, the
HTMX.md inline-error pattern, `info_items/_identifiers_error.html`), so the
typed value stays on screen. Nothing is stored. Each names the type by its
display name:

| Refusal | Says |
|---|---|
| blank (or only NUL) | "No value given." |
| over 1024 characters | "Not added: longer than 1024 characters." |
| `unknown_identifier_type` (a forged slug; a NUL in it is dropped first, so it reads as unknown) | "Not added: unknown identifier type '…'." |
| `identifier_value_invalid` | "Not added: that is not a valid CO ULID. It must match …", the pattern |
| `identifier_taken` | "Not added: CO ULID … is held by another item." and **Open** *holder's name*, a link to it |
| `identifier_conflict` | "Not added: this item already holds CO ULID …, and a CO ULID takes one value per item." |
| `identifier_locked` (a forged remove) | "Not removed: a CO ULID is never removed once set. Deleting the item is the only way to free it." |

An unknown item is a 404.

## Finding an item by one

The Information Items list's **Search** (`q`, PAGES.md) also matches an
identifier value of any type, exactly: no substring, no case-folding, as the
API's lookup (`item_list.search_where`, a semi-join, so the list stays one row
per item). Paste a `co_ulid` into the box and its item is the hit; the
search's own trim drops the paste's whitespace.
