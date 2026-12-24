# archiver — Information Item identifiers (archiver#661)

Power Map's identifier pattern, ported (CannObserv/power-map `docs/IDENTIFIERS.md`): a catalog of
identifier types and any number of `(type, value)` pairs per InfoItem, so a new identifier needs a
catalog row, not an endpoint. Tables and the database rules: [SCHEMA.md](SCHEMA.md)
`identifier_types`, `info_item_identifiers`. Routes and SDK wrappers: [API.md](API.md).

- **The catalog.** `GET /identifier-types` (`read`) is the `Page` envelope, ordered by slug; read it
  rather than hardcoding slugs. Each type: `id, slug, entity_type, display_name, full_name,
  one_item_per_value, one_value_per_item, immutable, value_pattern`. Power Map's list is bare,
  carries `is_internal` and has an ETag; this one is paginated like every Archiver list, has no
  internal types (an item is reached by its own `info_item_id`) and no ETag. `POST
  /identifier-types` (`admin`) adds one; a taken slug is a 409. No route edits or deletes a type:
  one in use keeps the rules its rows were written under.
- **`co_ulid`** is seeded: the WordPress post's `ulid`. One item per value, one value per item,
  immutable, and `^[0-9A-HJKMNP-TV-Z]{26}$` (26 uppercase Crockford base32: WordPress refuses
  anything else, cannabis.observer-wordpress#1311). Power Map records the same ulid under its
  `*_cannabis_observer` types (`person_`, `org_`, `role_`, `role_assignment_`), so the cohort keeps
  one external id per WordPress post. The slug departs from that family's `<entity>_cannabis_observer`
  spelling because the design and its clients name it `co_ulid` (CannObserv/cli#1556).
- **Writes.** `POST /info-items` takes `identifiers: [{type_slug, value}]` (at most 32); `POST
  /info-items/{id}/identifiers` takes one (`create`). The POST answers **201** on a new row and
  **200** with the existing row when the item already holds that exact pair, so a re-run is
  harmless. `DELETE …/identifiers/{identifier_id}` (`create`) answers 204. Values are stored
  verbatim: never trimmed or case-folded.
- **The lookup.** `GET /info-items?identifier_type=co_ulid&identifier_value=…` (both or neither: one
  alone is a 422) answers with the holder, or an empty page; a repeatable type answers with every
  holder. It combines with `archived`. The value is not checked against the type's pattern: one off
  it matches nothing, an empty page rather than a 422. The register-once idiom is look up, then
  create on a miss.
- **Refusals**, with Power Map's codes in `errors[].code`:

| Code | Status | When | `data` |
|---|---|---|---|
| `unknown_identifier_type` | 422 | no type has the slug (also on the lookup, at `/identifier_type`) | |
| `identifier_value_invalid` | 422 | the value fails the type's `value_pattern` (a full match) | |
| `identifier_conflict` | 409; 422 within one create | a one-value type, and the item already holds (or the create lists) another value | `existing_value` |
| `identifier_taken` | 409 | a one-item type's value another item holds; also a race lost at the unique index | `holder_info_item_id` |
| `identifier_locked` | 409 | `DELETE` of an immutable type's value; deleting the item is the only way to free it | |

  A create's refusals name the entry, `/identifiers/<i>/…`, and create nothing.
  `DELETE /info-items/{id}` cascades the item's identifiers, so its `co_ulid` is free for a
  re-registration.
- **The dashboard** shows, adds and removes them on the item's Overview, and its list search finds an
  item by one: [IDENTIFIERS_ROW.md](IDENTIFIERS_ROW.md).
- **Not on the bus.** Identifiers are no announcement's business: no consumer reads one, and none
  of these writes emits.

## Created unwatched

`POST /info-items` takes `watch_active`, written before the item's first `info.registry`
announcement, so `false` reaches Watcher on that frame and Watcher never schedules the item: a
media item is preserved once, not watched (CannObserv/cli#1175). Omitted, the column stays `null`
("no opinion yet"), which Watcher reads as active on a new item. The register wizard has always set
it at create; afterwards, `PUT …/watch-active`. It can still be fetched: a
retrieval ([RETRIEVAL.md](RETRIEVAL.md)) and the dashboard's Check now both run on an unwatched item.
