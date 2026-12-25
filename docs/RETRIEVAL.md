# archiver — Retrievals (archiver#714)

A retrieval is **one fetch of an Information Item's active source, tracked until the raw file is
kept** in the permanent store. It is separate from watching: `watch_active` only says whether
Watcher checks on a schedule. Design:
[2026-12-22-714-item-retrieval-design.md](plans/2026-12-22-714-item-retrieval-design.md). Code:
`src/core/services/retrievals.py`, whose docstring holds the internal rules. Table:
[SCHEMA_BUS.md](SCHEMA_BUS.md), `Retrieval`. Routes and SDK wrappers: [API.md](API.md).

**Sent only where `ARCHIVER_RETRIEVAL_ISSUANCE` is on**: `deploy/archiver.service` sets it, and
nothing else may. Elsewhere, the dev server included, a retrieval is recorded `queued` and nothing
is sent. Watcher's scheduled checks still answer the ones on watched items.

## What queues one

- **Registration.** Giving an item a fetchable source queues one: create, bind, swap, or `[]`
  specs becoming real ones. A caller that has just registered an item reads it back with the
  list route; it doesn't need to ask.
- **A request**, below. A spec edit alone queues nothing.

## The request

`POST /info-items/{id}/retrievals` (`create`). The body is optional: `{"refresh": true}` fetches
again even when the source is already kept.

| Answer | When |
|---|---|
| **202** | a new retrieval, `queued`, or `requested` if it could be sent at once |
| **200** | no new fetch is needed. `kept`, with the source's **newest kept file**, whether a retrieval or a scheduled check fetched it. With no file kept yet, the unfinished retrieval: open (`queued`, `requested`) or `retrieved` |
| **200** with `refresh` | only an open one, which is fetching anyway |
| **404** | no such item |
| **422** | refused, below |

Refusals are `kind: "domain"`, with the code in `errors[].code`; nothing is written:

| Code | When |
|---|---|
| `no_source` | the item has no active source |
| `not_extracted` | the source's specs are `[]`, so Watcher never fetches it. Media uses [MEDIA.md](MEDIA.md) |
| `item_archived` | the item is archived |
| `domain_suspended` | the source's host is a paused or archived Domain ([DOMAINS.md](DOMAINS.md)) |

- **An answer comes before a refusal.** A kept file still answers 200 on an archived item, and an
  open retrieval is returned even while something holds it.
