---
title: Retrieval, separate from watching - keep the bytes of every registered Item
date: 2026-12-22
status: proposed
issue: archiver#714 (design only)
---

# Item retrieval (#714) - design

**Issue:** archiver#714 · **Brief:** #714 issuecomment-7968310935 · **Epic:** #503, Tier 2
· **Consumer:** CannObserv/cli#1614 (the registration backfill)

Read against Archiver `df47ad96`, Watcher `8f09acca`, Processor `aaa86282`, Replicator
`504368e6`, Broker `a85ce6a2` and cannobserv `5cb0f4fb`, all on 2026-12-22. Claims are marked
[measured], [traced] (read in the code, not run) or [derived].

## Problem

Registering a one-off document (a PDF filing, a memo) doesn't get its bytes kept. The CLI
registers these with `watch_active: false`, meaning "preserve once, don't watch". Watcher
reads the same flag as "never fetch". **One flag does two jobs: the first retrieval, and
watching afterwards.**

The issue asked for a document type of media preservation. The operator reframed it: some PDFs
(meeting agendas) are replaced over time at the same URL and must be watched, so documents
belong on the path that already watches things, and binary files need no path of their own.

**That path already handles a PDF** [traced]: Watcher asks for the fetch, Processor extracts
text page by page, Archiver records a revision and persists the original bytes to
`co-gcs-replicator`, which Processor can read. No PDF has gone through it in production (#490).

**Success looks like:**
- registering an Item with a URL and specs keeps its bytes, whether or not it is watched;
- a repeat request is answered without a second fetch;
- a caller can read the kept file's digest, URI, size and media type, or why there is none;
- a scan or a Word file is kept as reliably as a PDF with text.

## Decisions

The operator answered each question on 2026-12-22.

| # | Question | Decision |
|---|---|---|
| D1 | Which path do documents take? | The watch path, for all of them. Not a `document` output on `content.media`, and not a new command. |
| D2 | What does "paused" mean? | Retrieval and watching are separate. `watch_active` governs only watching. |
| D3 | What starts the first retrieval? | Registration. Archiver queues it and issues it. |
| D4 | How do callers see it? | A `retrievals` resource on the Item. `media-preservations` is unchanged. |
| D5 | What if the wrong kind of file comes back? | Keep it and flag it. |

D1 settles two of the brief's questions. **A document is a normal `SourceRevision`**, and its
bytes go to **the temporary store, then the permanent one**, as every revision's do.

### D1. The watch path, with one addition for files that have no text

| Option | Why not |
|---|---|
| `document` output on `content.media` | Replicator runs `ffprobe` on every media download, and a PDF fails it ("Invalid data found", exit 1 [measured]). Documents would also queue behind videos on one worker with a 4 h deadline. |
| New document command (the brief's B) | Work in four repos, and a second way to acquire a file that a watched agenda would still not use. |

**The addition: a `raw_bytes` algorithm in the source spec.** Today a file with no readable
text is lost [measured, co-core's extractors]:
- a PDF with no text extracts to nothing. Watcher calls that a failed check, so there is no
  revision, and the bytes expire after about 7 days;
- a Word file goes to the HTML extractor and comes out as garbage, which then stands in for its
  content.

`raw_bytes` extracts one line, `sha256:<digest of the file>`. A changed file changes the line,
so change detection, revisions and persistence all work unmodified:
- it is an extractor in co-core, run by Processor. **Watcher needs no change for it**, and the
  rule that a content fingerprint is the digest of the stored text still holds;
- **`[full_page, raw_bytes]` is the recommended spec list for documents.** Specs are tried in
  order and the first with text wins, so a normal PDF is compared by its text and a scan by its
  bytes;
- for that to work on Word files, co-core must return *nothing* for known binary types under
  `full_page`, instead of HTML garbage (draft 1). No production source is affected: all are
  `text/html` or `text/xml` [measured];
- **`raw_bytes` may only follow `full_page`, or stand alone.** After a `css`, `xpath` or
  `jsonpath` spec it would hide a selector that has stopped matching.

The cost: some sites build a slightly different PDF on each download, so a *watched* source on
`raw_bytes` could report changes that aren't real. It is a per-source choice for that reason.

### D2. Retrieval and watching

| | Controls | Set by |
|---|---|---|
| **Watching** | whether Watcher checks on a schedule | `watch_active` |
| **Retrieval** | whether one fetch happens | a retrieval row (D3), or an operator's Check now |

- **Watcher drops its `paused` refusal** for `info.watch-check` (draft 2). A check is a single
  retrieval, so the schedule flag has no say in it. This reverses the CannObserv/watcher#371
  decision. Only the pre-flight and the scheduler read the flag; once a fetch is issued, a
  paused Item's result is processed normally [traced].
- **No co-core field is needed.** The command is unchanged, and `paused` stays in the
  vocabulary for older frames.
- **What still stops every fetch:** suspending the domain (Watcher refuses it too), archiving
  the Item, or `source_specs: []`, which is never announced. Watcher can't tell archived from
  paused, so **Archiver enforces the archived rule**, on retrievals and on Check now.

### D3. Registration queues; Archiver issues

A retrieval is queued when an Item's active source first becomes fetchable: at create, on
binding a new primary source, or when `[]` specs become real ones. A spec edit alone queues
nothing. Watched and unwatched Items are treated alike.

**States:** `queued` → `requested` → `retrieved` (the revision exists) → `kept`, or `failed` /
`abandoned` / `superseded` (the primary source was swapped first).

- **Issue:** one `watch_check` command, as Check now sends. It respects the rule of one open
  check per Item.
- **Throttle:** at most 4 open, and at most 2 per host, so one dead host can't hold every slot.
  Oldest first, under an advisory lock, on each request, each closing fact and each reaper
  tick. A row on a suspended host waits without taking a slot.
- **The answer is any observation of that source whose fetch was issued after the request.**
  The fetch time is read from the revision's `command_id` with #567's `issued_at`. `captured_at`
  can't be used: when the text is unchanged, Watcher re-announces the old revision with its
  original `captured_at` [traced]. So a scheduled check that gets there first also answers it,
  with no second fetch.
- **`kept`** when that revision's bytes are persisted. Repeats of known bytes are kept at once.
- **Refusals from Watcher:** `fetch_open` and `unknown_item` (the command overtook the
  registry announcement) return the row to `queued` for a later try, up to 10 times.
  `domain_suspended` returns it to wait. Anything else fails it, with the reason.
- **Failure:** `info.watch-status` reads `error` with an attempt after the request. The row
  takes Watcher's `health_reason` and HTTP status. A `retrieved` row whose bytes expire
  unpersisted fails as `bytes_expired`.
- **The reaper** abandons a row after 3 h. Watcher itself re-issues a silent fetch 3 times over
  about 2 h before it reports an error, so Archiver doesn't re-issue.
- **Dark first:** `ARCHIVER_RETRIEVAL_ISSUANCE`, set only in `deploy/archiver.service`. While
  off, rows queue, and a scheduled check still answers them.

**Nothing fires at rollout:** every production source with specs already has a revision, and
the 23 without specs are never announced [measured].

### D4. The `retrievals` resource

| Route | Scope | |
|---|---|---|
| `POST /info-items/{id}/retrievals` | `create` | `{refresh?}`. **202** with a new retrieval; **200** with one that is open, or `kept` for the same source unless `refresh`. |
| `GET /info-items/{id}/retrievals` | `read` | The Item's, newest first, `{items, has_more, limit, offset}`. |
| `GET /info-items/{id}/retrievals/{rid}` | `read` | One. |

- **A source kept before this shipped** answers a plain POST with a retrieval that is already
  `kept`, pointing at its newest kept revision. No fetch.
- **Fields:** state, reason, detail, HTTP status, timestamps, `source_revision_id`, and `file`:
  `content_fingerprint` (the raw bytes' digest, bare hex), `uri`, `size_bytes`, `media_type`,
  `media_type_mismatch`. `file` is null until `kept`.
- **`uri`** is derived from the digest and the configured permanent bucket. That is the persist
  contract's rule ("record the digest, never a URL"), and #698 left it standing for persisted
  blobs.
- **422 refusals:** `no_source`, `not_extracted` (`[]` specs: media uses
  `media-preservations`), `item_archived`, `domain_suspended`. Registration on a suspended host
  isn't refused; its retrieval waits.
- **Only the active source.** Watcher checks an Item's primary, so there is no
  `info_source_id`. For a dead link, swap the primary source; that queues a retrieval.
- **`SourceRevisionOut` gains the same `file` object**, because the API shows neither the raw
  digest nor whether the bytes were kept today.

### D5. The wrong kind of file

`media_type_mismatch` names both types when the URL's extension implies one kind of file and
the origin served another, for example `.pdf` answered with `text/html`. It is derived on read
from the URL and `source_media_type`, so it needs no column, covers old revisions, and marks a
watched agenda that turned into an error page. Types that go to the same extractor don't
count as a mismatch (`text/xml` and RSS), nor do uninformative ones
(`application/octet-stream`, `text/plain`). No production revision would be flagged [derived].

## What a backfill costs

- **Time:** from fetch to kept takes about 61 s (p50; p95 62 s, 132 fetches over 30 days
  [measured]), nearly all of it Watcher's once-a-minute drain, and a slot is held for most of it. At 2 per host, 5,000 documents
  on one host would take about 42 h [derived], if the host's own pacing allows it.
- **Broker memory:** every announced Item, watched or not, is republished hourly, and ten full
  sets are kept. At 592 bytes average [measured], 5,000 more Items add about 30 MB of a 512 MB
  cap, plus overhead and a similar amount on `info.watch-status` [derived].
- **CannObserv/cli#1614's count is unknown and decides this.** Get it before the backfill.

## Rollout

1. **cannobserv** releases `raw_bytes` (draft 1).
2. **Watcher** drops the `paused` refusal (draft 2). Independent of 1.
3. **Processor** adopts the co-core release (draft 3). It must be live before Archiver accepts
   `raw_bytes`; otherwise such a check fails as `extraction_error`.
4. **Archiver** ships its slices, then the switch.
5. **The CLI's backfill** starts after the switch, and after broker's answer on size (draft 4).

**Archiver's slices** (each its own PR; also on #714):

| Slice | What | Waits for |
|---|---|---|
| A | `file` on `SourceRevisionOut`, with `media_type_mismatch`; SDK, docs | nothing |
| B | The table, queue, throttle, answer rule and reaper; the registration hooks; dark | nothing |
| C | The three routes, SDK wrappers, `docs/RETRIEVAL.md`, API and schema docs | A, B |
| D | Dashboard: say "watching", not "paused", where that is meant; the Item's retrieval state; Check now on an unwatched Item, refused when archived | B; Check now needs Watcher live |
| E | `raw_bytes` in the source-spec schema, its list rule, preview and docs; the co-core pin | Processor live |
| F | Switch on, and the acceptance run below | C, E, Watcher live |

**Acceptance (F), in production with the operator's go:** an unwatched PDF, a scan and a Word
file each reach `kept`, and each digest is in `co-gcs-replicator`, which Processor reads; a repeat POST returns 200 with
no new `content.fetch`; a dead link reaches `failed` with its status; and a watched Item's
schedule is unchanged. The PDF also discharges #490's first row.

## Sibling work

| Repo | Work |
|---|---|
| cannobserv, Watcher, Processor | Drafts 1-3 |
| Broker | No new stream, group or grant. Draft 4 asks about size only. |
| Replicator | **None, so no draft.** Fetch and persist are used as they are. |

The task expected drafts for cannobserv, broker and Replicator. D1 moved the work from
Replicator to Watcher and Processor.

## Out of scope

- **Extraction for search.** Each retrieval already leaves plain text in `co-gcs-processor`, but
  without page marks. Page-preserving output is CannObserv/processor#237. When it lands,
  `processing_requests` can take a kept revision's digest as a third input source.
- **Reading Word files.** They are kept, not extracted.
- **Google Drive sources,** and files over Replicator's 64 MiB fetch limit (`too_large`).
- **Fetch headers** (#376), if a document host turns out to need them.

## Known limits

- **A PDF replaced by one with the same text is not a new revision,** and the first file's bytes
  are the ones kept. That is how revisions work today. `raw_bytes` alone avoids it.
- **A dead link that returns a page is announced as a change** on a watched Item, and notifies.
  D5 marks it; it doesn't stop it.
- **A URL with no file extension** can't be checked for a mismatch.
- **Two clocks.** The answer rule compares Watcher's fetch time with Archiver's request time,
  as #370 does. The command's own delay covers small differences.
- **A `raw_bytes` change has no readable diff.** The notification shows one digest replaced by
  another.
- **Processor's queue gets longer.** Up to 4 more extractions can wait in it. Watcher re-issues
  one only after Processor has read past it, so a slow queue isn't mistaken for a lost command.
- **An assigned RepSpec still fires.** Retrieving an Item that has one also replicates it.

## Open questions

None block approval. Slice B confirms the limits (4 open, 2 per host, 3 h) against real
traffic; they are settings.

---

## Draft 1: cannobserv (not posted; needs the operator's consent)

> **Source specs: a `raw_bytes` algorithm, and no HTML fallback for known binary types**
>
> Archiver will keep the bytes of every registered document through the normal watch path
> (CannObserv/archiver#714, design `docs/plans/2026-12-22-714-item-retrieval-design.md`). Two
> kinds of file fail there today: a PDF with no text layer extracts to `b""`, so Watcher fails
> the check and the bytes expire; and a `.docx` goes to `HtmlExtractor` and yields garbage.
>
> **1. `extraction.algorithm: "raw_bytes"`.** One chunk whose text is `sha256:<hex>`, the digest
> of the input. Empty input yields no text. It applies to every essence, so it has to be chosen
> from the spec before `extractor_for_essence` picks by type. `selector`, `ignore_selectors` and
> `include_description` are refused with it. `output_digest == content_fingerprint` still holds,
> and `spec_fingerprint` needs no change.
>
> **2. Known binary types yield no text instead of HTML garbage** under `full_page`: Word and
> PowerPoint (old and new formats), zip, and images. Unknown types keep today's HTML default.
> Add `.doc`, `.docx`, `.ppt` and `.pptx` to `_EXTENSION_MEDIA_TYPES`, because origins often
> serve them as `application/octet-stream`.
>
> With both, `[full_page, raw_bytes]` compares a document by its text when it has any and by its
> bytes when it doesn't.
>
> **Blast radius:** Archiver's production sources are all `text/html` or `text/xml` (measured
> 2026-12-22), so no stored fingerprint moves.
>
> **Also:** `docs/change_bus/watch.md` and `CheckRejectionReason`: Watcher will stop sending
> `paused`. Keep the token.
>
> **Order:** Processor adopts the release before Archiver's schema accepts `raw_bytes`
> (`extraction_config_from_spec`'s mirror obligation).

## Draft 2: Watcher (not posted; needs the operator's consent)

> **`info.watch-check`: stop refusing a check on an inactive item**
>
> Archiver is separating retrieval (one fetch) from watching (the schedule):
> CannObserv/archiver#714, design `docs/plans/2026-12-22-714-item-retrieval-design.md`. A
> `watch_check` asks for one fetch, so `is_active=false` shouldn't refuse it. This reverses that
> part of #371, by operator decision on 2026-12-22.
>
> **Change:** remove the `PAUSED` branch from `preflight_check`. Keep `domain_suspended`,
> `no_url`, `fetch_open` and `unknown_item`. The scheduler still skips inactive items.
>
> **Please confirm, or correct:** read at `8f09acca`, only `schedule_tick`,
> `check_watched_item` and `preflight_check` gate on `is_active`, so an inactive item's fetch is
> applied, recorded and announced as any other, and its status is republished on completion.
>
> **Archived items** also reach you as inactive. Archiver won't send checks for those.
>
> **Load:** at most 4 retrieval checks open at once, 2 per host. No wire change. Archiver keeps
> its switch off until you say this is live.

## Draft 3: Processor (not posted; needs the operator's consent)

> **Adopt the co-core release carrying `raw_bytes`**
>
> `extract` needs to honour `extraction.algorithm: "raw_bytes"` (cannobserv#<ask>), which is
> chosen from the spec rather than from `media_type`. Known binary types also start returning
> empty under `full_page`.
>
> **Done when:** a scan under `raw_bytes` stores `sha256:<hex>`; a `.docx` under `full_page`
> reports `empty`; existing parity goldens don't move; and it is live. Archiver accepts the
> algorithm only after that (CannObserv/archiver#714, slice E).

## Draft 4: Broker (not posted; needs the operator's consent, and the CLI's count first)

> **Heads-up: `info.registry` and `info.watch-status` may grow by thousands of items**
>
> CannObserv/cli#1614 will register every published Information as an Archiver Item, and each
> one with specs is announced. Both streams keep ten full sets. At 592 bytes per announcement
> (measured 2026-12-22), <N> Items add about <N × 5.9 KB> to `info.registry`, and a similar
> amount to `info.watch-status`, against `maxmemory 512mb`.
>
> **Two questions:** is that acceptable, and do the length thresholds follow the set size at
> that scale? No stream, grant or group changes (CannObserv/archiver#714).
