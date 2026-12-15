# Bus Triage Screen

**`/dashboard/bus-triage` (archiver#271): the operator's screen for dead-lettered
`changes_outbox` rows and archiver's DLQs.** [PAGES.md](PAGES.md) keeps the inventory
line for its routes; the badges that link here are [HEALTH_ROW.md](HEALTH_ROW.md). The
screen is a UI over the existing rules, not a new policy: [BUS.md](BUS.md) § triaging
dead-lettered outbox rows, and [BUS_CONSUMERS.md](BUS_CONSUMERS.md) § DLQ triage.

**GET `/dashboard/bus-triage`** (`bus_triage/index.html`) - the page the
Outbox and Consumers badges link to, in every state ([HEALTH_ROW.md](HEALTH_ROW.md)); no
sidebar entry. One section for the outbox (`bus_triage/_outbox_section.html`, `#triage-outbox`) and one per
queue in `dlq_triage.TRIAGE_DLQS` (`bus_triage/_dlq_section.html`,
`#triage-dlq-<dlq with dots as dashes>`), so a new owned group appears by itself. All
sections render server-side on load; each is also its own partial, which its Re-list and
Previous / Next buttons and its row actions swap whole (`hx-swap="outerHTML"`). Every
partial response renders with `swapped`, so its focus script moves focus to the section's
`<h2 tabindex="-1">` (SCREENS.md § HTMX mutations): each swap removes the button clicked.
The page's own render never moves focus. Every request in a section carries
`hx-sync="#<section id>:drop"`, and each write `hx-disabled-elt="this"`: one request per
section at a time (the archiver#220 rule, for a section that does not poll). Unsynced, a
Re-list that swapped first would strand an in-flight action's response on a detached
element: its swap and its toast both lost, though the write commits (`HX-Trigger` fires on
the requesting button, which no longer reaches `document`; HTMX.md). Landing second
instead, a stale Re-list would hide the result. And a double click ran a handler twice.
The cost, as on the polling sections: a click while a section request is in flight is
dropped with no confirm and no feedback - on a hung broker, up to the 5s read bound behind
a Re-list. Routes in
`src/dashboard/routes/bus_triage.py`, messages in `src/dashboard/bus_triage.py`; both call
the core triage modules directly, with no API route between.

- **GET `/dashboard/bus-triage/outbox`** - `outbox_triage.list_dead_lettered`, oldest
  first: row id, dead-lettered and created times, topic and `event_type`, `last_error`,
  attempts, the payload in a `<details>` (`tojson`, never `|safe`). A database read, so it
  renders bus-dormant. Empty state "No dead-lettered outbox rows."
- **POST `/dashboard/bus-triage/outbox/{row_id}/rearm`** - rendered only where
  `REARMABLE_TOPICS` holds the topic (else a disabled button titled why).
  **POST `.../outbox/{row_id}/discard`** - `hx-confirm` naming the row and topic.
- **GET `/dashboard/bus-triage/dlq/{dlq}`** - `dlq_triage.list_dead_letters`, oldest
  first: entry id and time ("time past year 9999" where the id's millisecond half is
  beyond what `datetime` holds: [§ An id past year 9999](#an-id-past-year-9999)); the
  parking group with an "archiver" / "not archiver" badge,
  or "no provenance"; `parked_as`, `source_id`, `reason`; `event_type` with a "decodes" /
  "does not decode" badge and `decode_error`; the fields in a `<details>`. A "parked twice"
  badge on entries sharing `(provenance.group, provenance.source_id)` on the page. The read
  is bounded by `BROKER_READ_TIMEOUT_SECONDS` (5s, the lag probe's reason). States that are
  never an empty table: "dormant" (no `ARCHIVER_REDIS_URL`), "init failed" (URL set, no
  client), "unreadable" (`RedisError` / `OSError` / timeout; only the exception's class
  name is shown, as the API's 503 does - a broker message or a chained cause can carry its
  address - and the full text goes to the `Bus triage DLQ read failed` warning). Empty
  state "No dead letters." A queue outside `TRIAGE_DLQS` is the 404 page.
- **POST `.../dlq/{dlq}/{entry_id}/reprocess`** - rendered only on `owned` entries (else
  disabled). **POST `.../dlq/{dlq}/{entry_id}/discard`** - offered on every entry, as the
  API does (discard does not filter; deciding is archiver's role); its `hx-confirm` names
  the foreign group, or says no provenance proves whose it is.

Every action is per row, re-renders its section at the page it was taken on
(`?limit=&offset=` ride the POST URL), and reports through `showFlash` at 200: one message
per core outcome - rearm `rearmed` / `not_found` / `refused` / `rejected`; reprocess
`reprocessed` / `not_found` / `not_owned` / `deferred` / `undecodable` / `rejected` /
`failed`; discard `discarded` / `not_found`. A broker failure mid-discard or mid-reprocess
flashes the progress, the id in doubt and "re-list before retrying". A malformed row id or
an inexact stream id, or a DLQ action with no broker client, is an error flash that
reaches no core function. Each action that does reach one writes a `Dashboard bus triage
action` journald line: `app_user_id` (never the email), `action`, `queue`
(`changes_outbox` or the DLQ), `ids`, `outcome` (`interrupted` for a mid-way broker
failure, `error` when the core call raised - the crash itself still reaches the error
handler).

## An id past year 9999

Redis takes any uint64 millisecond half in a stream id; `datetime` stops at
9999-12-31 (#401). Such an entry lists with `dead_lettered_at` null (the API) or "time
past year 9999" (this screen), and its `entry_id` is the way back to the journald line.
It discards and reprocesses like any other entry. It comes from a client `XADD`ing an
explicit far-future id, or a broker clock that far ahead. **The queue then sticks:** an
auto id must exceed the stream's last id, and `XDEL` does not lower it, so every later
dead letter on that queue is past 9999 too. Resetting the last id is an `XSETID` on the
queue: broker's operation, not archiver's. File it on broker.

## Which port: 8000, on the operator's ask

Anything that writes targets 8001, never 8000 ([AGENTS.md](../AGENTS.md) § Server Lifecycle). The one
exception is DLQ discard and reprocess (#238): the queues exist only on prod's
broker, so they go to 8000, and only when the operator asks
([BUS_CONSUMERS.md](BUS_CONSUMERS.md)). Outbox discard and rearm
(#191) follow the same rule on 8000 ([BUS.md](BUS.md)). The operator
can do both on the dashboard's `/dashboard/bus-triage` (#271); the rule binds an
agent there too. **On the API, triage needs an `admin` key** (#381,
[API_KEYS.md](API_KEYS.md)): production holds none until the operator mints one.
The dashboard screen needs no key; its session authenticates it.

## The triage routes

The API's side of the same triage: operator controls on 8000, run only when the operator
asks (above), each needing an `admin` key. Listed in [API.md](API.md) § Tools as one row.

| Tool | HTTP | SDK method |
|---|---|---|
| List a DLQ | `GET /tools/dead-letters/{dlq}` | generated only (operator control, archiver#238): paginated `{items, has_more, limit, offset}`, oldest first, each entry decoded against the running co-core, with its `provenance` (original `source_id`, parking `group`/`consumer`, `reason`), `parked_as` (`handler_poison` / `undecodable`, from the reason's prefix) and `owned` (archiver's own group parked it); `{dlq}` outside `content.revisions.dlq` / `content.artifacts.dlq` is a 422, a dormant bus a 409, an unreadable broker a 503 |
| Reprocess DLQ entries | `POST /tools/dead-letters/{dlq}/reprocess` | generated only (operator control, archiver#238): same body as discard → `{results: [{entry_id, outcome, detail}]}`. Runs each owned entry through the queue's own handler and deletes what it settles (`reprocessed`); `not_found`, `not_owned`, `undecodable`, `rejected` (handler poison), `failed` and `deferred` stay. A broker failure part-way through is a 503 whose `data` carries `results` and `in_doubt`. Runbook: [BUS_CONSUMERS.md](BUS_CONSUMERS.md#triaging-the-three-dlqs-archiver238-399) |
| Discard DLQ entries | `POST /tools/dead-letters/{dlq}/discard` | generated only (operator control, archiver#238): `{"entry_ids": [...]}` (1-500 exact `<ms>-<seq>`, each half a uint64) → `{discarded, not_found}`; each frame logged to journald, then `XDEL`ed; a broker failure part-way through is a 503 whose `data` carries `discarded`, `not_found` and `in_doubt` (the id whose delete was in flight, or null). Runbook: [BUS_CONSUMERS.md](BUS_CONSUMERS.md#triaging-the-three-dlqs-archiver238-399) |
| List dead-lettered outbox rows | `GET /tools/outbox/dead-lettered` | generated only (operator control, archiver#191): paginated `{items, has_more, limit, offset}`, oldest dead-lettering first; each item `{row_id, topic, event_type, payload, last_error, publish_attempts, created_at, dead_lettered_at, rearmable}`. A database read, so it works bus-dormant. Runbook: [BUS.md](BUS.md) |
| Rearm dead-lettered outbox rows | `POST /tools/outbox/dead-lettered/rearm` | generated only (operator control, archiver#191): `{"row_ids": [...]}` (1-500 ULIDs) → `{results: [{row_id, outcome, detail}]}`, one per distinct id in request order. `rearmed` clears `dead_lettered_at` and resets `publish_attempts`; `not_found`, `refused` (topic not `info.changes`) and `rejected` (payload still does not build) change nothing |
| Discard dead-lettered outbox rows | `POST /tools/outbox/dead-lettered/discard` | generated only (operator control, archiver#191): `{"row_ids": [...]}` (1-500 ULIDs) → `{discarded, not_found}`; each row logged in full to journald, then deleted, in one transaction. A live or published row is never deleted and comes back in `not_found` |