- **Registration is never refused.** On a suspended host its retrieval waits.
- **Newest means fetched last.** A file that changed and then changed back is the newest again
  (`src/core/services/revision_order.py`, shared with Replicate now, archiver#725). A
  fetch still on its way isn't kept yet: until it is, the file before it answers. A new kept file
  gets its own `kept` retrieval the first time it answers, so each one names one file for good.
- **Once a file is kept, only `refresh` asks the site again.** On an unwatched item the newest kept file is as old as its last
  retrieval.
- **Only the active source.** For a dead link, replace the primary source
  (`PUT /info-items/{id}/primary-source`); that queues a retrieval of the new one.

## Reading one back

`GET /info-items/{id}/retrievals` (`read`) lists the item's, newest first, for every source it has
had, in the usual page envelope. `GET …/retrievals/{retrieval_id}` reads one; another item's is a
404. Poll that until `closed_at` is set.

| `state` | Meaning |
|---|---|
| `queued` | waiting to be sent. If Watcher refused it, `reason` says why and `next_attempt_at` is the earliest retry |
| `requested` | sent to Watcher as `command_id` |
| `retrieved` | fetched. `source_revision_id` names the revision; its file is on the way to the permanent store, normally within about a minute. If it never gets there, this fails as `bytes_expired` once the temporary copy expires (about 7 days), and answers a plain request until then if no file is kept |
| `kept` | done: `file` is set |
| `failed` | `reason`, `detail` and `http_status` say why |
| `abandoned` | no answer within 3 h |
| `superseded` | the item left that source first |

`file` is the object `/source-revisions` returns ([SCHEMA_SOURCES.md](SCHEMA_SOURCES.md)):
`content_fingerprint` (sha256 of the raw file, bare hex), `uri`, `size_bytes`, `media_type`, and
`media_type_mismatch`, which flags the wrong kind of file, such as a `.pdf` that answered with an
HTML page. That file is kept too, so **check the flag, not only the state**. Two names for one
type aren't flagged (`image/jpg`), nor is a `.docx`, `.pptx` or `.xlsx` served as
`application/zip`, so a different zip at that address isn't either. The same goes for a `.csv` or
`.xlsx` served as `application/vnd.ms-excel`, and so for an old `.xls` file there.

`GET /source-revisions/{id}` (`read`) reads the revision itself: the extracted text's fingerprint,
when it was captured, and the same `file`.

## When it is sent, and what holds it

At most 4 are sent and unanswered at once, 2 per host, oldest first. A queued one waits while its host is
suspended, its item archived, its source's specs `[]`, another check of the item open, or until
Watcher has applied the item's latest announcement (15 minutes at most). The settings:
[ENVIRONMENT_BUS.md](ENVIRONMENT_BUS.md).

**Any fetch of the source issued after the request answers it**, a scheduled check's included, so
`command_id` can be null on a `kept` one.

## On the dashboard

InfoItem detail shows the **active source's latest retrieval** under Information Sources
(`info_items/_retrieval_summary.html`, `#ii-retrieval`; builder `_item_retrieval_context`; readings
`src/dashboard/retrieval_view.py`, pure). Read-only and static: no button, no poll. It counts that
source's retrievals; the API lists every source's.

| Reading | When |
|---|---|
| **queued**, sending is off | the switch is off. Shown before any hold: nothing is sent whatever holds it |
| **held** | `queued`, and the item is archived, its host suspended (linked), or its specs emptied |
| **queued**, refused | until `next_attempt_at`, with Watcher's `reason` |
| **queued**, waiting | none of those: it waits for a slot, another check, Watcher's ack, or the end of a hold Watcher put on the host by refusing another item there |
| **in flight**, or **stalled** past the 3 h horizon | `requested` |
| **retrieved**, **kept**, **failed**, **abandoned**, **superseded** | as recorded. `kept` shows the file's type, size and permanent URI, and a **type mismatch** warning when `media_type_mismatch` is set |

With no retrieval it says "No retrieval recorded", which **doesn't mean nothing is kept**: items
from before retrievals existed have none, and scheduled checks keep files too (Revision History). For the same reason a `kept` one isn't always the newest file. A source with `[]` specs reads
"Not extracted" and links to the Media section.

**In the Watcher panel** its command is a check, so while one is in flight Health reads
`Retrieval in flight` and **Check now** is disabled: the same source isn't fetched twice. The panel
refreshes when it ends, with no toast, since nobody clicked
([INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md)). After 15 minutes with no answer the panel stops
naming it and Check now is enabled again, as for any check. The Retrieval block goes on reading
**in flight** until the 3 h horizon, because Watcher can still answer; if its fetch is still open,
it refuses the click as `fetch_open`.

**In the list**, an item that isn't watched reads **retrieval failed** when its active source's
latest retrieval is `failed` or `abandoned`
([INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md#the-lists-status)). The dashboard's retry is Check now:
it records no retrieval, but the word clears once Watcher reports a later fetch `ok` and the source
has a kept file. Watcher also calls a file with no readable text `ok`, and nothing of that is kept.

## Known limits

- **A document needs `[full_page, raw_bytes]`** ([SCHEMA_SOURCES.md](SCHEMA_SOURCES.md)). Under
  `full_page` alone a file with no readable text (a scan, a Word file, a zip, an image) gives no
  revision, so it is never kept.
- **Leave `ignore_selectors` out of a document's `full_page` spec.** Only HTML accepts them. On
  any other file, a PDF or a Word file included, the spec is refused with an error, so `raw_bytes`
  is never reached.
- **A file `full_page` fails on never reaches `raw_bytes`:** a corrupt or password-protected PDF,
  or a CSV that isn't UTF-8, is an `extraction_error`. Give that source `raw_bytes` alone.
- **On a watched source `raw_bytes` can report changes that aren't real**: some sites build a
  slightly different file on each download. Its diff shows only one digest replaced by another.
- **A replaced file with the same text is not a new revision.** `refresh` then answers with the
  file kept first. `raw_bytes` alone avoids it.
- **Refreshing an item with a RepSpec replicates it too**, if its content changed.
- **A URL with no file extension** can't be checked for a mismatch.
