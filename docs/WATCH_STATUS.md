# archiver — Watch status and saved versions, over the API (archiver#745)

Whether a page is being checked, how that goes, and what versions of it are saved.
Routes and SDK wrappers: [API.md](API.md). All of it is `read`, and none of it asks Watcher
anything: it reads what Watcher last reported ([SCHEMA_BUS.md](SCHEMA_BUS.md), `WatchStatus`).

**One Status, two surfaces.** The API and the dashboard both read
`src/core/services/item_status.py`. Change a rule there, never in a route.
The rules in order: [INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) § *The list's Status*.

## `watch` on an item

Every route that returns an item returns `watch` with it. `watch_active` is what was asked for;
`watch` is how it's going.

| `status` | Meaning |
|---|---|
| `no_status` | not picked up yet: Watcher has never reported on it |
| `unchecked` | Watcher has it, and no check has finished |
| `ok` | the last check worked |
| `unhealthy` | the last check didn't: read `health`, `health_reason`, `health_status_code` |
| `not_watched` | switched off, or Watcher hasn't started it yet |
| `retrieval_failed` | not watched, and its last retrieval failed. Why: `GET …/retrievals` ([RETRIEVAL.md](RETRIEVAL.md)) |
| `not_watching` | nothing to fetch: no source, or one with `[]` specs |
| `host_paused`, `host_archived` | its host is suspended ([DOMAINS.md](DOMAINS.md)) |
| `archived` | the item is archived |

- **Only `ok` means healthy.** `health` and `health_reason` are Watcher's words and it can add
  more. A later release may add a `status` too, so treat one you don't know as "not ok".
- **`status` decides, not `health`.** On an item that isn't being checked, `health` and the times
  are from its last fetch, which can be old, so `not_watched` can sit beside `health: "ok"`.
- **`interval` and `applied_interval`** are what Archiver asks for and what Watcher says it's
  using. `interval_source` says where the first was set: `profile`, `item` or `domain`.
  - *Both set and different:* a change is on its way, or Watcher couldn't use the one asked for.
  - *`interval` null:* none is set, so Watcher uses its own default, and `applied_interval` names
    it (`1d`). That difference is normal, not a change on its way.
  - *`applied_interval` null:* Watcher hasn't reported yet, or couldn't report its interval.
- **`last_attempt_at` moves on every check, `last_observed_at` only on one that worked.**
  `last_full_fetch_at` skips checks the site answered with "not modified".
- **`last_changed_at` is when the newest version first appeared.** A page that changes back to an
  earlier version doesn't move it.
- **`reported_at` is when Watcher sent the report, not when it checked the page:** that's
  `last_attempt_at`. Watcher resends every report every few minutes, checked or not, so one
  over an hour old means reports have stopped arriving, and even `ok` may be out of date. Watcher
  groups its reports, so the times can run a little behind.

### Waiting for the first check

- **A watched item:** poll `GET /info-items/{id}` until `status` is neither `no_status` nor
  `unchecked`. `ok` is a first check that worked; `unhealthy` is one that didn't, and says why.
- **An item created with `watch_active: false`** never reaches `ok`: it reads `not_watched` from
  the start. Poll its retrieval instead, which registering it queued.
- **After changing an existing item**, the old report stands until Watcher sends a new one.
  - *Watching switched back on:* wait for a `last_attempt_at` later than your change.
  - *A new source:* poll the retrieval the swap queued, the one with the new `info_source_id`. A
    later `last_attempt_at` isn't proof: it can be a last check of the old page.

## Finding items

`GET /info-items` takes these beside `archived` and the identifier lookup, and they combine:

| Filter | Keeps |
|---|---|
| `url` | items whose **current** source has this address, as given or as Archiver stores it (lowercase host, no fragment, single slashes). No scheme or host is a 422 `invalid_url` |
| `domain_name` | items whose current source is on this exact host, in any case |
| `watch_active` | `false`: items switched off. `true`: all the others, null included. Null is what `POST /info-items` stores when it isn't told, and Watcher checks those items. An archived item, or one on a suspended host, keeps its own value, so add `archived=false` or read `status` |
| `status` | items with this `watch.status`. An unknown one is a 422, where the dashboard ignores it |

`GET /info-items?domain_name=agency.example&status=unhealthy` is the failing pages on one site.
Each binding in `info_item_sources` carries its page's `url`.

## A source's versions

`GET /info-sources/{id}/revisions?limit=&offset=` lists every saved version, newest first by when
each was **first** captured. An unknown source is a 404; one never captured is an empty page.

- **The first row isn't always what the page serves now.** A page can change back to an older
  version, which keeps its first `captured_at`. `current` marks the one fetched last, the version
  Replicate now would copy ([REPLICATE_NOW.md](REPLICATE_NOW.md)). It can be on a later page.
- **`file`** is the raw file in the permanent store, null until it's kept. `content_fingerprint`,
  `content_size_bytes` and `content_media_type` describe what the source's specs extract from
  it: the text, or under `raw_bytes` the file itself.
- **`public_urls`** is every address the version was copied to, first copied first. It comes from
  the finished copies (`replication_status.public_urls_by_revision`), not from the assignment's
  `public_url`, which can be another version's. Copies under a deactivated assignment are still
  public, so they're listed.
- **The temporary cache address isn't here:** nothing outside the host can open it.

## Known limits

- **No history of checks.** `watch` is the last report; Archiver keeps no earlier ones.
- **A return to an old version has no date.** Only `current` shows it.
- **`public_urls` covers saved versions, not preserved media**, which is in
  [MEDIA.md](MEDIA.md)'s outputs. It lists addresses copied to and doesn't check they still answer. An
  address written by hand (`PATCH …/rep-spec-assignments/{aid}`) names no version, so it's left out.
- **`GET /info-sources` matches `url` and `domain_name` exactly as stored**, unlike the filters
  above: send a lowercase host and no fragment.
- **`GET /tools/find-info-items` returns `watch` but no bindings**, as before: its
  `info_item_sources` is always empty. Read the item for its page.
