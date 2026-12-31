# Changelog

All notable changes to archiver and its `archiver-client` SDK.

Format: human-readable narrative entries, newest first. Each change is
tagged `[service]` (server-only), `[sdk]` (client-only), or `[both]`
(coordinated).

**When to add an entry:** only when a contract-visible path changes -
`alembic/versions/` (deployed migrations), `src/api/routes/` (HTTP surface),
`src/api/schemas/` (Pydantic request/response models), or `clients/python/`
(SDK). Dashboard UX, test-only, lint/tooling, and docs-only changes do not
need entries. The CI changelog job and the pre-push guard both enforce this
with the same path regex.

**Versioning:** service and SDK versions are independent. Service version bumps
with any notable release. SDK version in `clients/python/pyproject.toml` bumps
only when the SDK surface changes (new methods, changed types, removals); a
service-only patch does not require an SDK bump. Each SDK version from 5.19.0 is an
annotated git tag `sdk-v<version>` that off-VM consumers pin (archiver#409,
`clients/python/README.md` § Releases and tags).

## v4.74.1 (2026-12-31)

[both] **Descriptions only: `watch.applied_interval` names Watcher's default, it isn't null on it** (archiver#745). With no interval set, `interval` is null and `applied_interval` is `1d`, so that difference doesn't mean a change is on its way. No value, type or route changes; no migration. **SDK unchanged** (5.33.0): the regenerated client moves a docstring only.

## v4.74.0 (2026-12-30)

[both] **See whether an item is being checked, and what versions are saved, over the API** (archiver#745). Only the dashboard showed either. Read-only, from data already stored; no migration, no call to Watcher. **SDK 5.33.0.** Contract: [docs/WATCH_STATUS.md](docs/WATCH_STATUS.md).

- **Every item has `watch`**, on every route that returns one: `status` (the dashboard's word, computed by the same code), the interval asked for, where it was set and the one Watcher is using, when it was last checked, read and changed, and `health` with its reason. **Only `ok` means healthy.** `no_status` is "not picked up yet"; `unchecked` is "no check has finished".
- **`GET /info-items` takes `url`, `domain_name`, `watch_active` and `status`.** They combine: `?domain_name=…&status=unhealthy` is the failing pages on one site. `watch_active=true` includes items whose `watch_active` is null, which Watcher checks.
- **`GET /info-sources/{id}/revisions`** (`read`): the source's saved versions, newest first, each with its kept `file` and every `public_urls` it was copied to. `current` marks what the page serves now, which isn't always the newest.
- **`url` on each entry of `info_item_sources`**, and on the routes that add, swap or remove one.
- **SDK:** the four filters on `list_info_items`, the new `list_source_revisions`, and `InfoItemWatchOut`, `SourceVersionOut` and `PageSourceVersionOut`. The README's create and `post_source_revision` examples now run.

## v4.73.0 (2026-12-29)

[both] **Save an item's current version now, over the API** (archiver#748). Assigning a RepSpec copies only the *next* version, so a page that never changed was never saved; only the dashboard's Replicate now could copy the version already stored. Migration `748a1c6e5d20` adds the nullable `replication_commands.requested_by_key`, expand-only. **SDK 5.32.0.** Contract: [docs/REPLICATE_NOW.md](docs/REPLICATE_NOW.md).

- **`POST /info-items/{id}/rep-spec-assignments/{assignment_id}/replicate`** (`create`): **202** with a new command; **200** when this version is already stored at this destination or its command is still open; **422** with the refusal's code. `{"refresh": true}` sends a stored version again, which puts back a missing file and never replaces one. Safe to retry. **The copy is permanent and public.**
- **`GET /info-items/{id}/rep-spec-assignments/{assignment_id}`** (`read`): the assignment with its latest command, or the one `?command_id=` names: state, reason, version, destination, `public_url`.
- **`POST /info-items/{id}/rep-spec-assignments` takes `replicate_now`.** The assignment stands even when the copy is refused, so it is still a 201: the response's new `replicate_now` says `requested` or `refused`, and why. Null when it wasn't asked for.
- **SDK:** `replicate_assignment`, `get_rep_spec_assignment`, and `replicate_now=` on `assign_rep_spec`, which now returns an `InfoItemRepSpecAssignedOut`: `InfoItemRepSpecOut`'s fields plus `replicate_now`.
- **The dashboard is unchanged:** its button issues on every click, through the same function.

## v4.72.0 (2026-12-29)

[service] **`align` requests run at `algorithm_version` 4** (archiver#741). co-core and co-core-aio **0.61.0** (cannobserv#938), after Processor went live on version 4 (CannObserv/processor#275). No contract path changes, but the default spec on the wire does. No migration. **SDK unchanged** (5.31.0): the snapshot's `info.version` is the only `clients/python/` diff. Contract: [docs/PROCESSING.md](docs/PROCESSING.md).

- **API:** a `POST /processing-requests` for `align` whose `spec` names no `algorithm_version` is stored, sent and returned with `algorithm_version: 4`, and its `spec_fingerprint` moves. No earlier version's result answers it, so the first such request over an input set already aligned runs again (**202**).
- **A spec that names version 1, 2 or 3** is still answered by a result stored at that version. With none stored, Processor refuses it, and the refusal is cached as a verdict.
- **The alignment document** gains `start_method` and `end_method` on each Segment: which rule gave the offset (`windows`, `fine`, `neighbours` or `shared`), null on a refused boundary. More may be added. A read that carries the document inline (`GET /processing-requests/{id}`) shows them; Archiver doesn't model it, so no schema moves. Documents stored at versions 1 to 3 have neither field, even where a boundary has an offset.
- **Under method `fine`, some fields mean something else:** `*_windows`, `*_located` and `*_agreeing` count short slices, not windows, `*_peak_ratio` is null, `window_ms` isn't the length of what was counted, and `*_uncertainty` isn't comparable with a `windows` one. Under `neighbours` or `shared` the uncertainty is copied from a neighbour, so it may be a `fine` one.
- **Offsets differ from version 3's.** Fewer boundaries are refused, and some that were settled move: by up to 349 ms on the 12 production recordings co-core was measured on (cannobserv#938).
- **Extraction is unchanged:** 0.61.0 moves no extraction code, so no stored revision's fingerprint moves.

## v4.71.1 (2026-12-27)

[service] **The six kept media outputs stored before v4.64.0 have their `kept_uri`** (archiver#709). Data migration `709c4e8a1d36` records the permanent copies Replicator made of them (replicator#406), each URI copied from its manifest. It fills nulls only, on `full`, `audio_track` and `audio_rendition`. `GET …/media-preservations/{preservation_id}` and the dashboard's Media section now show the copy for those four preservations. No schema or contract change; downgrade is a no-op. **SDK unchanged** (5.31.0). Contract: [docs/MEDIA.md](docs/MEDIA.md).

## v4.71.0 (2026-12-26)

[service] **`align` requests run at `algorithm_version` 3** (archiver#718). co-core and co-core-aio **0.60.1** (cannobserv#906, cannobserv#924), after Processor went live on version 3 (CannObserv/processor#239). No contract path changes, but the default spec on the wire does. No migration. **SDK unchanged** (5.31.0): the snapshot's `info.version` is the only `clients/python/` diff. Contract: [docs/PROCESSING.md](docs/PROCESSING.md).

- **API:** a `POST /processing-requests` for `align` whose `spec` names no `algorithm_version` is stored, sent and returned with `algorithm_version: 3`, and its `spec_fingerprint` moves. No earlier version's result answers it, so the first such request over an input set already aligned runs again (**202**).
- **A spec that names version 1 or 2** is still answered by a result stored at that version. With none stored, Processor refuses it, and the refusal is cached as a verdict.
- **The alignment document** gains `start_reason` / `end_reason` and `start_located` / `end_located` on each Segment: why a boundary was refused. A read that carries the document inline (`GET /processing-requests/{id}`) shows them; Archiver doesn't model it, so no schema moves. `*_windows` and `*_agreeing` now mean something narrower: don't compare them across versions.
- **`POST /tools/preview-extraction`:** an `xpath` or `jsonpath` whose matches all have no text gives `chunks: []`, as Processor reports it. It gave one empty chunk per match, and two or more had newlines for text. No stored revision's fingerprint moves.
- **Dashboard:** the registration preview says "The selector matched no text", true of a miss and of empty matches (archiver#733). Its excerpt is the first three matches that have text, not the first three.

## v4.70.0 (2026-12-24)

[service] **SourceSpec v1 accepts `raw_bytes`, so a file with no readable text can be kept** (archiver#714 slice E, D1; cannobserv#914). co-core and co-core-aio **0.59.0**, after Processor went live on it (CannObserv/processor#245). The `algorithm` enum widens, so `schema_version` stays 1. No migration. **SDK unchanged** (5.31.0): the regenerated client moves docstrings only.

- **`raw_bytes`** reads any file as one line, `sha256:<hex of the file>`. It takes no `selector` and no `ignore_selectors`. **`[full_page, raw_bytes]` is the list for a document**: compared by its text when it has any, by its bytes when it has none.
- **Its place in the list is checked:** alone, or last after `full_page` only. Anything else is a 422, `kind: "schema"`, with the path in `errors[]`, on every route that takes a list. After a selector it would hide one that has stopped matching.
- **`POST /tools/preview-extraction`** previews it. Under `full_page`, Word and PowerPoint files, zips and images now preview as empty, not as garbage; a PDF that needs a password and a CSV that isn't UTF-8 are errors.
- **`file.media_type_mismatch`** now knows Office, zip and image extensions, on files already kept too. Two names for one type aren't flagged (`image/jpg`), nor is a `.docx`, `.pptx` or `.xlsx` served as `application/zip`, nor a `.csv` or `.xlsx` served as `application/vnd.ms-excel`.
- **`spec_position > 0` under `raw_bytes`** means the file has no readable text, not selector rot, and logs no warning.
- **Wording only:** `watch_active` is described as watched or not watched; it no longer says "paused" (archiver#714 D2).

## v4.69.0 (2026-12-23)

[both] **Retrievals over the API, and a read for one revision** (archiver#714 slice C, D4). A caller can ask for an item's source to be fetched and its raw file kept, and read what came back. Still dark: a retrieval waits `queued` until `ARCHIVER_RETRIEVAL_ISSUANCE` is set (slice F). No migration. **SDK 5.31.0** (tag `sdk-v5.31.0` after merge). Contract: [docs/RETRIEVAL.md](docs/RETRIEVAL.md).

- **`POST /info-items/{id}/retrievals`** (`create`), body optional, `refresh` to fetch again. **202** when a fetch was queued; **200** with the source's newest kept file, whoever fetched it, or, with none kept yet, the unfinished retrieval. 422 codes `no_source`, `not_extracted`, `item_archived`, `domain_suspended`.
- **`GET /info-items/{id}/retrievals`** and **`GET …/retrievals/{retrieval_id}`** (`read`): state, why it failed, the revision, and the kept `file`.
- **`GET /source-revisions/{id}`** (`read`): one revision with its `file`. No route read a revision without writing before.
- **SDK:** `request_retrieval`, `list_retrievals`, `get_retrieval`, `get_source_revision`; `RetrievalOut` and `PageRetrievalOut` are exported.

## v4.68.0 (2026-12-23)

[service] **Registering an item queues one retrieval of its source** (archiver#714 slice B, D3), watched or not. **Ships dark:** nothing is sent until `ARCHIVER_RETRIEVAL_ISSUANCE` is set in `deploy/archiver.service` (slice F). Until then rows queue, and Watcher's scheduled checks answer the ones on watched items. **Migration `714b0c5e2a17`** (expand-only: the new `retrievals` table). No API change: the routes are slice C. **SDK unchanged** (5.30.0): the snapshot's `info.version` is the only `clients/python/` diff. Contract: [docs/SCHEMA_BUS.md](docs/SCHEMA_BUS.md), `Retrieval`.

- **What queues one:** a new primary source (create, bind, swap) or `[]` specs becoming real ones. A swap or an unbind supersedes the open one. A source whose bytes are already kept gets a `kept` row and no fetch. Existing items get none.
- **What answers one:** any observation of that source whose fetch was issued after the ask, a scheduled check's included; `kept` once its bytes are persisted.
- **When on:** the `info.watch-check` command Check now sends, at most 4 open and 2 per host, held while the host is suspended, the item archived, or Watcher hasn't applied the item's announcement.

## v4.67.0 (2026-12-23)

[both] **A revision response shows the file behind it** (archiver#714 slice A, D4 and D5). A `SourceRevision`'s `content_*` fields describe the extracted text; nothing in the API said whether the original bytes were kept, where, or under which digest. No migration: `file` is derived on read, so every revision already kept has one. **SDK 5.30.0** (tag `sdk-v5.30.0` after merge). Contract: [docs/SCHEMA_SOURCES.md](docs/SCHEMA_SOURCES.md), `SourceRevision`.

- **API:** `POST` and `PATCH /source-revisions` return `file`: null until the bytes are in the permanent store, then `content_fingerprint` (raw bytes, bare hex), `uri`, `size_bytes`, `media_type` and `media_type_mismatch`.
- **`media_type_mismatch`** names both types when the URL's extension implies one kind of file and the origin served another, e.g. a `.pdf` URL that answered `text/html`. A flag only: nothing is refused. No production revision is flagged today.
- **SDK:** `SourceRevisionOut.file` (a new `KeptFileOut`), optional, so a 4.66 server's response still parses.
- **SDK fix:** `post_source_revision` returned `None` for a revision already recorded. The route answers a repeat with 200 but only declared 201, so the generated client dropped the body. Both are declared now, and it returns the existing revision.

## v4.66.1 (2026-12-22)

[service] **`processing_requests` is indexed by `info_source_id`** (archiver#690, from #687's review). InfoItem detail's Media section filters on that column on every render, and deleting an `info_sources` row cascades by it; both scanned the whole table. **Migration `924ad7aa8c33`** (expand-only: `ix_processing_requests_info_source`, one plain index). No API or behaviour change. **SDK unchanged** (5.29.0): the snapshot's `info.version` is the only `clients/python/` diff.

## v4.66.0 (2026-12-22)

[service] **`align` requests run at `algorithm_version` 2** (archiver#712). co-core **0.55.0** (cannobserv#894) narrows `align`'s short-Segment inheritance and sets `ALIGN_ALGORITHM_VERSION` to 2; Archiver moves its co-core and co-core-aio floors to it, after Processor went live on 0.55.0 (CannObserv/processor#233). No contract path changes, but the default spec on the wire does. No migration. **SDK unchanged** (5.29.0): the OpenAPI schema names no `algorithm_version`; the snapshot's `info.version` is the only `clients/python/` diff. Contract: [docs/PROCESSING.md](docs/PROCESSING.md).

- **API:** a `POST /processing-requests` for `align` whose `spec` names no `algorithm_version` is stored, sent and returned with `algorithm_version: 2`, and its `spec_fingerprint` moves. A version-1 result never answers it, so the first such request over an input set already aligned at version 1 runs again (**202**).
- **Version-1 results stay cached** under their own fingerprint and answer only a spec that names `algorithm_version: 1` explicitly. `audio_features` stays at version 1.

## v4.65.0 (2026-12-21)

[service] **A processing verdict answers a repeat again** (archiver#704, after #694). Processor now tells a give-up (`attempts_exhausted`) from a verdict (`extraction_error`) and names its build on every failure (co-core 0.54.13; CannObserv/processor#224, #225, live 2026-12-20). No migration. **SDK unchanged** (5.29.0): the regenerated route description is the only SDK diff. Contract: [docs/PROCESSING.md](docs/PROCESSING.md).

- **API:** `POST /processing-requests` answers **200** from a `failed` request whose reason is `extraction_error` and whose `processor_version` is set (a post-split verdict), on the same spec fingerprint; nothing is written. `attempts_exhausted`, every other failure, and an `extraction_error` with no `processor_version` (pre-split, possibly a give-up) still issue again (**202**). Ranking: stored, then open, then a verdict.
- **Service:** a terminal `processing_failed` records its `processor_version` on the request.

## v4.64.0 (2026-12-21)

[both] **Media preservation keeps each kept original in the permanent store** (archiver#700, option D, #693 decision 7). For media, the publication bucket was the only copy of `full`, `audio_track` and `audio_rendition`. Archiver now asks Replicator to keep each one in its permanent, content-addressed store as well, and records where. **Migration `e30ea13b876d`** (expand-only: `media_outputs.kept_uri`, nullable). **SDK 5.29.0** (tag `sdk-v5.29.0` after merge). co-core floor **0.54.13**. Contract: [docs/MEDIA.md](docs/MEDIA.md).

- **Command:** every `content.media` command naming a kept output sends `keep_originals: true`, `kept_storage_class` null (the bucket default, STANDARD). No request field and no knob: retention is the issuer's policy. A Replicator before replicator#388 decodes it away, so this ships ahead of it with no flag day.
- **API:** each `outputs[]` entry on `GET …/media-preservations/{preservation_id}` (and the POST's body) carries `kept_uri`: the permanent copy as Replicator reported it, or null. Independent of `status`.
- **SDK:** `MediaOutputOut.kept_uri`, optional, so an older server's response still parses.
- **Coverage unchanged:** a stored preservation without kept copies still answers a `refresh=false` repeat.
- **Dashboard:** the item's Media row names each output's permanent copy.

## v4.63.0 (2026-12-21)

[both] **A media preservation flags a `kind` the stored bytes contradict** (archiver#699, from the #693 review). `kind` is the caller's assertion and names `full`'s stem before the fetch; Replicator never receives it. Nothing compared the two, so a `kind: video` request on an audio URL filed `full` under a video stem and still read `stored`. No migration: the verdict is derived from the stored outputs on read, so existing rows are judged too (production's five agree). **SDK 5.28.0** (tag `sdk-v5.28.0` after merge). Contract: [docs/MEDIA.md](docs/MEDIA.md).

- **API:** `GET …/media-preservations/{preservation_id}` (and the POST's body) carries `kind_mismatch`: null, or the evidence: `full` stored as the other kind's `video/*`/`audio/*` type, or `audio_track` `not_applicable` (`source_is_audio`) under `video`. A flag only; nothing is refused or re-filed.
- **SDK:** `MediaPreservationOut.kind_mismatch`, optional, so a 4.62 server's response still parses.
- **Service:** `apply_media_stored` logs a WARNING when the first success contradicts the kind.
- **Dashboard:** the item's Media row shows a `kind mismatch` warning line.

## v4.62.0 (2026-12-21)

[service] **Media preservation honours domain suspension** (archiver#697, from the #693 review). A paused or archived Domain used to stop Watcher's schedule for its host while a media request for a URL on it was still sent. Replicator has no notion of suspension and yt-dlp is unpaced, so Archiver decides when it issues. No migration. **SDK unchanged** (5.27.0): the regenerated route description is the only SDK diff. Contract: [docs/MEDIA.md](docs/MEDIA.md).

- **API:** `POST /info-items/{id}/media-preservations` on a source whose host is suspended is a **422** with the new code `domain_suspended` (path `/info_source_id`); nothing is written. A stored or open preservation that already covers the request still answers **200**, since that sends nothing.
- **Dispatch** holds a queued preservation whose host was suspended after it queued, without blocking the rows behind it, and sends it once the host resumes. The **reaper** returns one whose command it abandons on a suspended host to `queued` instead of re-issuing it.
- **Dashboard:** such a row reads **held**, naming the host with a link to its Domain page.

## v4.61.0 (2026-12-20)

[service] **An explicit empty `source_specs` means "not extracted"** (archiver#696, from the #693 review). A URL-only item, such as a media recording Replicator fetches, can now be registered without a placeholder spec. Its source is never announceable, so it never goes out live on `info.registry` and Watcher never fetches its URL as a page, whatever its pause state. No migration. **SDK unchanged** (5.27.0): regenerated descriptions and docstrings only; `create_info_item(initial_source_specs=[])` already sent `[]`. Contract: [docs/SCHEMA_SOURCES.md](docs/SCHEMA_SOURCES.md).

- **API:** `POST /info-items` accepts `initial_url` with `initial_source_specs: []`; omitting the field with `initial_url` is still a 422. `POST /info-sources` accepts `source_specs: []`, and `PATCH /info-sources/{id}/source-specs` with `[]` clears a source to not extracted, announcing every item it backed live as revoked. Each was a 422 (`at least one spec is required`).
- **`PUT /info-items/{id}/watch-active`** on such an item is unchanged: stored and inert, not refused.
- **Dashboard:** the source page and the item's Spec column read **Not extracted**, and `[]` is no longer a stored-document finding. In the source forms, the legacy create and the registration wizard, a typed `[]` is accepted and a blank box is refused.

## v4.60.1 (2026-12-20)

[service] **Processing requests: a failed request no longer answers a repeat** (archiver#694, from the #693 review). `POST /processing-requests` used to return **200** with a request that failed `extraction_error`. Processor also sends that reason when it gives up after three child timeouts, crashes or OOM kills, so a load blip was cached as a permanent "no output". Only open and stored requests answer now (**200**, nothing written); a repeat after any failure is **202** with a new request. A real `align` miss reruns, about 1 s each. **SDK unchanged** (5.27.0): the regenerated route description is the only SDK diff. Contract: [docs/PROCESSING.md](docs/PROCESSING.md) § The cache.

## v4.60.0 (2026-12-19)

[both] **Processing requests: `POST`/`GET /processing-requests`, `content.process` to Processor, and its facts from `content.derived`** (archiver#662 slice C). Ships dark: nothing is sent until `ARCHIVER_PROCESSING_ISSUANCE` is on. Migration `6879724eef70` (expand-only: two new tables). **SDK 5.27.0** (`sdk-v5.27.0`). Contract: [docs/PROCESSING.md](docs/PROCESSING.md).

- **API:** `POST /api/v1/processing-requests` (`create`) takes `processor` (`audio_features` or `align`), `inputs` (digests: one stored `analysis-audio/1` copy, or two stored envelopes, reference then target) and an optional `spec` (co-core `FeaturesSpec` / `AlignSpec`, sent whole). **202** for a new request, **200** for one that already answers (open, stored under the same spec fingerprint, or failed `extraction_error`); **422** `kind: "domain"` with the refusal's code (`invalid_inputs`, `unknown_input`, `invalid_spec`, `invalid_command`). `GET /api/v1/processing-requests/{request_id}` (`read`) reads it back; a stored JSON output of at most 1 MiB (an alignment) comes back in `output_inline`, else `output_inline_reason` says why.
- **Bus:** one `content.process` command per request (uncapped), at most `ARCHIVER_PROCESSING_MAX_IN_FLIGHT` (default 2) open at once. `processing_complete` / `processing_failed` on `content.derived` close it, read by the new group `archiver.derived` (from `$`, no DLQ: an undecodable frame is acked with a WARNING). A command silent past 30 min when a later one is answered is abandoned, freeing its slot, and re-issued once if it was a first attempt; the reaper abandons one open past 24 h.
- **Media reaper floor:** `ARCHIVER_MEDIA_REAP_HORIZON` now floors at 16 h 10 m (was 12 h 30 m), Replicator's bound (replicator#370). The 24 h default is unchanged.
- **SDK 5.27.0:** `ArchiverClient.request_processing(processor, *, inputs, spec=)` and `get_processing_request(request_id)`; `ProcessingRequestOut` and `ProcessingOutputOut` exported. Additive.

## v4.59.0 (2026-12-19)

[both] **Media preservation: `POST`/`GET /info-items/{id}/media-preservations`, `content.media` to Replicator, and the RepSpec `purpose` key** (archiver#662 slice B, #410 Q7). Ships dark: nothing is sent until `ARCHIVER_MEDIA_ISSUANCE` is on. Migration `a696349b2223` (expand-only: three new tables). **SDK 5.26.0** (`sdk-v5.26.0`). Contract: [docs/MEDIA.md](docs/MEDIA.md).

- **API:** `POST /api/v1/info-items/{id}/media-preservations` (`create`) takes `outputs` (any of `full`, `audio_track`, `audio_rendition`, `analysis-audio/1`, each once), `kind` (`video`/`audio`, required with `full`), `info_source_id`, `refresh`. **202** for a new preservation, **200** for an existing one that already answers; **404** no item; **422** `kind: "domain"` with the refusal's code (`invalid_outputs`, `kind_required`, `no_source`, `source_not_bound`, `no_media_assignment`, `ambiguous_media_assignment`, `unrenderable`, `invalid_destination`). `GET …/media-preservations/{preservation_id}` (`read`) reads it back, one entry per requested output.
- **RepSpec:** an optional envelope key `"purpose": "media"` (absent = `revision`, unchanged). A media document is `gcs`, may use `{media.kind}` / `{media.label}`, refuses `{source_revision.*}`, and is never a replication target; `issue_for_assignment` refuses one (`media_assignment`). A revision document refuses `{media.*}`.
- **Bus:** one `content.media` command per preservation (uncapped, like `content.replicate`), at most `ARCHIVER_MEDIA_MAX_IN_FLIGHT` (default 2) open at once. `media_stored` / `media_failed` on `content.artifacts` close it (#410 §6); the reaper abandons one open past `ARCHIVER_MEDIA_REAP_HORIZON` (default 24 h, floor 12 h 30 m) and re-issues it once.
- **SDK 5.26.0:** `ArchiverClient.request_media_preservation(info_item_id, *, outputs, kind=, info_source_id=, refresh=)` and `get_media_preservation(info_item_id, preservation_id)`; `MediaPreservationOut` and `MediaOutputOut` exported. Additive.

## v4.58.0 (2026-12-15)

[both] **Off-VM machine caller: `ArchiverClient(headers=, httpx_args=)`, and the dashboard refuses an exe.dev VM token** (archiver#665, CannObserv/cli#1567). No migration, no route change. **SDK 5.25.0** (`sdk-v5.25.0`). Contract: [docs/API_KEYS.md](docs/API_KEYS.md) § Off-VM callers.

- **SDK 5.25.0:** `ArchiverClient` takes keyword-only `headers` (sent on every request, the CLI's `X-Exedev-Authorization`) and `httpx_args` (passed to `httpx.AsyncClient`, e.g. `transport=` an `httpx.AsyncBaseTransport`). Both copied; `tools.py` calls carry them too. A header named `X-API-Key` in any case, or an `httpx_args` key the client sets itself (`base_url`, `cookies`, `headers`, `timeout`, `verify`, `follow_redirects`), raises `ValueError` at construction. `repr` shows no header value. Additive.
- **Dashboard:** a request carrying `X-ExeDev-Token-Ctx` (any value) is refused with a 403 page in `get_dashboard_user`, before any read; WARNING logged without the value. The API ignores the header.
- **Docs:** D3 names the CLI as the first off-VM caller (VM token + `X-API-Key`); the minting runbook (locally signed, `ctx`, 90-day `exp`, revoked by removing its signing key).

## v4.57.0 (2026-12-15)

[both] **Information Item identifiers, after Power Map's pattern; create paused** (archiver#661, CannObserv/cli#1567 Step 5). One migration (`d3a7c1e5b9f2`). **SDK 5.24.0** (`sdk-v5.24.0`). Contract: [docs/IDENTIFIERS.md](docs/IDENTIFIERS.md).

- **Identifier types:** `GET /identifier-types` (`read`, `Page`, by slug) and `POST /identifier-types` (`admin`; 409 on a taken slug). Each type: `id, slug, entity_type, display_name, full_name, one_item_per_value, one_value_per_item, immutable, value_pattern`. Seeded with **`co_ulid`**, the WordPress post `ulid`: one item per value, one value per item, immutable, `^[0-9A-HJKMNP-TV-Z]{26}$`.
- **Identifiers per item:** `InfoItemOut.identifiers` (`[{id, type_id, type_slug, value, created_at}]`, by slug then value; `[]` when none) on every route that answers with an item, `find-info-items` included. Additive.
  - `POST /info-items` takes `identifiers: [{type_slug, value}]`, checked before any write.
  - `POST /info-items/{id}/identifiers` (`create`): 201 new, 200 when the item already holds the pair. `DELETE …/identifiers/{identifier_id}` (`create`): 204.
  - Refusals, Power Map's codes: 422 `unknown_identifier_type`, `identifier_value_invalid`; 409 `identifier_taken` (`data.holder_info_item_id`), `identifier_conflict` (`data.existing_value`; 422 within one create), `identifier_locked`.
  - `DELETE /info-items/{id}` cascades them, freeing a `co_ulid`.
- **Lookup:** `GET /info-items?identifier_type=&identifier_value=` (both or neither; an unknown slug is a 422). Combines with `archived`.
- **Create paused:** `POST /info-items` takes `watch_active`, written before the first `info.registry` announcement, so `false` reaches Watcher on that frame. Omitted keeps `null`.
- **The database holds both "one-…" rules** for every writer: the flags are copied onto each row, pinned by a composite FK, and enforced by two partial unique indexes ([docs/SCHEMA.md](docs/SCHEMA.md)).
- Nothing announces identifiers. Expand-only: two new tables the previous release's ORM never names.
- **SDK 5.24.0:** `create_info_item(identifiers=, watch_active=)`, `list_info_items(identifier_type=, identifier_value=)`, `find_info_item_by_identifier(type, value)` (the one holder or `None`; `ValueError` on several), `add_identifier`, `remove_identifier`, `list_identifier_types`, `create_identifier_type`. New exports: `IdentifierTypeOut`, `InfoItemIdentifierOut`, `PageIdentifierTypeOut`.

## v4.56.0 (2026-12-13)

[service] **`replication_commands` records what started an occasion, and who clicked** (archiver#653). One migration (`bf445569c2c5`). No API or SDK change: no route reads or writes the table, and the OpenAPI snapshot moves only its `info.version`.

- **`trigger`**: nullable `VARCHAR(20)`, `ck_replication_commands_trigger` holding `'revision'` (automatic, on a new SourceRevision) or `'manual'` (**Replicate now**). Written on every row an occasion produces, skip rows included: a refused click is still a manual occasion.
  - `NULL` means **unknown**: only rows written before this migration have it. Not back-filled.
- **`requested_by`**: nullable ULID, FK to `app_users.id` `ON DELETE SET NULL`, the operator who clicked. Set on manual rows only; an id rather than an email, so the production read role reads it.
- Expand-only: the previous release's ORM never names either column, and a NULL passes the CHECK.

## v4.55.0 (2026-12-08)

[both] **`propose-selectors` proposes for the body's media type, and each candidate names its algorithm** (archiver#2). **SDK 5.23.0**: `SelectorCandidate.algorithm`.

- **`SelectorCandidateOut.algorithm`**: `css`, `xpath`, `jsonpath` or `full_page`, the `extraction.algorithm` to pair `selector` with. The media type is resolved as `preview-extraction` resolves it. Additive: the response stays a list.
  - **HTML** gives `css`, as before, from the DOM `HtmlExtractor` selects from: matches inside `nav`, `header`, `footer`, `aside`, `script`, `style` and `noscript` are no longer proposed (they previewed to nothing), and an id or class that isn't a CSS identifier is escaped (`p.a\:b`, `#\39 lives`; it was refused).
  - **XML** (RSS and Atom included) gives `xpath`. Each step matches by `local-name()`, so a namespaced document such as Atom works. A stable `id` attribute gives `//*[local-name()='x'][@id='…']`.
  - **JSON** gives `jsonpath`: the RFC 9535 normalized path of each matching string or integer leaf, plus its `[*]` form when the path has an array index.
  - **PDF, CSV and XLSX** give one `full_page` candidate (empty `selector`, score 1.0) when the full-page text contains the description, otherwise `[]`. XML or JSON that won't parse, JSON that co-core's extractor refuses (`NaN`, `Infinity`), and a JSON leaf deeper than 256 levels give `[]`.
- **SDK**: `SelectorCandidate.algorithm` defaults to `css` for a response from an older server, which proposed CSS only.

## v4.54.0 (2026-12-06)

[both] **A browser-mode source can wait past `load` before its DOM is stored, announced on `info.registry`** (archiver#615, cannobserv#820, co-core 0.54.2). One migration (`382842b2f8d9`). **SDK 5.22.0**: `set_render(..., wait=...)`; `InfoSourceOut.wait`.

- **New column:** `info_sources.wait`, nullable JSONB, the browser wait condition: `{"kind": "networkidle"}`, `{"kind": "selector", "selector": "<css>"}` or `{"kind": "delay", "seconds": <over 0, at most 30>}`. `NULL` = no condition, so every row keeps today's behaviour. A CHECK holds it to `render = 'browser'`.
  - `fetch_discontinuities.field` gains `wait`: its before and after values are compact JSON with sorted keys, `NULL` meaning no condition.
  - Expand-only: the previous release's ORM never names the column, and the widened CHECK refuses nothing it wrote.
- **`PATCH /info-sources/{id}/render` takes `wait`** beside `render`. Omit it to keep the stored condition, send `null` to clear it. A change to `http` clears it.
  - **422** `wait_needs_browser`: a `wait` beside `http`. A condition outside the grammar (including a `delay` over 30 s, which co-core's registry Emit would accept and Replicator refuse) is a 422 on the body.
  - A wait change is a fingerprint discontinuity like a mode change: the same 409 `render_discontinuity` without `acknowledge_discontinuity`, whose `errors` name `/render`, `/wait` or both and whose `data` gains `wait_before` and `wait_after`. With it, one re-announcement and one `fetch_discontinuities` row per field that moved.
- **`InfoSourceOut.wait`**: the stored condition, canonical (only the kind's own fields), or `null`.
- **`info.registry`**: each live announcement carries `wait` beside `render` (co-core's `RegistryAnnouncementState.wait`; `null` for none), on the delta and the hourly full set alike. Watcher passes it onto `content.fetch` (watcher#486, live `1fdc3cff`), and Replicator waits for it (replicator#285). A condition unmet within Replicator's bound fails that check (`wait_timeout`) and stores nothing.
- **co-core / co-core-aio 0.54.2** (from 0.53.4). The 0.54.0 MINOR's one break (cannobserv#806's transcript word times) touches nothing Archiver imports.

## v4.53.0 (2026-11-30)

[both] **An acknowledged change to how a source is fetched is recorded durably, and readers say when a comparison spans one** (archiver#567). One migration (`7d2e4c19a567`). **SDK 5.21.0**: `list_fetch_discontinuities`.

- **New table:** `fetch_discontinuities`, one row per source a save moves: `field` (`render`, or `user_agent` once archiver#376 is built), `before_value` → `after_value`, `domain_name` (a Domain save), `changed_at` (the save transaction's start), `surface` (`api`, `dashboard`, `backfill`), and `changed_by` / `changed_by_key` as ids.
  - Empty on creation: no render flip was ever made. Expand-only: the previous release's ORM never names it.
  - Cascades with its source; a deleted user or key leaves the row with a null actor. The read role reads it whole (ids, no email).
- **`PATCH /info-sources/{id}/render` records each acknowledged change** against the calling key and its owner, in the save's transaction. Its 409, its 200 and the `fetch render mode changed` WARNING are unchanged; the WARNING gains `fetch_discontinuity_id`, `surface` and `changed_by`.
- **New route:** `GET /info-sources/{id}/fetch-discontinuities` (`read`), a standard page, newest first; 404 for an unknown source. 60 operations now, 18 `read`.
- `[sdk]` **`list_fetch_discontinuities(info_source_id, limit=None, offset=None)`** returns `PageFetchDiscontinuityOut`. Tag `sdk-v5.21.0` after merge (archiver#409).
- **`field` and `surface` are open strings on the API and in the SDK**, not enums. Today's values are the ones above, held only by the table's CHECK; a later release may add one (a header beyond `user-agent`, a new surface), so callers should tolerate a value they don't know.
- **Also in this release, outside the contract paths:**
  - The Fetch Mode card lists the source's changes with who saved each; Revision History draws a divider below each change's next revision by fetch issue time; revision detail says when a revision is the first fetched after a change, and that its difference *may* come from it.
  - A `change_detected` notification that spans a change carries a NOTE line, always on and never held, and templates get `fetch_change_note`.

## v4.52.0 (2026-11-29)

[service] **Every API key holds a scope, `read` < `create` < `admin`, and every `/api/v1` route declares the one it needs** (archiver#381). One migration (`0c6b3f1e9a27`). SDK unchanged (5.20.0).

- **New column:** `api_keys.scope varchar(16) NOT NULL DEFAULT 'read'`, held to the three by `ck_api_keys_scope`.
  - **Every existing key reads `read`.** Production's one key, `co_1afb8`, is among them, so it can no longer write.
  - The migration is expand-only: the previous release's ORM still mints keys, and they come out `read`. On Postgres 16 the constant default rewrites no table.
  - The read role can see `scope`.
- **What each scope reaches** (the 59 operations: 17 `read`, 33 `create`, 9 `admin`):
  - **`read`:** every registry GET, plus the five pure tools: the four `validate-*` and `resolve-rep-fields`.
  - **`create`:** every registry and spec write, plus the three tools that fetch a URL: `fetch-and-render`, `preview-extraction` and `propose-selectors`.
  - **`admin`:** bus triage, its two GETs included; `republish-registry-announcements`; and the two hard deletes, `DELETE /domains/{name}` and `DELETE /info-items/{id}`.
  - A route that declares no scope needs `admin`.
- **Each operation's scope is in the OpenAPI** as `x-api-key-scope`.
- **The new refusal:** a key below the route's scope gets a 403 `auth`.
  - The message is `API key scope 'read' does not allow this route; it needs 'create'`.
  - `data` is `{"required_scope", "key_scope"}`.
  - A missing key keeps its 403 with no `data`, and an unknown key keeps its 401.
  - A refused call still advances `last_used_at`.
- **The 403's description changes** on all 59 operations.
- **What callers need:** the Watcher imports (`ARCHIVER_API_KEY`) need a `create` key, and API triage on 8000 needs an `admin` key.
- **A scope is fixed once a key is minted.** To change one, mint a new key and delete the old.
- `[sdk]` **Not an SDK release.** `AuthError` already carries `.data`. The snapshot gains `x-api-key-scope`, a new 403 description and `info.version`, and `generated/` regenerates with no diff. The README says what a scope refusal's `AuthError` carries.
- **Also in this release, outside the contract paths:**
  - Settings → API keys gains a scope picker (`read` preselected; any signed-in user may mint any scope) and a Scope column.
  - The key page's docs move from `docs/PAGES.md` to the new `docs/API_KEYS.md`, which also holds the scope set.

## v4.51.0 (2026-11-28)

[both] **A per-source render mode, `http` or `browser`, carried on `info.registry`** (archiver#379). One migration (`165ea64cebdc`). **SDK 5.20.0**: `set_render` and `InfoSourceOut.render`.

- **New column:** `info_sources.render varchar(16) NOT NULL DEFAULT 'http'`, held to co-core's `RenderMode` by `ck_info_sources_render`.
  - Every existing source reads `http`. On Postgres 16 the constant default rewrites no table.
  - The migration is expand-only: the previous release's ORM still writes.
- **New route:** `PATCH /info-sources/{id}/render` takes `{render: "http" | "browser", acknowledge_discontinuity}`. `InfoSourceOut.render` returns the stored mode on every InfoSource response.
  - **A change of mode is a 409 `render_discontinuity` without the acknowledgement**, and nothing is stored. Rendered bytes differ from HTTP bytes for the same URL, so the first revision after a change reads as a content change. `data` names:
    - `render_before` and `render_after`;
    - the `info_item_ids` the change would re-announce;
    - the latest revision's `latest_source_media_type`;
    - `not_fetchable_media_type`, when a change to `browser` meets a non-HTML type. Replicator closes such a document `not_fetchable`. This is a warning, not a refusal.
  - **With the acknowledgement**, the change is stored, every item the source backs is re-announced with its generation bumped, and a WARNING `fetch render mode changed` names the source and the items.
  - **Saving the current mode** is a 200 that announces nothing. A mode outside the two is a 422.
- **The wire:** `info.registry` carries `render` beside `active`, never inside `source_specs`.
  - **`http` is announced as `null`**, so every existing frame is unchanged byte for byte, and no hourly full set moves Watcher's stored mode.
  - **Only `browser` puts a value on the wire.** Watcher (watcher#414) and Replicator (replicator#63) announced support first, as co-core's issuer MUST requires.
  - Both the delta and the snapshot use `wire_render`.
- **No source changes mode in this release.** Every source stays `http` until an operator flips one.
- **The preview tools say plainly that they fetch over HTTP only:** `preview-extraction`, and `fetch-and-render`, whose `render=True` stays a 501 with a new message. Archiver has no browser, so on a `browser` source either tool can show the empty shell. The old "#3" reference was watcher#3 (now replicator#63), not this repo's MCP-server issue. `FetchAndRenderResult.screenshot_url`'s description changes too.
- `[sdk]` **5.20.0:**
  - `set_render(info_source_id, render, *, acknowledge_discontinuity=False)` raises `Conflict` on an unacknowledged change.
  - The generated `InfoSourceOut` gains `render`, and `InfoSourceRenderPatch` is new.
  - `fetch_and_render`'s docstring and the regenerated tool docs change.
  - Tag `sdk-v5.20.0` after the merge (archiver#409).
- **Also in this release, with no contract path:** the source page's Fetch Mode card (warn-then-confirm), and the #376 design's D5 note on where its refusal goes now.

## v4.50.0 (2026-11-28)

[service] **The `source_revision.*` vocabulary is co-core's, and it gains `month`, `day` and `day_unpadded`** (archiver#529, cannobserv#703). No migration. SDK unchanged (5.19.0).

- **Accepted now:** a RepSpec `path_template` may name `{source_revision.month}` (`%m`), `{source_revision.day}` (`%d`) and `{source_revision.day_unpadded}`, all in UTC. That holds on `POST /rep-specs`, `PATCH /rep-specs/{id}`, `POST /tools/validate-rep-spec` and at assignment. They used to be refused as unknown keys. `month_name` stays refused, because it follows the host locale.
- **The unknown-key refusal lists eleven names.** The message is unchanged up to the list: `source_revision.<key> is not a value the renderer supplies; the source_revision namespace holds [...]`.
- **No destination moves.** The occasion values are now co-core's `SourceRevisionVars.rendered()`. Every key renders the same bytes as before for every four-digit year. This was checked over every production `source_revisions` row, with production's assigned RepSpec rendered through both renderers: 123 rows, 0 differences [measured 2026-11-28]. The one split is `date_label` below year 1000, where co-core's unpadded `%Y` wins over the `isoformat()` Archiver used to call. No capture carries such a year, and production's template doesn't name `date_label`.
- **The canonical `infoitem_revision` layout is read from co-core** (`StorageConfig.defaults()`) in the tests, and `docs/SCHEMA.md` points to it. Archiver kept no copy in `src/`. The stored RepSpec is data and isn't rewritten.
- `[sdk]` Not an SDK release: the OpenAPI snapshot doesn't name the occasion vocabulary. Only its `info.version` moves, and `generated/` regenerates with no diff.
- Also in this release, with no contract path: the RepSpec create form's hint lists the eleven keys.

## v4.49.2 (2026-11-27)

[service] **`POST /tools/fetch-and-render` answers 422 `target_unreachable` for an unreachable target, not 500** (archiver#561, closing #445's open question). No migration. SDK unchanged (5.19.0): the regenerated client and the hand-written `fetch_and_render` wrappers move docstrings only.

- **A failed fetch is a 422.** That covers a DNS failure, a refused connection, a timeout, and a TLS error that outlasts the retries. The answer is `kind="domain"`, with `target_unreachable` at `/url`. Its message is the transport error's text, or the error class's name when that's empty (`ReadTimeout`).
  - It used to be a 500 `kind="server"` with a traceback in the journal.
  - `preview-extraction` and `propose-selectors` already answered this way (#473), so all three tools now agree.
- **A target that answers keeps the 200,** whatever the status. A 404 or a 403 bot challenge is still a 200 with `status_code` in the body. The route gets no `target_http_error`: it's the raw inspection tool.
- **`render=True` is still a 501,** returned before any fetch.
- Also in this release: `preview-extraction`'s description no longer says it composes `fetch_and_render`. It has fetched through the 2xx gate since #473.

## v4.49.1 (2026-11-27)

[service] **co-core 0.38.0 → 0.53.4, which relocks soupsieve 2.10 → 4.1.3** (archiver#454, closing #507 and #445). No migration. Routes, schemas and `archiver-client` are unchanged, so there's no SDK bump. Only the OpenAPI snapshot's `info.version` moves.

- **A TLS error while reading the target's answer is a 422, not a 500** (cannobserv#597, archiver#445). The example is `DECRYPTION_FAILED_OR_BAD_RECORD_MAC`. It used to escape as a raw `ssl.SSLError`. It now arrives as `httpx.ReadError`, and the GET retries it up to three times.
  - **`preview-extraction` and `propose-selectors`:** if the error persists, both answer **422** `kind="domain"`, with `target_unreachable` at `/url`. Its message is OpenSSL's text, which varies by build.
  - **`fetch-and-render`:** it still answers 500 when the error persists. A one-off error is retried on all three routes.
- **soupsieve 4.1.3 fixes the Dependabot alerts for GHSA-mmhr-3c5m-f64f** (high), GHSA-8jvp-3x96-xpqw and GHSA-f3mv-fm3p-593v (cannobserv#667, archiver#507).
  - **Two `:has()` forms are now refused,** following CSS's strict rules (soupsieve 3.0): a complex selector inside `:has()` (`div:has(p a)`), and a `:has()` nested in another. Both get the same 422 at `/extraction` as any uncompilable selector. No production spec uses `:has(`.
  - **Selectors no longer descend into a `<template>`.**
- **Extraction output is unchanged:** all 22 production sources' bodies give the same preview fingerprint and chunk count on both locks.
- **The RepSpec alias error quotes co-core's new pattern text** (cannobserv#763). A refused `credentials_alias` now quotes the pattern as `…[a-z0-9-]*(?![\s\S])`, where it read `…$`. That holds wherever a RepSpec is validated: `POST /rep-specs`, `PATCH /rep-specs/{id}`, `POST /tools/validate-rep-spec`, `POST /info-items/{id}/rep-spec-assignments` and the dashboard's RepSpec forms. The same values are accepted and refused.
- **The replicate issuer's Emit refuses an alias off `<provider>-<role>`, or one naming another provider** (cannobserv#495). The RepSpec save already refuses both. One that reached issuance anyway would be a `skipped` command with reason `unsupported_command`, not an error.
- **Nothing else moves in `uv.lock`.** redis stays 7.4.1.

## v4.49.0 (2026-11-24)

[service] **The occasion key `source_revision.date` is now `source_revision.date_label`** (archiver#523, cannobserv#703). Migration `e4897ee850d9`. SDK unchanged (5.19.0). No destination moves: the key renders the same `YYYY-MM-DD` (UTC) bytes under its new name.

- **Refused at validation:** a RepSpec whose `path_template` says `{source_revision.date}` is a 422 `kind="schema"` on `POST /rep-specs`, `PATCH /rep-specs/{id}`, and at assignment. The error is at `/path_template`, and its message names the closed vocabulary: `source_revision.date is not a value the renderer supplies; the source_revision namespace holds [...]`, a list that includes `date_label`. No alias is kept: `date_label` is the shared storage vocabulary's name for this string, and the vocabulary gives one name to each spelling.
- **Migration `e4897ee850d9`** rewrites the exact token `{source_revision.date}` to `{source_revision.date_label}` in every RepSpec's `document.path_template`, draft or assigned, and stamps `updated_at`. `date_segment` and `datetime_time_segment` are untouched, as is every other key of the document. For assigned (frozen) documents, this is the second recorded exception to #83's freeze (the operator granted it on 2026-11-17), with the same shape as `70f32f641751`: the rendered output is byte-identical. #164's count: it rewrites **0** RepSpecs: 0 of production's 1 (which is assigned) and 0 of `archiver_dev`'s 3 (all assigned) [measured 2026-11-24]. Downgrade reverses the rewrite.
- `[sdk]` Test only: `clients/python/tests/test_rep_spec_methods.py`'s mocked fixture uses the new key. No SDK code, type or method changed, so `archiver-client` stays at 5.19.0 and this is not an SDK release. The OpenAPI snapshot doesn't name the occasion vocabulary: only its `info.version` moves to 4.49.0, and `generated/` regenerates with no diff (`client-drift`).
- Also in this release, with no contract path: the RepSpec create form's hint lists `date_label`.
- `[sdk]` Docs and process only, after this release (archiver#409): **SDK releases are tagged `sdk-v<version>`**, so a consumer off this VM can pin one: `archiver-client = { git = "https://github.com/CannObserv/archiver", tag = "sdk-v5.19.0", subdirectory = "clients/python" }`. A tag is annotated and marks the commit on `main`'s first-parent line that set the version, which is the PR's merge commit (`sdk-v5.19.0` marks `dce5e3f9`). It is never moved. `scripts/sdk_tag.py tag --push` makes it after a bump merges. CI's `changelog` job then fails every later PR until it exists. `clients/python/README.md` documents the install and the convention. No SDK code, type or method changed, so `archiver-client` stays at 5.19.0, and nothing deploys.

## v4.48.0 (2026-11-24)

[both] **A DLQ entry id past year 9999 no longer breaks listing or discard** (archiver#401). No migration. SDK 5.19.0.

- **`DeadLetterOut.dead_lettered_at` is `datetime | null`** on `GET /tools/dead-letters/{dlq}`. Still required; null when the entry id's millisecond half is past 9999-12-31T23:59:59.999Z, which Redis accepts and `datetime` cannot hold. The `entry_id` is the way back to the journald line then. One such entry used to 500 the whole listing, and the Bus triage screen with it.
- **Discard and reprocess settle such an entry.** Both computed the time for their log line before the `XDEL`, so the entry could not be removed through archiver. `Discarding dead letter` and `Reprocessed dead letter` no longer carry `dead_lettered_at`: their `entry_id` holds it.
- **The queue sticks.** An auto id must exceed the stream's last id, and `XDEL` does not lower it, so every later dead letter on that queue is past 9999 too. Each lists with a null time and discards normally. Resetting the last id (`XSETID`) is broker's operation, not archiver's ([BUS_TRIAGE.md](docs/BUS_TRIAGE.md#an-id-past-year-9999)).
- **SDK 5.19.0:** the generated `DeadLetterOut.dead_lettered_at` is `datetime.datetime | None`. A typed caller now needs a None check. No method changes. A 5.18 SDK parses a listing with no such entry as before; on one with, it raises a `TypeError` where the server used to 500.
- Also in this release, with no contract path: the Bus triage screen shows "time past year 9999" for such an entry.

## v4.47.0 (2026-11-18)

[service] **The authoring tools refuse a non-2xx fetch** (archiver#473). No migration. SDK unchanged (5.18.0): the regenerated client moves docstrings only (#473, #528); no type, method or status model changed.

- **`POST /tools/preview-extraction`**: a target that answers a non-2xx (any status outside 200-299, a body-less 304 included) is a 422 `kind="domain"` with the new `code` `target_http_error`, `path` `/url`, and `data` `{status_code, challenge}`. The message names the status: `target answered HTTP 403 Forbidden (Cloudflare bot challenge)`. Nothing is extracted from the error page. It used to be a 200 with the error page's chunks and fingerprint, or none. `challenge` is true when the response carries `cf-mitigated: challenge`. The hint is advisory: archiver doesn't get past bot challenges.
- **`POST /tools/propose-selectors`** gains the same two 422s, so it now documents error codes: `target_unreachable` (a transport error, an unhandled 500 before) and `target_http_error` (it used to propose selectors from the error page).
- `POST /tools/fetch-and-render` is unchanged: it returns `status_code` to its caller.
- `[both]` Docstrings only (archiver#528): `PATCH /info-items/{id}/rep-spec-assignments/{aid}`, its `InfoItemRepSpecPublicUrlPatch` body and the SDK's `patch_source_revision_cache` no longer say Replicator calls them, and `SourceRevisionCreate` no longer gives Watcher as its example client. No cohort service calls this API (#513): they are an operator's or an external caller's manual write-back. The routes stay.
- Also in this release, with no contract path: the register wizard's preview card renders one status line for a refused fetch, with no "Retrieval successful." (#473), and register step 2 stacks the spec editor under the suggestions, with a long selector chip wrapping inside itself (#484).

## v4.46.1 (2026-11-17)

[service] **No `/api/v1` request holds a transaction across an outbound wait** (archiver#521). No migration. SDK unchanged (5.18.0): no route, schema or status changes.

- **`require_api_key` commits its `last_used_at` write.** It used to flush and leave the transaction open for the whole request, holding the key's row lock across Power Map, fetch and broker waits. That serialized concurrent same-key requests, and the stamp was rolled back on every route that never commits. `last_used_at` now advances on reads too.
- **`PUT /info-items/{id}/org`** ends its read of the item before the Power Map call. An unknown item is still a 404.
- Also in this release, with no contract path: the app engine pre-pings each pooled connection, so a Postgres restart with archiver up costs no request (archiver#510).
- `[sdk]` Docs only, after this release (archiver#513): `clients/python/README.md` no longer says Watcher and Replicator path-install the SDK. No cohort service depends on it, so the install note now says so. No SDK code, type or method changed, so `archiver-client` stays at 5.18.0, and nothing deploys.

## v4.46.0 (2026-11-11)

[both] **Viewport capture, slice C: a per-source capture policy, captures on new revisions, and a capped re-issue** (archiver#380, operator decisions D2/D3). Migration `c4a9e1f07d2b`. SDK 5.18.0. Nothing changes for a source until a policy is set: with none, Capture now sends the same default as before and no revision triggers a capture.

- **`info_sources.capture_policy`** (JSONB, `NULL` = no policy): `{viewport: {width, height}, full_page, wait, on_revision}`, validated against Replicator's limits (each side `1..4096`; `wait` `null` / `networkidle` / `selector` / `delay` up to 30 s), unknown keys refused, stored with every default filled. Judged by the stored-document sweep. Expand-only.
- **API**: `PATCH /info-sources/{id}/capture-policy` with `{capture_policy}` sets it (replaced whole) or clears it (`null`); 422 on an invalid policy, 404 for an unknown source. `InfoSourceOut` gains `capture_policy` (additive). **SDK**: `set_capture_policy(info_source_id, policy)`.
- **Every capture sends the source's policy** (viewport, `full_page`, `wait`), or the default.
- **Per-revision trigger** (D3, opt-in): a new revision of a source whose policy sets `on_revision` issues a capture in the revision's transaction, on both write paths (`content.revisions` and `POST /source-revisions`); never on a redelivery, never while a capture is open. A stored policy that no longer validates captures nothing and lets the revision land.
- **`capture_commands`** gains `source_revision_id` (FK `source_revisions`, `SET NULL`; the revision that triggered it), `reissue_of` (self FK, `SET NULL`) and `attempt` (default 1, `CHECK >= 1`).
- **Reaper re-issue** (Replicator's C2): a capture silent past 1 h is abandoned and, in the same transaction, re-sent with exactly what it sent under a fresh `command_id`, up to 2 times, for any occasion. Not while `ARCHIVER_CAPTURE_ENABLED` is off, nor once the source has a newer command. Terminal failures are not re-issued.
- **Dashboard**: a Capture Policy card on InfoSource detail (`POST /dashboard/info-sources/{id}/capture-policy`) states and edits the policy. The Viewport Capture card says what each command sent, why (on demand, or the new revision it accompanies), and its attempt.

## v4.45.0 (2026-11-11)

[service] **Viewport capture, slice B: captures are kept with `content.persist`** (archiver#380; Replicator's capture contract C3). Migration `bbeca5a6f31e`. SDK unchanged (5.17.0): no API route or schema changes. Gated by the existing `ARCHIVER_PERSIST_ISSUANCE`, which has been on in production since #283.

- **`persist_commands`**: `source_revision_id` becomes nullable beside a new `capture_command_id` (FK `capture_commands`, `CASCADE`). The CHECK `ck_persist_commands_one_occasion` requires exactly one. Existing rows all carry a revision; expand-only.
- **`capture_commands.persisted_at`**: the minimum `blob_persisted` time for the capture's digest, `source_revisions.persisted_at`'s rule. Indexed by `content_fingerprint`.
- **Issuance**: applying `capture_stored` issues one persist in the same transaction, with the fact's `content_fingerprint`, `blob_uri` and `media_type` verbatim. It follows the same one-open-per-digest rule and adopts bytes already kept. Nothing is issued past `blob_expires_at`.
- **Catch-up**: the reaper's timer issues for every stored, unpersisted, unexpired capture with no open persist for its digest, capped at `1 + MAX_REISSUES` commands per digest. This covers a lost or failed persist and every capture stored before this release.
- **Writeback**: a `blob_persisted` success stamps `persisted_at` on every revision *and* every capture carrying its digest.
- **Dashboard**: a kept capture's card reads *Kept permanently, since …* in place of its expiry.

## v4.44.0 (2026-11-10)

[service] **Viewport capture, slice A: Capture now via `content.capture`** (archiver#380; its flip unblocks the Archiver half of CannObserv/broker#116). Migration `b10b1ce04a49` adds the table `information.capture_commands`. SDK unchanged (5.17.0): no API route or schema is added (dashboard only). **Ships dark:** `ARCHIVER_CAPTURE_ENABLED` is commented out in `deploy/archiver.service` until its flip, so there is no card, both routes 404 and nothing is enqueued.

- **`capture_commands`**: one row per command (`command_id` PK, `info_source_id` FK `CASCADE`, `requested_by` → `app_users.id` `SET NULL`). What was sent (`url`, viewport, `full_page`, `wait`) and, from the first `capture_stored`, what came back (`content_fingerprint`, `blob_uri`, `media_type`, `size_bytes`, image size, `final_url`, `captured_at`, `blob_expires_at`); `reason` / `detail` / `status_code` on failure. States `requested` → `stored` | `failed` | `abandoned`. Empty on creation; expand-only.
- **Issuance**: `ContentCaptureCommandEmit` outboxed with its row, a fresh `command_id` per click, the fixed profile 1280×800, `full_page: true`, no wait. One open command per source. `content.capture` is never capped or trimmed.
- **`capture_stored` / `capture_failed`** on `content.artifacts` now close their command by `command_id`: the first success is kept, a success outranks a failure, `reason` is opaque, an unknown `command_id` is ack + WARNING. They took the foreign-event ack since #397.
- **Reaper**: a capture open past 1 h is `abandoned` (`no_fact_before_horizon`); nothing is re-issued.
- **Dashboard**: the Viewport Capture card on InfoSource detail, `POST /dashboard/info-sources/{id}/capture-now` and `GET …/capture` (the card's poll). Metadata only, no image. Captures expire with Replicator's temp store; keeping them is slice B.

## v4.43.2 (2026-11-10)

[service] **Schema hygiene: org-owned `$id`s, fallback wording, writer-less providers refused, no 500 on a malformed RepSpec** (archiver#373 items 1–3, #153, #386; epic #359). No migration. `archiver-client` stays at 5.17.0: the generated docstrings and the OpenAPI snapshot's descriptions and `info.version` change, no type or method does.

- **`$id`** (D1): the seven schemas under `src/core/*_schema/` move from `https://watcher.exe.xyz/schemas/…` to `https://cannabis.observer/schemas/archiver/<kind>/v1.json`. An identifier only: nothing resolves it.
- **RepSpec version** (D2): no `schema_version` key in the document. The version is `rep_specs.schema_version` (`RepSpecOut.schema_version`), and the envelope's `description` says so.
- **SourceSpec wording** (D3): extra specs are fallbacks, tried in order; the first whose extraction is non-empty wins. `InfoSourceCreate.source_specs` and `SourceRevisionOut.spec_position` descriptions change; behaviour does not.
- **#153, tightening:** `gdrive`'s `folder_id` and `ia`'s `collection` leave their v1 sub-schemas, edited in place: a provider sub-schema holds object options, never a destination container. Production held 0 `gdrive`/`ia` RepSpecs; the stored-document sweep read 0 invalid before and after.
- **#153, refusal:** `POST /rep-specs` refuses `gdrive` and `ia` with a 422 `kind="domain"`, `code="provider_unwritable"` at `/provider`. Both assignment writers refuse a stored one the same way, at `/rep_spec_id` and `/initial_rep_spec_assignments/<i>/rep_spec_id`. One list, `UNWRITABLE_PROVIDERS` in `src/core/replication/providers.py`, for the API and the dashboard.
- **#386:** a non-string `provider`, a non-string `required_fields` entry or a non-object document is a finding, not a raise. `POST /tools/validate-rep-spec` answers 200 `valid: false`, and create and PATCH a 422, where each was a 500.

## v4.43.1 (2026-11-09)

[service] **`DELETE /info-items/{id}` stops telling operators to remove the WatchedItem by hand** (archiver#372, epic #359). Watcher deletes the WatchedItem on the `revoked` tombstone, and its own DELETE 409s on a reconciled item, so the advice was stale and impossible. The route's WARNING on deleting an item Watcher reported on is gone with it; status code and behaviour are unchanged. `archiver-client` stays at 5.17.0: only the generated delete function's docstring and the OpenAPI snapshot's description and `info.version` change.

## v4.43.0 (2026-11-09)

[both] **InfoItem tags (archiver#362, epic #359 A6).** Migration `1dfb05407e1e` adds `information.info_items.tags text[] NOT NULL DEFAULT '{}'`; every existing row reads `'{}'`. Expand-only. SDK **5.17.0**. Nothing announces: tags never go on the bus, so the deploy writes no `changes_outbox` rows.

- **One tag rule** (D2), `normalize_tags` in `src/core/services/info_item_tags.py`, used by the API, the dashboard and the importer: strip; refuse an empty tag, one over 255 characters, or one holding a comma or control character; keep case; de-duplicate exactly; at most 32 per item. Stored sorted.
- **API** (D3): `InfoItemOut.tags` (a list, `[]` when none; defaulted, so an older server's response still parses). `PUT /api/v1/info-items/{id}/tags` with `{"tags": [...]}` replaces the whole set and answers with `InfoItemOut`; a rule violation is a 422 naming each tag by `/tags/<i>` (`/tags` for the count), an unknown item a 404. Allowed on an archived item. `POST /info-items` and list filtering are unchanged.
- **SDK 5.17.0:** `set_tags(info_item_id, tags)`.
- **Dashboard** (D4): a Tags row in the InfoItem Overview, with removable chips and a comma-separated add (`POST /dashboard/info-items/{id}/tags`, `…/tags/remove`). Add and remove lock the item row `FOR NO KEY UPDATE`.
- **Composer** (D5): `load_item_facts` fills `ItemFacts.tags`, so a subscription with `include_tags` gains a `TAGS:` line. The preview's canned item carries tags.
- **Importer** (D6): `python -m src.core.tools.import_watcher_item_tags --base-url … [--dry-run]` reads Watcher's export on stdin and fills `default_tags` through `set_tags` where Archiver's item has none. An item already tagged in Archiver is `differs`; one Archiver lacks is `missing`. Any tag breaking the rule refuses the file. Prints item ids and counts only. The real import waits for Watcher's re-export after CannObserv/watcher#377 and #378 (D7).

## v4.42.0 (2026-11-08)

[service] **Check-now via `info.watch-check` (archiver#370, epic #359 A11).** Migration `3f57fd148898` adds three columns to `information.watch_status` and the table `information.watch_check_commands`. SDK unchanged (5.16.0): no API route or schema is added (D7, dashboard only). **Ships dark:** `ARCHIVER_WATCH_CHECK_ENABLED` is commented out in `deploy/archiver.service` until flip F4, so there is no button, both routes 404 and nothing is enqueued.

- **`watch_status` stores the C-c levels** (D1): `last_full_fetch_at`, `health_reason`, `health_status_code`, written by `apply_watch_status` as levels (a frame without them writes `NULL`). Existing rows fill on Watcher's next periodic republish. Nullable, no backfill; expand-only.
- **`watch_check_commands`** (D2): one row per click (`command_id` PK, `info_item_id` FK `CASCADE`, `requested_at`, `requested_by` → `app_users.id` `SET NULL`, `created_at`, `rejected_reason`, `rejected_at`). Written in the transaction that outboxes the command. Empty on creation.
- **`check_rejected`** on `info.watch-events` now closes its command by `command_id`, first write wins (D3); an unknown `command_id` is ack + WARNING, never the DLQ. It was acked and dropped.
- **Dashboard:** `POST /dashboard/info-items/{id}/check-now` and `GET …/watch-check` (the block's poll). One open command per item (D4); the state ladder rejected → done → no answer yet → pending (D2). `ARCHIVER_WATCH_CHECK_TIMEOUT_SECONDS` (default 900) sets "no answer yet" (D5). `info.watch-check` is never capped or trimmed.

## v4.41.0 (2026-11-02)

[service] **`info.watch-events` consumer, shadow log, drain and error reminders (archiver#369, epic #359; carries #399).** Migration `01193055fc9c` adds `information.notification_dispatches`. SDK unchanged (5.16.0): no route or schema is added or reshaped; the dead-letter routes' regenerated docstrings name the third queue. **Ships dark:** `ARCHIVER_NOTIFY_CUTOVER_AT` is unset, so every row is shadow and nothing is sent until F3.

- **`notification_dispatches`**: one row per (fact, matching subscription), plus one per error reminder; both the shadow log and the dispatch outbox. Unique on (`event_id`, `subscription_id`, `reminder`) and on `idempotency_key` (`archiver:{event}:{subscription_id}:{event_id}`). `subscription_id` is `SET NULL`; `info_item_id` has no FK. Expand-only, empty on creation; no `changes_outbox` rows.
- **Group `archiver.watch-events`** (consumer `archiver-watch-events-1`, created at `0`, behind the same gates as `archiver.revisions`) composes each fact per subscription at consume and acks after the commit. Unknown item → ack + WARNING; `check_rejected` → ack; malformed item id → `info.watch-events.dlq`.
- **The cutover instant T** decides `shadow` vs `send` by the fact's `occurred_at`. T without the Notifier gate, or not a UTC instant, refuses startup.
- **The drain** sends `pending` rows through `dispatch_composed`, retries only what Notifier may not have recorded, under the same key, and never redelivers. A deleted or inactive subscription's row is `skipped`.
- **Error reminders** every 15 min, timed from the episode's rows (`ARCHIVER_ERROR_RENOTIFY_INTERVAL`, default 24h); retention prunes terminal rows past 90 days.
- **#399:** `bus_health.OWNED_GROUPS` gains the group, so `TRIAGE_DLQS` is three queues; the pin test is renamed `test_triage_dlqs_are_the_three_queues_broker_grants_xdel_on`.
- **D7:** the sandbox caps `range()` at 1 000 and a render at 64 KiB.
- **Dashboard:** `/dashboard/notifications/log`.

Details: [docs/NOTIFICATIONS.md](docs/NOTIFICATIONS.md#dispatch-on-events-archiver369).

## v4.40.0 (2026-10-30)

[service] **Notification composer, preview and test-send (archiver#367, epic #359).** SDK unchanged (5.16.0): no route or schema is added or reshaped. The only API change is the **value** of `dashboard_url`.

- **`dashboard_url` now points at the dashboard page:** `{ARCHIVER_PUBLIC_BASE_URL}/dashboard/info-items/{id}`. Before, it was `…/info-items/{id}`, a 404 under the configured origin.
  - `ARCHIVER_PUBLIC_BASE_URL` is now read as an **origin**, `http(s)://host[:port]`, with any trailing `/` dropped.
  - A value with a path, query, fragment or userinfo yields `null`, the same as unset.
  - `deploy/archiver.service` sets `https://co-registrar.exe.xyz`.
- **The composer** (`src/core/notifications/`) is ported from Watcher `3ba20be`, with the default text word for word.
  - Every render is sandboxed, with bounded `*`/`**`. The context is built only from documented variables.
  - A failing custom template falls back to the event's default, never to raw template source.
- **The change diff** reads both texts from `gs://co-gcs-processor` only, through the `processor-text-reader` unit credential. Each read is capped and hash-checked. A missing key leaves diffs unavailable and refuses nothing.
- **Dashboard:**
  - the subscription form gains per-block Jinja title/body fields with a live strict preview;
  - the edit page gains a test-send that makes one Notifier dispatch, with the composed text passed as variables;
  - neither has an API route.

Nothing dispatches on events yet: that's #369. Details: [docs/NOTIFICATION_COMPOSER.md](docs/NOTIFICATION_COMPOSER.md).

## v4.39.0 (2026-10-28)

[both] **Notification subscriptions: who hears which events, and how (archiver#363, design D3/D5, item A7).** Migration `c4d81f6a2e07` adds `information.notification_subscriptions`. SDK 5.16.0. Nothing sends or publishes yet: composition is #367, dispatch #369.

- **`notification_subscriptions`** replaces Watcher's `notification_templates`. Each row holds:
  - `title` (≤100);
  - `scope` (`global`/`domain`/`item`), with a CHECK that ties it to exactly its ref: `domain_id` (FK `domains.id`, **`RESTRICT`**) or `info_item_id` (FK, `CASCADE`);
  - `events` (a non-empty subset of `change_detected`, `watch_error`, `watch_recovered`);
  - `content_config` (JSONB; `NULL` means all defaults);
  - `remote_channel_id` (ULID-shaped, `NOT NULL`);
  - `is_active`;
  - `imported_watcher_id` (unique; the importer's key).

  Watcher's `channel_hint` is dropped. The migration is expand-only and creates an empty table.
- **Matching** is `subscriptions_for(session, info_item_id, event)` in `src/core/services/notification_subscriptions.py`. It follows Watcher's rule: every active subscription whose events hold the event, across the **union** of global scope, the announcing source's host's Domain row, and the item itself. There is no override and no channel dedup.
  - An item with no active binding, or on a host with no Domain row, hears only global and item scope.
  - Archive, pause and suspension filter nothing.
- **`GET`/`POST /notification-subscriptions`, `GET`/`PATCH`/`DELETE /notification-subscriptions/{id}`.**
  - The list filters on `scope`, `domain` (a hostname), `info_item_id` and `is_active`, and keeps the usual page shape, with a 422 over 500.
  - The scope and its ref are fixed after create. `PATCH` refuses them, and also refuses `imported_watcher_id`.
  - `PATCH` replaces `content_config` whole; `null` restores the defaults.
  - A ref that doesn't fit the scope, or that names no row, is a 422 on that field. A duplicate `imported_watcher_id` is a 409.
- **Validation is at write time and stricter than Watcher's:**
  - `ContentConfig` refuses unknown keys at every level, including Watcher's two retired ones;
  - override keys must be known events;
  - `diff_snippet_lines` must be 1-200, and the toggles must be strict booleans;
  - `title_template`/`body_template` must parse in Jinja's `SandboxedEnvironment` (syntax only). A failure is a 422 naming the field and the error.
- **`DELETE /domains/{name}`** also 409s while subscriptions name the Domain row, and the message names their count beside any InfoSources.
- **SDK 5.16.0** adds `list_notification_subscriptions`, `get_notification_subscription`, `create_notification_subscription`, `update_notification_subscription` and `delete_notification_subscription`. The create and update wrappers raise `ValueError` before any call when a key isn't in the body model, because the generated `from_dict` would drop it silently and a re-scope would answer 200 unchanged. `delete_domain`'s docstring names the new 409. All additive.
- **`audit_stored_documents`** sweeps `content_config` as kind `notification_content`.
- **Importer** (operator-run): `python -m src.core.tools.import_watcher_notification_templates` works through the SDK.
  - It is keyed by Watcher's template id: it creates a subscription if absent and reports `differs` without overwriting.
  - `--channel-map WATCHER_ID=ARCHIVER_ID` is repeatable, and `--dry-run` is available.
  - It refuses the whole file on an unmapped or null channel, an unknown domain or item, or any unknown content key other than the two retired ones, which it drops.

## v4.38.0 (2026-10-28)

[both] **Temporal profiles: one per InfoItem, executed by Archiver (archiver#365, design D5/D7).** Migration `b7e3c95a1f20` adds `information.temporal_profiles`. SDK 5.15.0.

- **`temporal_profiles`**, keyed by `info_item_id` (FK, `ON DELETE CASCADE`). It holds Watcher's fields (`profile_type` event/seasonal/deadline, `reference_date` or an inclusive `date_range_start`..`date_range_end`, `rules`, `post_action` reduce_frequency/deactivate/archive, `is_active`) plus the current result: `resolved_interval` for the UTC day `evaluated_on`, and `fired_at`. Expand-only and empty, so the deploy announces nothing.
- **The profile is the top cadence tier** (C-e: profile → item → domain). It **overrides** the tiers below rather than taking the minimum, so it can slow an item as well as speed one up. The resolver reads the **stored** result and never the clock, so the hourly snapshot replays exactly what the last delta announced, at its generation. Only a profile write and the daily boundary recompute it, and each announces only when it moved.
- **Semantics are Watcher's** (`cadence.py` at `127eeee`): event and deadline apply through the reference date inclusive, the smallest covering `days_before` wins, and seasonal applies on its range inclusive with its one rule. The post-action fires the day after the window, once.
- **`GET` / `PUT` / `DELETE /info-items/{id}/temporal-profile`.** `PUT` is a whole-document create-or-replace that returns `TemporalProfileOut`, evaluated for today (UTC). It validates what Watcher never did, as 422 envelopes with paths:
  - type ↔ date fields, and `start <= end`;
  - a seasonal profile takes exactly one rule, without `days_before`;
  - `days_before` is an integer ≥ 0, with no duplicates;
  - intervals use WatchSpec v1's grammar and must be greater than zero;
  - **a window that has already ended is refused**, because every accepted write clears `fired_at` (re-arm).
  A missing item, or a missing profile on `GET`/`DELETE`, is a 404. On an unannounceable item the profile is stored and nothing is emitted (#167).
- **Daily boundary** (`archiver-temporal-boundary.timer`, 00:05 UTC, `Persistent=true`; `python -m src.core.tools.temporal_boundary`). It recomputes every profile for the UTC day, one transaction per item, and is idempotent per day.
  - **Post-actions fire regardless of the item's pause, archive or host state:**
    - `deactivate` sets `watch_active=false`;
    - `archive` goes through `info_item_lifecycle.archive_info_item`;
    - `reduce_frequency` writes the item's own `interval: "1d"`, but only when its base (item → domain, profile excluded) is faster than 1d. It never speeds an item up, and there is no throttle-floor column.
  - On the boundary day the item announces once, with its final state.
  - A row that fails validation is skipped with a WARNING naming it.
  - `--today` is for disposable databases only; against production any other date exits 2.
- **The domain default-cadence fan-out** now skips an item whose profile wins.
- **SDK 5.15.0:** `get_temporal_profile`, `set_temporal_profile(info_item_id, profile)` and `delete_temporal_profile` are new. `upsert_domain`'s docstring no longer calls `min_interval_seconds`/`default_watch_spec` dark. All additive.
- **Importer** (operator-run): `import_watcher_item_cadence` refuses an export carrying a non-null `temporal_profile` or `throttle_floor_interval`, naming the count and the ids (D5). There were 0 of each at export.
- **Dashboard:** the watch panel's Cadence cell names the profile tier, and a Temporal profile row views, edits and deletes the profile.

## v4.37.0 (2026-10-27)

[both] **Watch lifecycle: archive and restore an InfoItem (archiver#361, design D5).** Migration `da4d2a2e19c7` adds `info_items.archived_at`. SDK 5.14.0.

- **`info_items.archived_at TIMESTAMPTZ NULL`** is orthogonal to `watch_active`, as `domains.archived_at` is to `is_active`. It's expand-only and NULL on every existing row, so the deploy announces nothing.
- **The announced `active` is `false` while the item is archived**, as it is on a suspended host, and otherwise `watch_active`. Restore returns the item to its own state: a paused item stays paused, and an active one resumes. Watcher forgets the pause on restore; Archiver deliberately doesn't. The delta, the snapshot, the watch panel and the domain fan-out all derive `active` through `resolved_active`. A host flip no longer re-announces an archived item, because its `active` doesn't move.
- **`POST /info-items/{id}/archive`** and **`/restore`** return `InfoItemOut`, and a missing item is a 404.
  - Both are idempotent: archive keeps its first `archived_at`, and a call that changes nothing announces nothing.
  - A real transition announces once, so a restore always outranks the archive before it.
  - On an unannounceable item, the state is stored and nothing is emitted (#167).
  - `PUT /watch-active` on an archived item is accepted and stored, but the wire stays `active=false` until restore.
  - Archive is watch-only. It doesn't gate delete, authoring, bindings, rep specs or replication.
- **`InfoItemOut.archived_at`** is additive. **`GET /info-items?archived=true|false`** filters on it, and omitting it returns both.
- **SDK 5.14.0:** `archive_info_item(info_item_id)` and `restore_info_item(info_item_id)` are new, and `list_info_items(..., archived=None)` gains a parameter. All additive.
- **Importer** (operator-run, no contract change): `import_watcher_item_cadence` now refuses the whole file, naming the count and the ids, if any export item carries a non-null `archived_at`. Archive is authored in Archiver now. #364 imported an archived item's cadence like any other.
- **Dashboard:**
  - The item list and the detail Overview show an `archived` badge.
  - On an archived item, the watch panel replaces Pause/Resume with Restore and shows an `Archived` badge rather than Paused, with no pending badge.
  - Otherwise the panel offers "Archive watch", in every state except `degraded`. The label isn't bare "Archive" because the same page replicates to archive.org.
  - Both actions are full-page POST→303.

## v4.36.0 (2026-10-26)

[both] **Cadence resolution: `info.registry` announces the resolved interval (archiver#364, design C-e).** No migration. SDK 5.13.0.

- **The announced `watch_spec` is now the resolved document, not the stored one.** It's the item's own `interval`, else its host's `default_watch_spec` interval, else none, and then Watcher applies its own default. It's always `{"schema_version": 1, "interval": …}`, or `{"schema_version": 1}`, so it stays WatchSpec v1. `info_items.watch_spec` and `GET /info-items/{id}` keep the item's own intent. A malformed stored tier is skipped with a WARNING, never a 500 or a blocked announce.
- **`default_watch_spec` is live (not additive).** Its description on `DomainOut` and `DomainPatch` drops "Dark until … F2". A `PATCH /domains/{name}` that changes it re-announces, in the same transaction, the host's announceable items that have no `interval` of their own. A change that moves no item's resolved interval emits nothing. The write now locks the host's items and then the row `FOR UPDATE`, as a suspension flip does.
  - At deploy every production domain default is NULL, so no announcement changes.
  - Watcher reads the announced interval as its top tier, so a domain default set before the item-cadence import overrides Watcher's own item cadence for an item with no Archiver interval. Run the import first.
- **SDK 5.13.0:** `set_watch_spec(info_item_id, document)` wraps `PUT /info-items/{id}/watch-spec`. It's additive.
- **Importers** (operator-run, no contract change):
  - New: `python -m src.core.tools.import_watcher_item_cadence --base-url URL [--dry-run]`. It's fill-if-absent: Watcher's own item cadence is written only where Archiver's item has no `interval`, and a differing value is reported.
  - `import_watcher_domains` no longer writes `min_interval_seconds` to an existing Domain (live since F1). It no longer overwrites or clears a set `default_watch_spec` (live since this release). A new host still takes Watcher's values, and each difference is reported.
- **Dashboard:** the item watch panel shows the resolved cadence and flags drift against it. The cadence editor's blank option reads "Inherit: Every 6 hours (domain)" or "Inherit: Watcher's default". The domain page's Fetch policy copy says the default cadence is live.

## v4.35.0 (2026-10-26)

[service] **Flip F1: Archiver produces `content.fetch-policy` (archiver#438, #366).** `deploy/archiver.service` now sets `ARCHIVER_FETCH_POLICY_PRODUCER=1`. This merged only after Watcher's producer stopped (CannObserv/watcher#374) and the pre-F1 re-import came back clean, so there is one producer at a time. No route, shape or migration change: `archiver-client` stays at 5.12.0. The OpenAPI snapshot and two generated docstrings change with the description.

- **`min_interval_seconds` is live.** Its description on `DomainOut` and `DomainPatch` drops "Dark until … F1". An interval save on an active host reaches Replicator with the next outbox drain. `default_watch_spec` stays dark until cadence resolution (#364, flip F2).
- **At startup the service logs `content.fetch-policy producer started`.** It then publishes a full set every 300 s: every Domain, plus every deleted host's tombstone.
- **The flag stays unit-only.** A process without it (any dev server or test run) publishes nothing. Its startup line and the dashboard's Fetch policy copy now say that "this process" doesn't publish, rather than that Watcher still does.

## v4.34.0 (2026-10-26)

[service] **`content.fetch-policy` producer, built and dark until flip F1 (archiver#366).** Migration `44b797877fdb`. No API shape change, so the SDK stays at 5.12.0.

- **Nothing reaches the stream until `ARCHIVER_FETCH_POLICY_PRODUCER` is set.** Only `deploy/archiver.service` sets it, at F1, once Watcher's producer has stopped (CannObserv/watcher#374). With the flag on, the service publishes a full set at startup and every 300 s (every Domain, plus every deleted host's tombstone) and an outbox delta in each write that changes a host's frame.
- **Migration `44b797877fdb`** adds the sequence `fetch_policy_generation_seq`; `domains.fetch_policy_generation BIGINT NOT NULL`, backfilled from the sequence with a distinct value per row; and the table `fetch_policy_tombstones (host, generation, revoked_at)`. It is expand-only: the previous release's inserts take the column default.
- **`DELETE /api/v1/domains/{name}` now records the host's tombstone** in the same transaction, at a freshly drawn generation. It now locks the row first, so it waits behind an in-flight write to the same host rather than racing it. The response is unchanged. A later re-add, by `PATCH` or by a source create on the host, draws a higher generation and removes the tombstone.
- **Generations advance while dark.** An interval save on a live host, a suspension flip, an insert and a delete each draw one. Notes, the cadence, and an interval save on a suspended host don't.

## v4.33.0 (2026-10-24)

[both] **Domains: Archiver becomes the sole owner of per-host policy (archiver#360, design D4).** Migration `173c1af91def`; SDK 5.12.0.

- **`is_active` changes meaning (not additive).** An inactive *or* archived Domain now suspends its host. Every Information Item announced on that host goes out on `info.registry` with `active=false`, whatever its own `watch_active`. Before this, `is_active` was described as gating suggestions, but nothing read it.
  - **Which host counts:** the host of the item's active binding.
  - **On an active host,** `watch_active` passes through unchanged, `null` included.
  - **A host with no Domain row** counts as active.
- **A suspension flip announces in the same transaction.** `PATCH /domains/{name}` (`is_active`), `POST …/archive`, `POST …/restore` and the dashboard's archive/restore each re-announce every item whose resolved `active` changed, through the policy path. They never tombstone.
  - A write that flips nothing emits nothing: notes, the new fields, or archiving an already-inactive host.
  - The hourly snapshot resolves `active` by the same rule.
  - At deploy all 3 production domains are active, so no frame changes.
- **New fields, additive on `DomainOut` and `DomainPatch`.** Both are stored and editable but **dark**: no producer reads them yet.
  - `min_interval_seconds`: float, finite, `>= 0`, NOT NULL, default `1.0` (Watcher's default). It takes effect when Archiver produces `content.fetch-policy` (#366, flip F1). Until then Watcher's value is live, and the re-import before F1 overwrites an edit.
  - `default_watch_spec`: a WatchSpec v1 document that must carry `interval`, or `null`. It takes effect with cadence resolution (#364, flip F2).
  - **On `PATCH`:** an omitted field is untouched, `default_watch_spec: null` clears it, and `min_interval_seconds: null`, a negative, `Infinity` or `NaN` is a 422. A `PATCH` that races a `DELETE` of the same host answers 409 `conflict`.
- **`PATCH /domains/{name}` now refuses a non-canonical name (tightening, not additive).** `Example.com`, `host:8080` or `user@host` is a 422 (`kind: domain`), and the message names the canonical spelling. Such a row matched no InfoSource, so suspending it would have suppressed nothing. The rule is the round trip through the hostname a source is filed under (`is_canonical_hostname`). All production names already pass.
- **SDK 5.12.0:** `upsert_domain(…, min_interval_seconds=None, default_watch_spec=UNSET)`. Passing `default_watch_spec=None` clears it, and omitting it leaves it alone. `DomainOut` gains both fields, so this SDK needs service ≥ 4.33.0 to parse a Domain.
- **Importer:** `python -m src.core.tools.import_watcher_domains --base-url URL [--dry-run]` reads Watcher's export on stdin and upserts by host through the API. It's operator-run.
- **Dashboard** (no contract change):
  - domain detail gains a **Fetch policy** row, and its status says that a suspended host announces its items paused;
  - the item watch panel compares Watcher's applied pause with the *announced* `active`, so a suspended host no longer reads as "Resume pending". It also hides Pause/Resume while the host is suspended.

## v4.32.1 (2026-10-23)

[both] **Both locks re-locked clear of runtime advisories, and a weekly lock audit (archiver#420).** Routes, schemas and the `archiver-client` surface are unchanged, so there's no SDK bump. No specifier moved: every fix was inside the existing caps.

- **Service lock (`uv.lock`):** starlette 1.0.0 → 1.9.0, pypdf 6.19.0 → 6.21.2, python-multipart 0.0.29 → 0.0.32, anyio 4.13.0 → 4.14.2, idna 3.13 → 3.20, mako 1.3.12 → 1.4.3. That clears 37 OSV findings in the runtime packages: 21 unique advisories at filing, plus pypdf's 3 later ones.
  - **Urlencoded forms now get starlette's limits (1.3.1):** 1000 fields and 1 MB per field. Past either, the request is a 400. Before, only multipart had them. The dashboard's largest form, the rep-fields grid (`PATCH …/rep-fields`: three fields a row plus three), now caps at 332 rows.
  - **`;` no longer separates urlencoded fields (python-multipart 0.0.30).** Browsers and htmx percent-encode it, so no dashboard form changes.
  - **pypdf 6.20 changes standard-mode text extraction** for some fonts and table layouts. A PDF preview's fingerprint can differ from Processor's until Processor moves to the same pypdf.
- **SDK lock (`clients/python/uv.lock`, CI only; consumers resolve from `pyproject.toml`):** certifi 2026.4.22 → 2026.10.23, which drops the compromised eMudhra chain (#418 missed this copy). Also anyio 4.14.2 and idna 3.20. `tests/test_certifi_floor.py` now checks every tracked `uv.lock`.
- **Lock audit:** `.github/workflows/audit.yml` runs `scripts/audit_lock.sh` on push, PR, every Monday and on dispatch. It audits both locks, runtime and dev under separate titles. It's **report-only**: findings are warning annotations plus the job summary, and the job never fails. It isn't part of the deploy's CI gate. The dev group's known findings (virtualenv, filelock, openapi-python-client) stand; they're out of this re-lock.

## v4.32.0 (2026-10-21)

[service] **SourceSpec v1 accepts `jsonpath`, and `json` is a content-kind family again (archiver#356, cannobserv#354).** The `algorithm` enum widens to `css | xpath | jsonpath | full_page`; it is additive, so `schema_version` stays 1. Every route that takes a SourceSpec accepts it: `POST /info-sources`, `PATCH /info-sources/{id}/source-specs`, `POST /info-items`' `initial_source_specs`, `validate-source-spec` and `preview-extraction`. The `source_specs` field description and `preview-extraction`'s refusal list were regenerated into `archiver-client` as docstrings only, so there's no SDK bump. Processor has extracted `jsonpath` since 2026-10-20 (processor#37).

- **`jsonpath` reads JSON only** (`application/json`, `application/ld+json`, `application/vnd.api+json`). The preview also reads a `.json` URL under a missing or ambiguous `Content-Type` as JSON; Processor doesn't yet, because Watcher (co-core 0.37) sends it as HTML. Syntax is RFC 9535 in strict mode. Each matched node gives one chunk, labelled with its normalized path (`$['items'][0]['title']`). A string node's text is whitespace-normalized; any other node is canonical JSON.
- **The schema refuses** a `jsonpath` spec without a `selector`, with an empty one, or with `ignore_selectors`: co-core refuses all three whatever the body. An expression co-core can't compile, `jsonpath` on HTML, and `css` or `xpath` on JSON are each a **422** `kind="schema"` at `/extraction` from `preview-extraction`. A JSON body that won't parse is `extraction_failed`.
- **A `jsonpath` that matches nothing gives zero chunks**, not an error. Processor publishes it as an empty extraction (no `output_digest`).
- **`full_page` is family-neutral.** On a JSON body it gives one canonical-JSON chunk labelled `$`, which keeps string whitespace, so it is not the text `jsonpath` gives. A list may pair `full_page` with either family. `[full_page, jsonpath]` is accepted. `[css, jsonpath]` is now the mixed-family **422** (`kind="domain"`); before, it was a `kind="schema"` 422 at the `jsonpath` entry's `algorithm`. The stored-document sweep (#164) now applies the same rule.

## v4.31.0 (2026-10-21)

[service] **co-core 0.37.1 → 0.38.0: `xpath` on HTML (archiver#355) and `extraction.ignore_selectors` (archiver#378).** Route signatures and Pydantic schemas are unchanged, but every route that takes a SourceSpec now accepts the new key: `POST /info-sources`, `PATCH /info-sources/{id}/source-specs`, `POST /info-items`' `initial_source_specs`, `validate-source-spec` and `preview-extraction`. The `archiver-client` surface is unchanged too: one docstring was regenerated (`preview-extraction`'s refusal list), so there's no SDK bump.

- **`xpath` on HTML** now previews its matches (cannobserv#557). Processor has extracted it since 2026-10-20. An xpath and a css selector that pick the same elements give the same fingerprint. Still a **422** `kind="schema"` at `/extraction`: an invalid expression, or a node-set that mixes elements with other nodes.
- **SourceSpec v1 accepts `extraction.ignore_selectors`.** It is additive, so `schema_version` stays 1. The value is a non-empty list of non-blank CSS selectors, removed before the selection under `css`, `xpath` and `full_page` (cannobserv#570).
  - `[]` is refused, because it extracts as an absent key does but fingerprints as a different spec.
  - Only HTML honours the key. On a feed, PDF or spreadsheet, the preview answers a 422 at `/extraction`, and Processor records `extraction_error`. The schema can't see the media type, so a spec created through the API stores fine either way.
  - Adding or editing the key moves `spec1:`: revisions extracted under the old spec compare `superseded`.
- **An uncompilable CSS selector** in `selector` or `ignore_selectors` is a 422 at **`/extraction`**. It used to be at `/extraction/selector`. A pseudo-element (`::before`), which used to escape as a 500, now gets the same 422.
- **Lock:** co-core and co-core-aio 0.38.0, with `python-jsonpath` 2.2.2 and `regex` 2026.9.29, all at Processor's locked versions. The direct `soupsieve` pin is gone, because co-core 0.38 declares it itself (still 2.10). Preview fingerprints for all five production sources match their latest revisions on both locks.

## v4.30.1 (2026-10-19)

[service] **co-core 0.32 → 0.37.1** (archiver#397), so **`info_item_primary_changed` keys on an occurrence** (archiver#394). Routes, schemas and `archiver-client` are unchanged; no SDK bump.

- **The key.** On `info.changes`, `info_item_primary_changed` now keys on `info_item_id:new_info_source_id:occurred_at` (cannobserv#578). A re-bind of an earlier primary (a swap-back, `POST …/info-sources`, dashboard `bind-source`) gets a fresh key instead of repeating its first binding's. The payload and `schema_version` (1) are unchanged. The key is derived at publish, so outbox rows staged before the deploy take the new key too.
- **Consumers.** An `info.watch-status` frame carrying 0.37's three new optional fields parses as before, and the cache reads none of them. On `content.artifacts` a capture outcome (cannobserv#571) now decodes and is acked as foreign; on 0.32 it was dead-lettered as undecodable. None can arrive until #380 issues captures ([BUS_TRIAGE.md](docs/BUS_TRIAGE.md#an-id-past-year-9999)).
- **Parser stack aligned with Processor's lock:** lxml 6.1.3, beautifulsoup4 4.15.0, soupsieve 2.10, pypdf 6.19.0. `co_core.pure.extract` is byte-identical 0.32.0 → 0.37.1. Preview fingerprints for all five production sources match their latest revisions on both locks.

## v4.30.0 (2026-10-17)

[service] **Every new binding emits `info_item_primary_changed`** (archiver#390). Same payload, same `schema_version`. `archiver-client` surface unchanged: one regenerated docstring (`POST /info-items` now says it emits), no SDK bump.

- **Four bind paths were silent.** `POST /info-items` with `initial_url`, and the dashboard's `info-items/new`, `bind-source` and `register`, each created an active binding and emitted nothing, so a subscriber tracking succession on `info.changes` never heard of them. Each now emits exactly once, with a null `old_info_source_id` on a first assignment.
- **One writer.** `bind_info_source` emits, and is the only code that writes an `info_item_sources` row; the swap binds through it, and `tests/core/test_binding_guard.py` fails CI on any other writer. The create paths now also take the InfoItem row lock that #45 added.
- **One rule for `old_info_source_id`:** the item's latest closed tenure, null when it has none. That was already `POST …/info-sources`'s rule. The swap used to send null whenever nothing was active, so **`PUT …/primary-source` on an item whose primary was DELETEd now names that primary**. The response is still the 201 for "nothing was active".
- **Volume:** every item create with a URL and every registration adds one `info.changes` row. The stream is capped, and no consumer group exists (measured 2026-10-13).
- **A re-bind of an earlier primary** from the dashboard's `bind-source` now repeats that source's first key, as `POST …/info-sources` and a swap-back already do: the known collision in [BUS.md](docs/BUS.md) (#394, cannobserv#578).

## v4.29.0 (2026-10-17)

[both] **`info_item_sources` is one row per tenure: a swap-back no longer erases history** (archiver#392, fixes #389). `archiver-client` 5.11.0: `InfoItemSourceOut` gains `id`. Supersedes v4.28.0's reactivation, which never deployed.

- **Migration `80ca1ae1a1ce`.** The primary key moves from `(info_item_id, info_source_id)` to a ULID `id`, backfilled from each row's `created_at`. `ix_info_item_sources_item (info_item_id)` replaces the old key's leading column. `uq_info_item_sources_active` is unchanged: still one active primary per item. The downgrade is refused once a pair holds two rows. **Expand-only:** `id` defaults to `information.gen_ulid()`, a server-side ULID, so the previous release, whose inserts name no `id`, still binds during the deploy and after a rollback. **Production exposure:** 5 bindings, none deactivated (checked 2026-10-17), so no history is rewritten.
- **After a rollback to 4.27**, one path degrades: deactivating a pair that a swap-back gave two rows. That release maps the old composite key, so its UPDATE matches both rows; SQLAlchemy's rowcount check should then fail the request (a 500) and roll it back, rather than overwrite the first tenure. Its `GET /info-items/{id}?include_deactivated=true` reads that pair as one object too, so it would list the first tenure twice: wrong, but nothing is written. Every other path reads only active rows, and there is at most one of those per item.
- **A revert starts a new tenure.** `PUT /info-items/{id}/primary-source` back to an earlier primary inserts a row. The earlier tenure keeps its `created_at` and `deactivated_at`; v4.28.0 overwrote them. The response's `id` is the new row's.
- **`POST /info-items/{id}/info-sources` binds a previous primary**: a 201 and a new tenure (#389). It used to 500 on the composite key, and so did the dashboard's `bind-source`.
- **`InfoItemSourceOut.id`** (additive) names the binding row. Always set by this server; optional in the schema so `archiver-client` 5.11 still parses an older server's bindings, as `pm_org_id` was added. `GET /info-items/{id}?include_deactivated=true` can now list a source more than once, once per tenure, and lists bindings oldest tenure first (it was unordered). That only happens after a swap-back, which no earlier version could perform.

## v4.28.0 (2026-10-16)

[both] **`PUT /info-items/{id}/primary-source` is the atomic primary swap** (archiver#45). `archiver-client` 5.10.0 adds `replace_primary_source(info_item_id, info_source_id)`.

- **One request, one transaction, one announcement.** Body `{info_source_id}`. It deactivates the current primary, binds the new one, emits `info_item_primary_changed` and announces once on `info.registry`, with the final state. Returns the new `InfoItemSourceOut`: **201** when the item had no active primary, **200** on replacement. Already-primary is a 200 that writes, emits and announces nothing. **404** for an unknown item or source.
- **DELETE then POST is not a swap.** It announces revoked and then live, so the consumer destroys its row and recreates it, losing every local column. The DELETE and POST docstrings and SDK wrappers now say so and point at the PUT.
- **`POST /info-items/{id}/info-sources` takes the InfoItem row lock** that the swap takes, as does the dashboard's `bind-source`. A bind racing a swap on an item with no primary used to collide on `uq_info_item_sources_active` and 500; it now waits and gets the 409 `existing_info_source_id`.
- **A revert reactivates.** Swapping back to an earlier primary clears its history row's `deactivated_at` rather than inserting a second row, which the `(info_item_id, info_source_id)` primary key refuses. The returned binding keeps the first stint's `created_at`. The revert's `info_item_primary_changed` reuses that first binding's idempotency key, so a consumer deduping on `key` drops it ([BUS.md](docs/BUS.md); cannobserv#578).
- **The dashboard's two swap routes run the same core tool** (`swap_primary_source`). They now emit `info_item_primary_changed`, which they had silently skipped. Swap-by-id to the current primary is a no-op, and to a previous primary reactivates it; both used to 500.

## v4.27.0 (2026-10-12)

[service] **Source specs reach an extractor that honours them; the preview extracts as Processor does** (archiver#317, on co-core 0.32's cannobserv#523). `archiver-client` stays at 5.9.0: no type changes. The `preview_extraction` docstrings, the `InfoSourceCreate.source_specs` description, the generated route docstring and the OpenAPI snapshot change.

- **SourceSpec v1 drops `regex` and `jsonpath`.** `extraction.algorithm` is now `css | xpath | full_page`. co-core 0.32 refuses the other two, where it used to watch the whole page. `POST /info-sources`, `PATCH /info-sources/{id}/source-specs` and `POST /info-items` (its `initial_source_specs`) answer them with a **422** `kind="schema"` at `/source_specs/<i>/extraction/algorithm`. An `xpath` spec now needs a non-empty `selector`, which co-core requires: a 422 at `/source_specs/<i>/extraction/selector` (an empty `css` selector still means the whole page). One family is left (`html_text`). `jsonpath` and its `json` family come back with cannobserv#354. **Production exposure:** none, since all 4 specs are `css` (checked 2026-10-12).
- **What each algorithm honours** is the dispatched extractor's to say, not the schema's:
  - `css`: HTML only;
  - `xpath`: XML only (HTML after cannobserv#557);
  - `full_page`: anything, with one `id<TAB>date<TAB>title<TAB>link` line per item on an RSS or Atom root.

  A `text/xml` feed needs no new algorithm. `include_description` is not exposed (#353).
- **`POST /tools/preview-extraction` dispatches on media type.** It resolves the essence from the response's `Content-Type`, with the URL extension breaking an ambiguous one, and runs the extractor Processor would: XML, PDF, CSV/XLSX or HTML. `computed_fingerprint` is co-core's `canonical_text_fingerprint`, byte-identical to before for HTML. It is the digest Processor stores, except for empty text: Processor stores none, and the preview still returns sha256 of `b""`. `page_title` is a feed's channel title on XML, and empty for PDF and spreadsheets.
  - A spec the extractor refuses for that body (`css` on XML, `xpath` on HTML) is a **422** `kind="schema"` at `/extraction`, as is an invalid XPath expression; the message says which.
  - A body the extractor can't parse is a **422** `kind="domain"`, `code="extraction_failed"` at `/url`. It used to always parse as HTML.
  - A CSS selector that doesn't parse is a **422** `kind="schema"` at `/extraction/selector`. It used to be a 500.
- **Floor:** `co-core[extract]` and `co-core-aio[bus]` `>=0.32,<0.33` (#352).

## v4.26.1 (2026-10-12)

[service] **The 409 `rep_fields_moves_destination` shows real paths** (archiver#333). `data.moves[].before`/`after` on `PUT /info-items/{id}/rep-fields` and `PUT /info-items/{id}/org` now render against the item's latest revision, the one *Replicate now* would use, so they can be compared with the item's published `public_url`s. They used to render against a placeholder revision (an id of zeros, the current time). An item with no revision still gets that example, now as `text/html`. Shape unchanged; whether a change is a move is unchanged. `archiver-client` stays at 5.9.0; only the OpenAPI snapshot's `info.version` changes.

## v4.26.0 (2026-10-12)

[service] **New assignments refuse an invalid RepSpec document: 422 `rep_spec_invalid`** (archiver#334). A new assignment is where a draft document freezes (#83), so it is now judged by the whole of `validate_rep_spec` (the v1 envelope, the provider sub-schema, the `path_template` contract, the `credentials_alias` rule) before anything is written. Existing assignments and issuance are never re-judged. `archiver-client` stays at 5.9.0: no type changes; the `assign_rep_spec` and `create_info_item` docstrings, the generated route docstrings and the OpenAPI snapshot change with the descriptions.

- **`POST /info-items/{id}/rep-spec-assignments`** and **`POST /info-items`** with `initial_rep_spec_assignments`: **422** `kind="domain"`, one error per validator problem with `code="rep_spec_invalid"` and its path under `/document` (`/document` itself for a top-level fault such as an unexpected key), and `data.rep_spec_id`. Both used to accept the document. It is checked before the duplicate and `rep_fields` checks, since no bag can fix it, and on `POST /info-items` nothing is created.
- **Who can hit it:** only a document saved before a rule it now fails. Production's one RepSpec validates (checked 2026-10-12). The dashboard's Add-a-spec picker shows such a spec as *Invalid*, Assign disabled.

## v4.25.2 (2026-10-09)

[service] **`/health` `build_id` no longer falls back to `BUILD_ID`** (archiver#330). Production runs releases since the cutover (2026-10-09), so the value is always the serving release's `REVISION` (12-character commit SHA); outside a release it is `null`, whatever the environment holds. Type unchanged (`string | null`): `archiver-client` stays at 5.9.0; its generated `HealthOut` docstring and the OpenAPI snapshot change with the description.

## v4.25.1 (2026-10-09)

[service] **`/health` `build_id` reads the serving release's `REVISION`** (archiver#330). The field's type is unchanged (`string | null`), so `archiver-client` stays at 5.9.0; its generated `HealthOut` docstring and the OpenAPI snapshot change with the description.

- **Source:** `REVISION` in the release root, the 12-character commit SHA `scripts/deploy.sh` writes into each release. Until the units run releases, the unit's `BUILD_ID` stamp (`git describe --always --dirty`, 7 characters, possibly `-dirty`) is the fallback. Expect the value's format to change at the cutover.
- **Alembic refuses production without `ARCHIVER_ALLOW_PRODUCTION_DB=1`** (online runs; `--sql` is unchecked). Hand migrations of production take the opt-in until `scripts/deploy.sh` owns them.
- **`python -m src.core.schema_state`** prints `current`/`behind`/`ahead`/`unmigrated` and exits 0, 3 or 2; `archiver-bus-health` WARNs when the schema is `behind` or `unmigrated`.

## v4.25.0 (2026-10-06)

[both] **Power Map org link: `PUT /info-items/{id}/org`, `pm_organizations`, and `org.*` from the linked org** (archiver#304). `archiver-client` 5.9.0 adds `set_org` and `create_info_item(pm_org_id=)`.

- **Migration `43c76bf61952`:** creates `pm_organizations` (a local snapshot of each linked Power Map org) and adds `info_items.pm_org_id`, a nullable FK (`RESTRICT`) with `ix_info_items_pm_org_id`. Additive: every existing item stays unlinked and renders exactly as before. Run `uv run alembic upgrade head`, then restart. Old code ignores the new column.
- **`PUT /info-items/{id}/org`** (new): `{pm_org_id, allow_destination_change=false}` → 200 `InfoItemOut`. `pm_org_id` is required, and `null` unlinks. Linking fetches the org from Power Map, snapshots it and sets the FK; a merged id links the org it was merged into. The linked org supplies `org.title`/`org.acronym`, so a stored copy is dropped. Unlinking writes the org's values back into the bag, so no path moves. Refusals link nothing:
  - **503**: Power Map not configured or unreachable. `data.reason` says which; a rate limit adds `data.retry_after` and `Retry-After`.
  - **422** `pm_org_not_found` / `pm_org_unnamed` (path `/pm_org_id`).
  - **422** `rep_fields_incomplete` / `rep_fields_unrenderable` (`data.refusals`) and **409** `rep_fields_moves_destination` (`data.moves`), the same contract as `PUT …/rep-fields`. A hand-typed `org.title` that differs from Power Map's is a move whenever an active assignment renders from it.
- **`InfoItemOut`** gains `pm_org_id` and `org` (the snapshot: `name`, `acronym`, `active`, `checked_at`, and the notice fields `archived_at`, `succeeded_by`, `merged_into`, `renamed_from`, `renamed_at`, `missing_since`), or `null` when unlinked. This applies to every route returning an InfoItem, `GET /tools/find-info-items` included.
- **`POST /info-items`** takes an optional `pm_org_id`, fetched before anything is written (503 if Power Map is unreachable). With it, `rep_fields` may not carry `org.title`/`org.acronym` (**422** `rep_fields_invalid`).
- **`PUT /info-items/{id}/rep-fields`** refuses a stored `org.title` or `org.acronym` while the item is linked (**422** `rep_fields_invalid`, path `/rep_fields/org/<key>`). Other `org.*` keys, a stored `org.title_slug` included, stay overrides.
- **Effective bag:** assignment, the rep_fields save, issuance and the dashboard's Fields block, readout and picker now read the linked org's snapshot. Rendering never calls Power Map.
- **Config:** `ARCHIVER_POWER_MAP_API_KEY` (read-only key; unset → dormant) and `ARCHIVER_POWER_MAP_BASE_URL` (default `https://power-map.exe.xyz`). `scripts/dev_server.sh` never inherits the key: it uses `ARCHIVER_DEV_POWER_MAP_API_KEY` or runs dormant. The SDK resolves as a git tag from github.com, so CI and deploy hosts need outbound github.com ([docs/DEPLOYMENT.md](docs/DEPLOYMENT.md)).
- **SDK:** `set_org(info_item_id, pm_org_id, *, allow_destination_change=False)`. The 503 raises `ServerError`, the 422s `ValidationError`, the 409 `Conflict`.

## v4.24.1 (2026-10-04)

[service] **Drop the redundant `ix_iirs_item_active` index** (archiver#311). No route, schema or SDK surface change, so `archiver-client` stays at 5.8.0. The OpenAPI snapshot changes only in `info.version`.

- **Migration `7c4e1f2a9b30`:** drops `ix_iirs_item_active (info_item_id) WHERE deactivated_at IS NULL` from `info_item_rep_specs`. `uq_iirs_item_spec_active` (archiver#301) has the same predicate and leads with the same column, so item-only active lookups now use it. This removes write overhead only. Run `uv run alembic upgrade head` and restart, in either order: no code names the index. The downgrade re-creates it.

## v4.24.0 (2026-10-02)

[both] **Validated rep_fields writes: `PUT /info-items/{id}/rep-fields` and `set_rep_fields`** (archiver#302). `archiver-client` 5.8.0 adds `set_rep_fields`. No migration.

- **`PUT /info-items/{id}/rep-fields`** (new) replaces an item's whole bag: `{rep_fields, allow_destination_change=false}` → 200 `InfoItemOut`. Until now no route could change a bag after create. It refuses, leaving the stored bag untouched, when:
  - the bag is not Rep Fields v1: **422** `rep_fields_invalid`.
  - the bag would break an active assignment: **422** `rep_fields_incomplete` / `rep_fields_unrenderable`. `data.refusals` names every broken assignment (`assignment_id`, `rep_spec_id`, `rep_spec_name`, `code`, `errors`).
  - the bag is valid but moves where an active assignment renders: **409** `rep_fields_moves_destination`. `data.moves` carries each path `before`/`after`; resend with `allow_destination_change: true` to store it.
  Error paths point into the body (`/rep_fields/...`). Nothing is announced on the bus.
- **`POST /info-items`** refuses a bag that is not Rep Fields v1 (**422** `rep_fields_invalid`, path `/rep_fields/...`) even with no `initial_rep_spec_assignments`. It used to store any JSON object.
- **`POST /info-items/{id}/rep-spec-assignments`** now locks the InfoItem row before the RepSpec row, as the save does. A concurrent save and assign used to be able to each pass on their own snapshot and both commit, leaving the spec assigned to a bag that cannot serve it. No response change.
- **SDK:** `set_rep_fields(info_item_id, rep_fields, *, allow_destination_change=False)`; the 422s raise `ValidationError`, the 409 `Conflict`, with `data` carried through.
- **Dashboard:** the Rep Fields save goes through the same gate. Refusals now appear inline, naming the RepSpec and key; the form had no `hx-target-422`, so even the old invalid-JSON 422 only produced a generic toast. A destination move asks for confirmation with both paths. The create form refuses a non-v1 bag.

## v4.23.0 (2026-10-02)

[both] **Assignment refusals: an unrenderable bag is a 422, a duplicate active assignment is a 409** (archiver#301). `archiver-client` stays at 5.7.0: no method or type changes, only the `assign_rep_spec` docstring and the regenerated route docstring, which now list the 409 and both 422 codes. The snapshot also changes in `info.version`.

- **`POST /info-items/{id}/rep-spec-assignments`:** when `rep_fields` satisfies `required_fields` but cannot render the spec's `path_template`, the route now returns **422** (`kind="domain"`, one error with `path="/rep_fields"` and `code="rep_fields_unrenderable"`, `data.rep_spec_id`). It used to return a 500. This is the shape `POST /info-items` already used. When the spec is already actively assigned to the item, the route returns **409** (`kind="conflict"`, `data.existing_assignment_id`). It used to accept it. Two active rows render one destination, and issuance skipped both as `destination_collision` on every occasion.
- **`POST /info-items`:** naming the same RepSpec twice in `initial_rep_spec_assignments` returns 422 (`code="duplicate_assignment"`, path `/initial_rep_spec_assignments/{i}/rep_spec_id`) before any row is written.
- **Migration `cdeb05831bd7`:** adds the partial unique index `uq_iirs_item_spec_active` on `info_item_rep_specs (info_item_id, rep_spec_id) WHERE deactivated_at IS NULL`. It checks for existing duplicates first. If it finds any, it refuses and names every colliding pair and its assignment ids. Deactivate the extra rows, then re-run. Plain `uv run alembic upgrade head` then restart; old code running against the index can only turn a duplicate assign into a 500, which is no worse than the collision it replaces.
- **Dashboard:** the assign form's refusals name what is wrong: the missing keys, the render reason, or the RepSpec already assigned. The assign form's success redirect lands on the Replication section (`#replication`), not `?tab=repspecs`, a tab retired in #49.

## v4.22.0 (2026-09-30)

[service] **Binding and spec writes no longer re-tombstone an already-revoked item, and the source fan-out is one batch** (archiver#293). Adds one column; no route, schema or SDK surface change, so `archiver-client` stays at 5.7.0. The OpenAPI snapshot changes only in `info.version`.

- **Migrations `b7e2d94c1a38` + `d3f9a6b8e015`:** add `info_items.announced_revoked BOOLEAN NOT NULL DEFAULT false`, then backfill `true` on every row the snapshot currently tombstones (announced, and with no active binding to a source with non-empty `source_specs`). Deploy as `sudo systemctl stop archiver && uv run alembic upgrade head && sudo systemctl start archiver`, not upgrade-then-restart: code from before the migration announces without setting the flag, and a flag left `true` on a live key suppresses a tombstone the snapshot cannot repair. For the same reason, rolling the code back requires `uv run alembic downgrade 70f32f641751`.
- **`info.registry` deltas:** binding a spec-less source to a revoked item, deactivating or swapping a spec-less binding, or re-saving empty `source_specs` used to send another tombstone and burn a generation per item. They now emit nothing. Only a live-to-revoked transition tombstones. This is the #167 fix for policy writes, extended to the binding path. The hourly full set still republishes every tombstone.
- **`PATCH /info-sources/{id}/source-specs` fan-out** (and the dashboard spec editor) announces every item the source backs in a fixed five statements, instead of four per item. Row locks are taken in id order, so two overlapping fan-outs cannot deadlock.

## v4.21.2 (2026-09-30)

[service] **Policy writes on an unannounceable item no longer announce** (archiver#167). No schema or SDK surface change; `archiver-client` stays at 5.7.0, and the regenerated SDK changes only in two docstrings.

- **`PUT /info-items/{id}/watch-spec` and `PUT /info-items/{id}/watch-active`** still store the policy, but emit nothing on `info.registry` when the item cannot announce live (no active binding, or a source with empty `source_specs`). They used to re-tombstone a revoked key and burn a generation: wire churn, not visible drift, since the panel shows `not_watching` there. Setting policy before binding is supported: the first live announcement after a bind carries it.
- **A never-announced item stays at generation 0.** Every announce used to bump first, so a bare create followed by a policy PUT reached gen 2 and tombstoned a key no consumer had held. The hourly full set then kept tombstoning it. Rows already at gen 1 this way are left alone, because resetting them would let Watcher's apply-iff-greater reject their first live announcement.
- **Dashboard:** `toggle-watch-active` and `watch-cadence` now refuse server-side (flash + re-render) on an unannounceable item, closing the stale-tab path. The template gate was the only one before.

## v4.21.1 (2026-09-29)

[sdk] **`archiver_client.__version__` reports the installed version, and CI runs the SDK's own suite** (archiver#248). No route or schema change, so `archiver-client` stays at 5.7.0, which `__version__` now reports. The snapshot changes only in `info.version`.

- **`__version__`** had been the literal `"5.0.0"` since #101, through seven SDK releases. It is now read from the installed distribution's metadata, so it can't drift again.
- **The SDK suite now runs in CI**, as a step in `client-drift`, from `clients/python` so it uses the SDK's own lockfile. Until now nothing ran it: the root `testpaths` never reach `clients/python/tests/`. It had been failing 9 tests on main: the `__version__` guard and 8 fixtures built without `watch_spec`, which has been required since #150.
- **README:** drops the stale "pinned 1:1 with server version" and "currently at v2.0". SDK and service versions have been independent since #38.

## v4.21.0 (2026-09-27)

[service] **Production's RepSpec moves off `primary`, and the alias grandfather clause is gone** (archiver#276, replicator#114). No SDK surface change (a generated RepSpec docstring drops the `primary` clause), so `archiver-client` is not bumped.

- **Migration `70f32f641751`:** rewrites `document.credentials_alias` from `primary` to `gcs-publication` on every `gcs` RepSpec, and stamps `updated_at`. Nothing else in the document changes. It is the one recorded exception to #83's freeze on assigned documents: since Replicator's publication cutover, both names bind the same bucket, writer and prefix, so no destination changes. Downgrade is a no-op.
- **`primary` is now refused** like any name outside `<provider>-<role>`: a 422 at `/credentials_alias` from `POST /rep-specs` and a draft `PATCH /rep-specs/{id}`, and `valid: false` from `POST /tools/validate-rep-spec`. The 2026-12-31 tripwire test goes with the grandfather clause.

## v4.20.0 (2026-09-26)

[service] **Persist outcomes land, and `credentials_alias` follows the shared naming rule** (archiver#276, replicator#114). No SDK surface change (the generated RepSpec docstrings gain the alias rule), so `archiver-client` is not bumped.

- **co-core / co-core-aio `>=0.19.6`** (cannobserv#493): the `content.persist` command and its outcomes, `SourceRevisionObservedEvent.blob_fingerprint`, and `co_core.pure.util.aliases`.
- **Migration `e964909e0c62`:** adds the `persist_commands` table, plus nullable `source_revisions.blob_fingerprint` (raw-bytes digest) and `persisted_at`. No backfill.
- **`content.artifacts` applies `blob_persisted` / `persist_failed`.** They correlate on `command_id`. A success stamps `persisted_at` as the minimum `occurred_at` across every revision with that digest. Without these branches the bump would have acked the new types as foreign events and lost them.
- **RepSpec validation:** `credentials_alias` must be `<provider>-<role>`, and its prefix must match `provider`. A bad alias now gets a 422 with an error at `/credentials_alias` from `POST /rep-specs` and a draft `PATCH /rep-specs/{id}` (the dashboard forms too). `POST /tools/validate-rep-spec` returns 200 with `valid: false` and the same error. `primary` (gcs) is grandfathered. Assigned RepSpecs are not re-validated.

Archiver issues no persist yet: that waits on broker#64 and Replicator's persist handler.

## v4.19.1 (2026-09-24)

[sdk] **`regen.sh` writes the tree the client-drift gate expects** (archiver#272). Tooling only: no route, schema or SDK code change, so `archiver-client` is not bumped. The snapshot changes only in `info.version`.

Since #242, `bash clients/python/scripts/regen.sh` wrote a `generated/` tree that failed CI's `client-drift` job. 121 unrelated files came back with unsorted imports and unused ones restored. openapi-python-client runs `ruff check --fix-only --extend-select=I` inside its output directory, and the SDK's `lint.exclude` of `src/archiver_client/generated/**` switches that hook off at the real path. regen.sh generated at the real path. The gate generated at a `.drift-*` staging path, where the hook runs.

regen.sh now dumps the snapshot and hands the tree to `scripts/check_client_drift.py --write archiver`, which generates at the staging path and swaps it into place. Generation has one code path, so the check and the write cannot disagree. `tests/scripts/test_client_regen.py` pins the delegation.

A failed dump no longer empties the snapshot. regen.sh redirected `dump_openapi.py` straight into it, so the shell truncated the committed contract before the dump ran; it now dumps to a temp file and copies in only on success.

## v4.19.0 (2026-09-24)

[both] **Dead-lettered outbox triage: list, rearm, discard, SDK v5.7.0** (archiver#191). A dead-lettered `changes_outbox` row had no exit: nothing cleared `dead_lettered_at`, so the `dead_lettered_count` warning could never be acknowledged and an operator-fixed row could never be republished. Three operator routes, generated-only in the SDK like the DLQ routes. Every write names explicit row ids, never a predicate. No migration.

- **`GET /api/v1/tools/outbox/dead-lettered`**: paginated `{items, has_more, limit, offset}`, oldest dead-lettering first. Each item is `{row_id, topic, event_type, payload, last_error, publish_attempts, created_at, dead_lettered_at, rearmable}`.
- **`POST /api/v1/tools/outbox/dead-lettered/rearm`** `{"row_ids": [...]}` (1-500 ULIDs) returns `{results: [{row_id, outcome, detail}]}`, one per distinct id in request order. `rearmed` clears `dead_lettered_at` and resets `publish_attempts`. Nothing else changes a row:
  - `not_found`: unknown, live or published
  - `refused`: topic is not `info.changes`. The `info.registry` snapshot is already the repair, and a late `content.replicate` command may have been abandoned by the reaper
  - `rejected`: the payload still fails the drain's pure build phase, so it would only re-dead-letter
- **`POST /api/v1/tools/outbox/dead-lettered/discard`** `{"row_ids": [...]}` returns `{discarded, not_found}`. Each row is logged in full to journald (`Discarding dead-lettered outbox row`), then deleted, in one transaction. A live or published row is never deleted.
- **No auto-expiry.** A dead-lettered row leaves only through these routes.

## v4.18.0 (2026-09-24)

[both] **DLQ reprocess, and provenance on every listed entry, SDK v5.6.0** (archiver#238, on co-core 0.19.1's cannobserv#474). Both additive. The v4.17.0 routes keep their shapes, and `DeadLetterOut` only gains fields.

- **`POST /api/v1/tools/dead-letters/{dlq}/reprocess`** takes the same body as discard and returns `{results: [{entry_id, outcome, detail}]}`, one per distinct id in request order. Each owned entry runs through its queue's own `handle_message`, the function the consumer loop runs, so it is decided exactly as a live delivery would be. The handler gets the wire half under the entry's original id. Only an entry the handler settles is `XDEL`ed (`reprocessed`), after its frame is logged (`Reprocessed dead letter`). Everything else stays, with its reason:
  - `not_found`
  - `not_owned`: another group parked it, or it has no provenance
  - `undecodable`
  - `rejected`: the handler's `POISON_ERRORS`, so discard it
  - `failed`: any other handler error, such as the database down, so retry it; the remaining ids still run
  - `deferred`

  A broker failure part-way through is a 503 whose `data` carries `results` and `in_doubt`. It never re-`XADD`s onto the source stream.
- **Listing:** each item gains `provenance` (`source_id`, `group`, `consumer`, `reason`, from co-core's `split_dead_letter`), `parked_as` (`handler_poison` / `undecodable`, parsed from the reason's prefix) and `owned` (archiver's own group for that topic parked it). A fact stream's DLQ is shared by every consuming service, and only owned entries are reprocessed. `fields` stays the raw entry, and the decode attempt now runs on its wire half. `dead_lettered_at` stays too: it is the only handle on an entry written before 0.19.1, all of whose provenance is null.
- **Quarantine records why.** Both group-consumer call sites now pass `reason=`: `handler poison: <error>` or `undecodable: <error>`. The prefixes are constants in `group_consumer.py` because the listing branches on them.
- **Floor:** `co-core[extract]` and `co-core-aio[bus]` `>=0.19.1,<0.20`. The lock resolves 0.19.2, whose only change is `email_label`.

## v4.17.0 (2026-09-24)

[both] **DLQ triage: list and discard, SDK v5.5.0** (archiver#238). Archiver is the named drainer of `content.revisions.dlq` and `content.artifacts.dlq` (CannObserv/broker#1 Phase 5). Until now it could only count them. Two operator routes, generated-only in the SDK with no hand-written wrapper, like the registry republish:

- `GET /api/v1/tools/dead-letters/{dlq}` returns the standard paginated envelope, oldest first. Each entry carries its `entry_id`, a `dead_lettered_at` taken from that id, the raw `fields` that `dead_letter` copied, and a decode attempt against the running co-core (`decodes`, `decode_error`). `decodes: true` on an entry that failed to decode when it was parked is the version-skew case.
- `POST /api/v1/tools/dead-letters/{dlq}/discard` takes `{"entry_ids": [...]}` (1-500 exact `<ms>-<seq>` ids, each half a uint64) and returns `{discarded, not_found}`. Each frame is logged in full to journald (`Discarding dead letter`) and then `XDEL`ed. If the broker fails part-way through, the 503's `data` carries `discarded`, `not_found` and `in_doubt` (the id whose delete was in flight, or null). Otherwise a retry would report ids that request had already deleted as `not_found`.

`{dlq}` is an allowlist derived from the groups archiver consumes. It is one decision with broker's `(+xdel ...)` selector, and anything else, including the stream a queue copies, is a 422. A dormant bus is a 409 and an unreadable broker a 503, so neither can pass for an empty queue.

**Disposal is `XDEL` by id, never `XTRIM`.** A cap discards entries whether or not anyone read them, which defeats broker's detector. That leaves broker's `+xtrim` grant on both queues with no caller; CannObserv/broker#59 proposes cutting it.

**Reprocess is deferred.** Only a version-skew frame can be rescued, and until co-core-aio's `dead_letter` records why an entry was parked (CannObserv/cannobserv#474), a skew frame and a handler rejection look the same once both decode. When it lands, it will run the consumer's handler in-process. It will never re-`XADD` onto the source stream, which broker's ACL refuses.

## v4.16.7 (2026-09-10)

[service] **`POST /tools/validate-rep-fields` resolves the bag before checking `required_fields`** (archiver#206, corrected by this review's CR 1). No route signature, schema, or SDK code change; `validate_rep_fields(bag, required_fields=None)` observes the new answer without changing shape.

A required `<key>_slug` entry is now satisfied by its raw field: a bag of `{"org": {"title": "WA LCB"}}` satisfies `required_fields: ["org.title_slug"]`, because that is how `render_destination` reads it. Operators enter raw values and the companions derive with co-core's `normalize_string` - the one slugger the cluster shares, so a `{org.title_slug}` segment archiver renders matches the sibling directories the CLI writes through `cannobserv.storage`. A stored `_slug` key is never overwritten and stays an explicit override. `POST /info-items` takes the same path through `validate_rep_fields_against_spec`.

**A raw value that normalizes to nothing derives no companion.** The first cut wrote `""`, which made the key *present*: the endpoint reported valid for a bag that can never render, where before the change it correctly reported the field missing. The storage framework states the rule the other way round for exactly this reason - a slug derivation yields nothing rather than an empty string - and absent is the answer a caller can act on. Renderability was never in question either way: an empty segment is refused at render time and at assignment, which is where `probe_destination` already caught it.

This entry exists because the review that found the empty-slug regression also moved the derivation out of `src/core/tools/` into the leaf `src/core/rep_fields.py`, which touched an import line in `src/api/routes/tools.py` and tripped the path-based trigger. The behaviour above shipped in #208 with no entry, correctly under the path rule and unhelpfully for anyone reading this file.

## v4.16.6 (2026-09-08)

`[both]` **Ports rebased 8020/8001 -> 8000/8001 and the public base URL moved
hosts.** Archiver now runs on its own VM (`co-registrar`) rather than sharing
watcher's, so 8020 - which existed only to dodge watcher's 8000 on a shared box -
has no reason to persist. exe.dev's proxy maps the bare hostname to 8000, so the
dashboard is `https://co-registrar.exe.xyz/` with no port suffix; the dev server
moves to 8001.

Contract-visible only through `clients/python/README.md`, whose example base URL
changed. **No SDK code, types, or methods changed**, so `archiver-client` is not
bumped - a caller passing an explicit `base_url` is unaffected, and any caller
relying on the documented default should read the new host from the README.

Note for anyone reading the 2026-07-18 dev-server incident in
`src/core/db_safety.py` or `scripts/dev_server.sh`: those narratives no longer
name ports. The incident happened on the old 8020/8021 pair, and rewriting the
numbers to the new ones would have made the record false while the ports were
never the point - dev and prod sharing one database was.

## v4.16.5 (2026-08-29)

[service] **`changes_outbox` retention: published rows are pruned** (archiver#189). One migration; no HTTP API surface change; no SDK change.

`ix_changes_outbox_published` - a partial index over `published_at IS NOT NULL` - backs a new retention pass in `src/core/changes/outbox_prune.py`: published rows older than `ARCHIVER_OUTBOX_RETENTION_DAYS` (default 30, `<=0` disables, invalid falls back) are deleted in bounded batches on the drain loop's own hourly cadence. Both pre-existing partial indexes on the table exclude published rows, so without this one the prune would seq-scan exactly the set it exists to bound. The table previously grew monotonically: once published, the outbox's delivery guarantee is discharged and the row is only forensic (`bus_message_id` correlation), and the #112 stats deliberately count only live and dead-lettered rows, so a multi-GB table of delivered events looked perfectly healthy.

Live rows (the drain's own queue - an ancient one is a backlog, not garbage) and dead-lettered rows (the archiver#107 post-mortem record) are never pruned. The pass rides the publisher rather than a systemd timer: a timer would need `ARCHIVER_ALLOW_PRODUCTION_DB`, and a third sanctioned holder of a write-capable production-DB opt-in is too high a price for deleting delivered rows - with no coverage hole, since a published row can only exist if the drain ran.

## v4.16.4 (2026-08-27)

[service] **Producer-side outbox observability** (archiver#112). One migration; no HTTP API surface change; no SDK change.

`ix_changes_outbox_dead_lettered` - a partial index over `dead_lettered_at IS NOT NULL` - backs the new `dead_lettered_count` stats query; the table has no pruner, so an unindexed count would degrade to an ever-slower seq scan. On top of it: `src/core/changes/outbox_stats.py` (depth, oldest-live-row age, dead-lettered count, computed on request), a dashboard health badge at `/dashboard/health/outbox`, and a periodic "Outbox stats" journald line from the publisher drain loop (INFO, WARNING while any dead-lettered row exists). Deliberately not on `/health`, which stays unauthenticated and DB-free. The 2026-07-29 activation incident (5 poison rows found only by someone tailing the journal) is the motivating case.

## v4.16.3 (2026-08-20)

[sdk] **Docstring text only: an em dash in `EnvelopeResponse` became a hyphen** (archiver#178). No schema, field, route, or method change; the SDK surface is byte-identical apart from that one line of prose.

The project no longer emits em dashes anywhere: HTTP headers are latin-1, and one in a dashboard toast message reached operators as `?`. The class docstring is published as an OpenAPI `description`, so sweeping it drifts the committed snapshot and one generated model - regenerated in lockstep rather than left stale.

## v4.16.2 (2026-08-20)

[service] **`app_users.email` is no longer `UNIQUE`** (archiver#177). One migration; no HTTP surface change; no SDK change.

Identity for `app_users` is `external_id`, the proxy's stable handle; email is descriptive data the proxy reports alongside it and never guaranteed unique. The constraint turned any collision - a re-issued proxy id, two identities sharing a mailbox, two operators swapping addresses - into an `IntegrityError` inside `get_dashboard_user`, which 500'd every dashboard page for that operator. Nothing joins or looks up by email (`api_keys` FKs on `app_users.id`), so the constraint is dropped. The upsert is now a single `INSERT … ON CONFLICT (external_id) DO UPDATE`, closing the select-then-insert race on concurrent first-logins as well.

## v4.16.1 (2026-08-19)

[service] **`info_item_sources` gains an index for the source→item direction** (archiver#176). One migration; no HTTP surface change; no SDK change.

`ix_info_item_sources_active_source` indexes `info_source_id`, partial on `deactivated_at IS NULL`. Every read path before this one entered the binding table by `info_item_id`, which the composite primary key leads with. The new domain-detail Information Items table enters by `info_source_id` instead - a column the PK index cannot serve, since Postgres has no skip scan - so the traversal fell back to a sequential scan, paid twice per render (heading `COUNT` plus the page query).

The partial predicate matches the query: a deactivated binding is a superseded primary, succession history rather than a current dependency, and is excluded from the listing.

Plain `CREATE INDEX`, not `CONCURRENTLY` - the table is small enough today. If it grows before this ships elsewhere, the migration's docstring names the switch.

## v4.16.0 (2026-08-18)

[service] **The replication loop closes: `public_url` acquires an automated writer** (archiver#170, step 5 of the #137 epic). No migration; no HTTP surface change; no SDK change.

`info_item_rep_specs.public_url` has been a column with no automated writer since RepSpecs were built. Archiver now consumes `content.artifacts` under the group `archiver.artifacts` - same `ARCHIVER_BUS_CONSUMER` gate as the revisions consumer, since joining a group removes messages from it - and a `replication_complete` fact writes the URL onto the assignment row.

Three properties from the issuer contract shape the writeback:

- **A repeated success is expected traffic.** T4's no-op row has Replicator re-emit the same `public_url` when a redelivery finds matching bytes already at the destination, so the write is idempotent and a repeat is not an anomaly.
- **`terminal` decides whether the command closes.** A provider 5xx is a *non-terminal* failure: Replicator keeps retrying, unbounded and silent, so treating any failure as final would close a command still being worked.
- **`public_url` is not stable across occasions.** Each occasion writes its own artifact at its own path, so the assignment row holds the newest occasion's URL and an older occasion's late fact records itself without clobbering it. `replication_commands` keeps the full history either way.

**A reaper for the silent case** (MUST-6). Replicator does not guarantee that every command either succeeds or is closed, so a timer closes commands open past a horizon as `abandoned` - `ARCHIVER_REPLICATION_REAP_INTERVAL` (default 900s) and `ARCHIVER_REPLICATION_REAP_HORIZON` (default 6h), both clamped to a floor rather than trusted. It runs on a clock rather than off an arrival, because the condition it detects is the *absence* of a message. **It never re-issues** - this capability writes into permanent stores, one of which cannot be deleted at all, so re-issue stays an operator act. Abandoned means "nothing came back in time", never "this definitely failed".

`reason` is stored verbatim as an opaque string: the vocabulary is producer-owned, and Replicator's contract already lists a sixth token (`invalid_source`) that co-core's docstring does not (cannobserv#330).

Ordering is guarded rather than assumed: `replication_commands.last_fact_at` records the newest fact applied, so a redelivered older one is ignored, a completed command never flips to `failed`, and `terminal` never downgrades. `skipped` occasions are excluded from the newest-occasion comparison - a skip produced no artifact, and skips are written for every active assignment whenever a revision arrives with no blob, so counting them would silently suppress the URL of a replication still in flight.

The reaper runs whether or not the bus is configured. It touches no broker, and the case where the bus is misconfigured is exactly when stale in-flight commands are most likely; it stays gated on `ARCHIVER_BUS_CONSUMER` because two sweepers would race.

Internally, the consumer-group loop - read, claim, quarantine, ack, back off, re-arm the group - moved to `src/core/changes/group_consumer.py` and is now shared by both group consumers rather than copied. Nearly every line of it encodes an incident or a review finding; a copy inherits those once and then drifts silently.

## v4.15.0 (2026-08-17)

[service] **Archiver issues `content.replicate`** (archiver#169, step 5 of the #137 epic). Migration `39f21d31fdec` creates `information.replication_commands`. No HTTP surface change; no SDK change.

On a genuinely new SourceRevision, every active `info_item_rep_specs` assignment reachable through an *active* binding gets one command - never one command carrying a list, because a `command_id` identifies an occasion and N provider writes fail, retry and complete independently. The command row and the outbox row are written in the revision insert's own transaction, so "revision recorded" and "replication requested" cannot diverge; the idempotent no-op issues nothing, since a redelivery is the same occasion.

`command_id` is minted fresh per occasion and never derived. A `command_id` derived from `(rep_spec_id, info_item_id)` breaks the second legitimate re-replication in a TTL-bounded, intermittent way - the trap the `content.fetch` issuer contract documents at length.

**Skips are rows, not log lines.** An assignment that cannot be issued records `state="skipped"` with a local reason - `blob_absent`, `blob_expired_locally`, `unrenderable`, `destination_collision`, `unsupported_command`. Absent the row, the dashboard renders a replication that silently did not happen as "not yet" forever. The vocabulary is deliberately separate from Replicator's producer-owned failure tokens: these are conditions Archiver decided about *before* publishing.

**`content.replicate` is exempt from the producer's XTRIM loop.** The drain loop caps every topic it publishes to, which is right for a fact stream Archiver owns and wrong for a command stream with a competing consumer group: trimming it deletes commands nobody delivered and orphans the PEL entries naming them.

Pin bump: `co-core[extract]` / `co-core-aio[bus]` to `>=0.9.4,<0.10`, for the replicate contracts (`ContentReplicateCommandEmit`, `ReplicationCompleteEvent`, `ReplicationFailedEvent`).

**Not yet closed:** nothing consumes `content.artifacts`, so `public_url` still has no automated writer and no reaper exists - archiver#170. An expired blob is surfaced, never repaired: Archiver is not a `content.fetch` issuer and archiver#142 leaves no call to make.

## v4.14.0 (2026-08-17)

[service] **RepSpec `path_template` gains a contract, and `rep_fields` is checked for *renderability* at assignment** (archiver#168, step 5 groundwork for #143). No migration; no SDK change.

Archiver renders the `content.replicate` destination - Replicator receives strings and never interpolates (the issuer contract's T3). That makes the template half of a RepSpec document Archiver's problem to get right *before* it freezes, because `document` is immutable once assigned (#83).

Three rules now gate `POST`/`PATCH /api/v1/rep-specs`, checked by the same parser the renderer uses so a document that validates is one that renders:

- Every `{namespace.key}` drawn from the `rep_fields` bag must appear in `required_fields` - the two used to be able to diverge silently.
- `source_revision.*` (`id`, `date`, `fingerprint`, `captured_at`) is supplied per replication occasion and is **rejected** in `required_fields`; no bag can hold it.
- The template must carry `{source_revision.id}` or `{source_revision.fingerprint}`. A date-discriminated path renders one key for two revisions captured the same day, which returns from Replicator as `destination_conflict` - a conflict token for what is really a path-design error.

`POST /api/v1/info-items` gains one 422 case: `rep_fields` that satisfies `required_fields` but cannot produce a path segment (`"WA LCB"` is present, non-null, and not a segment) is refused with `code="rep_fields_unrenderable"`. Assignment is the last synchronous moment to fix either side. The same pre-flight runs in `assign_rep_spec`.

**Breaking for existing documents in principle, no-op in practice:** a template that validated before can 422 now. The production registry holds zero RepSpecs, which is exactly why the tightening lands now rather than after the first document freezes.

**Bag values carry no path structure.** A value must match `[A-Za-z0-9._-]`, so `"co/active-licenses"` is refused where `"co-active-licenses"` is not - structure belongs in `path_template`, which is the record of how an artifact's URL was produced. Values are refused rather than slugified: the rendered path becomes a citable `public_url`, and two values that sanitize alike would collide.

## v4.13.0 (2026-08-17)

[service] **`info_items.watcher_item_id` dropped** (archiver#142). Migration `b3f61a20d7c4`. No API surface change - the column was never serialized.

The last structural trace of the Watcher HTTP edge. It stored *Watcher's* primary key on an *Archiver* row, which is precisely the coupling the #137 epic set out to remove; announcements key on Archiver's own `info_item_id` and Watcher reconciles against that.

Its two remaining readers went first, in v4.12.0: the panel's state key became announceability, and the delete route's orphan warning re-keyed onto the `watch_status` row - evidence *from Watcher* that it is scheduling the item, rather than a stale local pointer. That re-key also fixed an under-fire the old column had hidden: `watcher_item_id` was only ever set by the retired HTTP push, so every post-cutover item deleted silently.

**`downgrade()` restores the shape, not the values.** Watcher's ids were recorded nowhere else and the only reader that could re-fetch them is deleted, so a downgrade yields an all-NULL column - which is what a post-cutover registry would hold regardless.

## v4.12.0 (2026-08-17)

[service] **The Archiver→Watcher HTTP edge is gone: SDK, provisioning push, live-drift timer, and the client-drift watcher half all deleted** (archiver#142, step 4 of the #137 epic). No migration; no change to any request or response shape.

The trigger regex fires on `src/api/routes/`, but the OpenAPI snapshot is byte-identical: what left those two route modules was a `Depends(get_watcher_client)` and the post-commit calls behind it, neither of which was ever part of the wire contract. The entry is here because the *cluster* contract changed - Archiver now reaches Watcher on `info.registry` and nowhere else.

**What was deleted.** `clients/watcher-python/` (the vendored SDK and its committed `watcher-openapi.json`), `src/core/watcher_provisioning.py` (`provision_on_create`, `sync_on_source_swap`, `sync_on_spec_update`), the three SDK-backed dashboard routes (`begin-watching`, `check-now`, `resync-watcher`), the `/dashboard/health/watcher` badge, the per-item Watcher deeplink, the `watcher-live-drift` systemd timer with its three scripts, and the one-time watch-spec import tooling now that #150's import has landed. Five environment variables go with them - `WATCHER_BASE_URL`, `WATCHER_PUBLIC_BASE_URL`, `WATCHER_API_KEY`, `ARCHIVER_WATCHER_PUSH_ENABLED`, `ARCHIVER_ALLOW_WATCH_IMPORT` - and should be deleted from `/etc/archiver/.env`.

**The panel's state key moved, which is the one behavioural change.** `build_watch_context` chose between `watching` / `no_status` / `not_watching` by reading `info_items.watcher_item_id` first. Announcements never populate that column - provisioning was its only writer - so leaving the key in place would have reported `not_watching` for **every** item after this change: an inversion rather than a failure, and silent. The successor is announceability (`is_announceable`), an active binding whose source carries non-empty `source_specs` - the same predicate `_collect_full_set` publishes by, and the one the pause and cadence affordances were already gated on. "Watched" now means "in the announced set", which is the whole of the contract with Watcher. The `no_status` / `not_watching` distinction is preserved, as archiver#151 requires.

**"Begin Watching" is not replaced, deliberately.** Watching stopped being an action and became a consequence of registry state, so the `not_watching` panel states what closes the gap - bind an active source with extraction specs - instead of offering a button that could no longer do anything. The `_clear_stale_watcher_link` self-heal and the 409-adoption recovery go the same way: both existed to notice that Archiver's copy of *Watcher's* primary key had diverged from reality, and level-triggered reconciliation against Archiver's own `info_item_id` leaves no such key to diverge. Confirmed rather than assumed, as the issue asked: after this change they have zero callers.

**Operational consequence, recorded in `deploy/README.md`.** Item-level pause is now Archiver's dashboard and only Archiver's dashboard; a Watcher-local pause is reverted on the next announcement. Host-level break-glass is `domain_suspended`, untouched by reconciliation because it is mechanism rather than policy. Archiver is therefore a single point of operational dependency for stopping one item - the accepted price of a single control plane.

`info_items.watcher_item_id` itself survives this release as a vestigial column, dropped separately once the last legacy rows are confirmed uninteresting.

## v4.11.0 (2026-08-15)

[service] **The dashboard control plane is local: pause/resume and cadence are writes to `info_items` plus an announcement, not calls to Watcher** (archiver#158, steps 6-7 of the #137 epic). No migration; the columns landed in #150.

Strictly, no path in the changelog's trigger regex changed - this is dashboard and core-service code. It gets an entry anyway because it changes **what Watcher receives on a live bus contract**: registration now announces the operator's chosen cadence instead of the column default, and pause state arrives via `info.registry` rather than a PATCH.

**What moved.** `toggle-watch-active` was `patch_watched_item(is_active=…)`; it is now an `UPDATE` on `watch_active` plus `announce_info_item` in one transaction. Registration writes `watch_spec` and `watch_active` *before* the announce, so an item's very first registry frame carries the policy the operator picked - previously the cadence rode the provisioning call as `schedule_config` while `watch_spec` kept its default, and the first announcement disagreed with the form. A **cadence editor** appears on the InfoItem detail panel in both provisioned states - `watching` and `no_status` - because a freshly registered item sits in `no_status` until Watcher's first status frame, which is exactly when an operator wants to revise the cadence they just picked. Post-registration cadence had no affordance at all before, because the live value was Watcher's. It replaces the whole document rather than merging, so "delegate to the consumer's default" stays reachable once an interval has been set.

**Both policy affordances - pause/resume and the cadence editor - are gated on an announceable source**, not on the Watcher link. The link outlives the binding - deactivate an item's primary source and the panel still renders `watching` - and mutating policy on an item that cannot announce live emits a *tombstone* and burns a generation, which then reads as drift on the same panel for an item where nothing is wrong. Re-sync stays available: it is how the operator gets out of that state.

**The archived-item guard is deliberately gone.** Watcher used to 409 pause/resume on an archived WatchedItem, which the dashboard caught and flashed. Archiver models no per-item archived state - only `domains.archived_at` - so there was nothing local to evaluate. The design already settled the analogous case: a Watcher-local pause is *reverted* by reconciliation, and the break-glass is host-level `domain_suspended`, untouched because it is mechanism rather than policy. Archive is the same shape. It now surfaces as `applied_active != active` on the return leg, which the panel already renders - visible divergence rather than a silent rejection.

**Two new operator switches**, both documented in `docs/DEPLOYMENT.md`. `ARCHIVER_WATCHER_PUSH_ENABLED=0` disables every outbound Watcher *write* while leaving the client and the dashboard's deeplinks intact - the dual-run switch design step 7 calls for, and the reason it gates writes rather than the client is that unsetting `WATCHER_BASE_URL` would also take out unrelated reads. `ARCHIVER_ALLOW_WATCH_IMPORT=1` is now required to arm `scripts/import_watch_specs.py --apply`: its writes are blind overwrites, safe only while the dashboard did not write these columns, and a stray run would now clobber operator-authored policy *and announce the clobber* as desired state. Both follow `ARCHIVER_ALLOW_PRODUCTION_DB`'s posture - keep them out of env files.

**Not yet done:** the dual-run observation itself, which is a production act rather than a test - re-run the import, flip the push off, edit a real spec, confirm propagation and `applied_generation` catch-up. #158 stays open until that is recorded on it.

## v4.10.2 (2026-08-14)

[service] **No `info.registry` announcement carries generation 0 any more** (archiver#161). Migration `e3a71c40b9d2` lifts every un-bumped `info_items.announcement_generation` to 1 and stamps `announced_at`.

**The ambiguity was on the return leg, and it failed in the wrong direction.** `info.watch-status` spells "Watcher has never reconciled any announcement" as `applied_generation = 0` - the co-core type is `ge=0`, so 0 is the only spelling available. With generation-0 *announcements* also reachable, that wire value collapsed two states: never reconciled, and correctly reconciled at 0. For the #151 drift detector (`applied < announced`) an item announced at 0 and not yet applied read **clean**, which is the lie-in-the-safe-direction inversion the whole channel was designed against. Three of Watcher's four watched items sat at `applied_generation = 0` in production on 2026-08-14, reconciled from real snapshot frames - and the panel suppresses drift entirely below generation 1, so the detector was not merely ambiguous for those items, it was off.

**The zeros were data, not a producer bug.** The delta path already had the floor: `_bump_generation` increments before the payload is built, so its minimum is 1. Only the snapshot could republish an un-bumped row, and there were exactly two such populations - rows predating `f5c522f65657` (which added the column with `server_default="0"`), and rows the #150 import classed `unchanged`, whose early return skips the announce that would have healed them. The backfill lifts them; every future item passes a bump site before its first announcement, so no producer change was needed for the floor to hold. Consumers need no change either: apply-iff-greater is total over the shift, `1 > 0` fires, and the next full set re-announces each touched key once.

**The backfill's scope is narrower than "every un-bumped row", and that is the load-bearing part of it.** It touches only rows the snapshot publishes *live* - active binding, non-empty `source_specs`. A row that is unbound or bound to a spec-less source announces nothing at generation 0, because both revoked lists filter on `announcement_generation > 0`; lifting one to 1 would make it start tombstoning a key no consumer has ever held, republished every period forever, and would falsify the snapshot's own rule that never-announced keys are absent from the full set. Those rows stay at 0 and heal the ordinary way, on their first real mutation.

**The type stays `ge=0`.** The return leg needs 0 as its sentinel, so the floor is a producer invariant rather than a contract narrowing. It is now enforced where it can be observed: a live snapshot entry at generation 0 is logged as an anomaly - post-backfill that condition means an announceable item reached the snapshot without passing any announce site, i.e. a missing call site - and published anyway, since skipping would drop a real item from the registry and bumping would break the snapshot's read-never-bump rule.

**Ordering note for #158:** land this before the control-plane dual-run. That issue's acceptance evidence is read off the drift detector, and until this migration runs the detector is dark for the majority of production items.

## v4.10.1 (2026-08-14)

[service] **The watch-status tail can no longer stall on a message it cannot apply** (archiver#151, code-review round 1). Migration `c81f4a2e7d36` widens `watch_status.health` and `applied_interval` to `TEXT`.

**The stall was real and demonstrated, not theoretical.** With no DLQ on this stream kind and a cursor that only advances on a successful apply, *any* permanent write failure was retried forever - the same frame, the cursor pinned, and the journal falling quiet once log throttling kicked in. A total silent stall of the stream that exists to detect silent drift. The trigger was in reach: both fields are unconstrained `str` on the co-core contract, `health`'s vocabulary is documented as expected to grow, and the columns were `String(100)` / `String(20)`, so a longer-than-expected token would have wedged the consumer. Failures are now classified - `DataError`, `IntegrityError`, `ProgrammingError`, and `NotSupportedError` are logged at ERROR and skipped past (safe here precisely because this is last-write-wins state: the producer's next republish restores what a skip dropped), while everything else still rewinds and retries. The classification is an allow-list on purpose: an unclassified failure keeps retrying loudly rather than silently eating the stream.

**A cleared Watcher link no longer strands an item.** When a WatchedItem is deleted in Watcher, the next action clears `watcher_item_id` - but a cached status row could outlive that clear and keep the panel rendering `watching`, with no "Begin Watching" affordance and no way to re-provision from the UI. The panel now decides on the link *before* the cache row, and `_clear_stale_watcher_link` drops the row in the same transaction; the invariant does not depend on the cleanup having run. The same fix stops a dead WatchedItem's health being reported as a re-provisioned item's.

Also: an applied generation *ahead* of the announced one renders as an anomaly rather than a ✓ (it means the registry no longer knows what it published), and the undecodable-frame path no longer seeks the cursor to a sentinel `"?"` before the guard meant to prevent exactly that.

## v4.10.0 (2026-08-13)

[service] **The `info.watch-status` consumer - the panel renders from local state, and drift is visible** (archiver#151, step 4d of the #137 epic). Archiver now tails Watcher's scheduler-status broadcast (contract cannobserv#321, v0.9.2; producer CannObserv/watcher#264, still pending - until it publishes, every item honestly renders the new "no status yet" state) into a persisted `watch_status` cache, and the watched-item panel renders from that cache with **zero SDK calls**. The four action buttons still ride the SDK until the control-plane cutover (#158) and teardown (#142).

**Migration `a7c3e91d5b02`**, four surfaces: `watch_status` (LWW cache, one row per InfoItem; tombstones delete the row), `bus_tail_cursors` (groupless tails have no server-side cursor - restart is a delta, not a `0-0` replay; advanced in the same transaction as each apply), `info_sources.last_observed_at` (durable provenance - "verified current as of T", which a change-only pipeline structurally cannot assert; a **reported lower bound**, written monotonically onto the active binding and only when the observation postdates it), and `info_items.announced_at` (stamped in the same atomic UPDATE as the generation bump - the drift detector's clock, since `changes_outbox.published_at` is prunable under the #141 retention split).

**The drift detector.** The panel shows announced generation against applied - "gen 9 announced · 7 applied - drift, 40m" - escalating to an alert past 15 minutes. This answers #140's open question 8 without an ack path: a broadcast fact, strictly stronger than the HTTP push ever was (the PATCH confirmed receipt, never application). A cadence-only divergence is caught separately via `applied_interval`; next-due derives from it (announced interval as fallback) so the panel never reports a schedule Watcher is not running.

**Consumer posture:** groupless `AsyncBusTailReader`, no DLQ (an undecodable frame is logged and durably skipped; the periodic republish is the repair), and gated on `ARCHIVER_REDIS_URL` alone - deliberately not `ARCHIVER_BUS_CONSUMER`, whose whole point is group-PEL membership a tail does not have. `health` is treated as an open vocabulary: `"ok"` is the only value that means healthy. Nothing on this path can block a registry write.

The SDK-era 404 self-heal survives on the action paths (`sync_on_source_swap` now reports `NOT_FOUND` explicitly, since the render path can no longer observe a 404); its deletion is #142's call, gated on confirming reconcile + this stream subsume it.

## v4.9.0 (2026-08-13)

[both] **The registry announcement producer - `info.registry` is live, SDK v5.4.0** (archiver#141, step 4c of the #137 epic). Archiver now broadcasts desired registry state on a durable stream and Watcher reconciles against it (watcher#254's consumer is already deployed and tailing). This replaces the delivery model behind `sync_on_spec_update`'s best-effort PATCH - the silent-permanent-drift bug where a failed push left Watcher extracting against an old spec forever with nothing detecting it. The HTTP push stays until the #142 teardown; both paths are idempotent, so the dual-run is safe.

**Deltas are transactional.** Every registry mutation route - create, bind, binding deactivation, both swaps, watch-spec, watch-active, delete, and the source-spec edits on both surfaces - writes its announcement to `changes_outbox` in the mutation's own transaction via one shared service (`src/core/services/registry_announcement.py`). A rolled-back mutation leaves no orphaned announcement; that transactionality is the entire point. Ordering rides `info_items.announcement_generation` (new column, migration `f5c522f65657`), bumped via an atomic `UPDATE … RETURNING` - never read-modify-write, which under concurrency writes N+1 twice and makes consumers discard the second announcement as a duplicate. Consumers apply iff greater.

**The emit rule.** Active primary binding + non-empty `source_specs` → live; previously announced without either → `revoked` (silence would leave the consumer fetching a retired URL - the drift bug again); never-announced and unannounceable → nothing. A source mutation fans out to every item it actively backs. Swaps announce exactly once with the final state - revoked-then-live would make the consumer destroy and recreate its row, losing every Watcher-local column.

**Deletion tombstones are durable.** `DELETE /info-items/{id}` now records a `RevokedInfoItem` row (new table, same migration) in the deletion's transaction and emits `revoked: true`. The table exists because the snapshot must keep republishing tombstones after the item row is gone - absence-from-a-full-set is deliberately not the delete signal.

**Snapshots bound the failure cases.** A full-set republish direct to the stream (bypassing the outbox - no pruner exists) at startup and every `ARCHIVER_REGISTRY_SNAPSHOT_INTERVAL` (default 1h). Generations are read, never bumped, so a healthy consumer ignores the whole set. **No retry on this path** - the next period is the repair; stated in the `deploy/README.md` streams table rather than left assumed. Operator republish-now: `POST /api/v1/tools/republish-registry-announcements` (202; 409 when the bus is dormant).

**Retention is a consumer contract, not housekeeping.** `info.registry` is excluded from the fact stream's periodic `XTRIM` and instead carries `BusPublish.maxlen` on every publish (`ARCHIVER_REGISTRY_STREAM_MAXLEN`, default 50k, sized from key count × sets retained): consumers boot by replaying from `0-0`, so the floor is one full set plus the deltas since - a `MAXLEN` sized for `info.changes` would silently violate it.

## v4.8.0 (2026-08-11)

[both] **`DELETE /info-items/{id}` - the registry gains an exit, SDK v5.3.0** (archiver#141, step 4c of the #137 epic). Until now the registry had **no way to delete an InfoItem**: both existing `@router.delete` routes are sub-resources (a source binding, a rep-spec assignment), and there is no soft-delete column. The only exit was raw SQL.

That is a problem specifically because of the announcement channel this issue builds. "Gone from the registry" is announced as a `revoked: true` tombstone, and a tombstone has to be written to `changes_outbox` in the deletion's **own transaction** - which raw SQL cannot do. A psql `DELETE` therefore skips its announcement silently, and every consumer keeps the key forever. The hourly full republish does not repair it: `revoked` is an explicit tombstone precisely so that absence-from-a-full-set is *not* the delete signal (a producer that dies mid-republish would otherwise deprovision the cluster). The route exists to give that tombstone a transactional home; it emits nothing yet, because the announcement service does not exist yet.

**Cascade scope.** The item's bindings and rep-spec assignments go with it - both FKs are `ON DELETE CASCADE`. The InfoSource and its SourceRevisions do not: an InfoSource can be the active primary for several InfoItems, and `source_revisions` keys on `info_source_id`, so its `RESTRICT` never sees an item delete. 404 on an already-deleted item rather than a silent 204 - an operator who deletes the wrong ULID twice should learn the second call did nothing.

**Known gap.** Nothing tells Watcher. The Watcher SDK has no delete, and adding one would be a new HTTP push in the direction this epic is removing - the announcement is the designed channel. Until watcher#254 consumes tombstones, a deleted InfoItem's WatchedItem must be removed in Watcher by hand. Deleting an item whose `watcher_item_id` is set logs a WARNING naming both IDs, so the pending cleanup is discoverable from journald rather than only from the docs.

[service] **co-core pinned to `>=0.9.3,<0.10`** (archiver#141 step 0, cannobserv#324). Five minors in one jump from `0.8.1`; additive on every surface Archiver touches. The floor matters in the unusual direction: `0.9.2` will happily build and publish a `registry_announcement` that `0.9.3` rejects, and `info.registry` is a config/state stream with **no DLQ**, so a loose message read by a tight consumer is dropped with nowhere to land.

[service] **A dead-lettered outbox row now records the `__cause__` chain.** `last_error` held `repr(exc)` only - for co-core's `BusMessageAnomaly` wrappers that is the event_type and nothing else, while the sentence naming the offending field and its remedy lives on the chained pydantic `ValidationError`. For a build-phase failure `last_error` is the *entire* diagnostic available: the phase is pure, so there is no retry to observe and no stream entry to inspect. The ERROR log gains `exc_info` so the full traceback survives the row's 1000-char truncation.

## v4.7.0 (2026-08-11)

[both] **Archiver owns scheduling policy - `watch_spec` + `watch_active`, SDK v5.2.0** (archiver#150, step 4b of the #137 epic). Cadence and active/paused state were Watcher's, round-tripped over the SDK; they become two columns on `information.info_items`.

**Two columns, not one document.** `watch_spec` is a validated JSONB document carrying *cadence only* - `{"schema_version": 1, "interval": "1d"}`, checked against the new `src/core/watch_spec_schema/v1.json`. `watch_active` is a nullable boolean carrying per-item pause state. They are separate because a policy document shared across items by a future reusable-policy table could not carry per-item pause, and because co-core v0.9.2's `RegistryAnnouncementState` types `active` on the announcement envelope beside `revoked` - giving the three-state distinction (revoked / paused / scheduled) a contract-level schema guarantee that an untyped dict key never had.

**Both defaults mean "no opinion yet."** `watch_spec` defaults to `{"schema_version": 1}` with **no interval**: absent means "the consumer applies its own default", which may be a per-domain `default_schedule_config` rather than a global constant - three of the four production WatchedItems carry no per-item cadence at all, so a resolved default would have fabricated one for each. `watch_active` defaults to `NULL` for the same reason in the other direction: defaulting `true` would announce every paused item as unpaused the moment the producer lands. The schema validates the interval *grammar* (`^[0-9]+[smhd]$`); the four options the dashboard offers stay in `src/dashboard/cadence.py`.

New HTTP surface: `PUT /info-items/{id}/watch-spec` (whole-document replace - a merge would make "no interval" unreachable once one had been set), `PUT /info-items/{id}/watch-active` (`{active: bool}`, required, idempotent), and `POST /tools/validate-watch-spec`. Two routes rather than one body because the fields need opposite absence rules, and so a pause is not a read-modify-write of the cadence document. A document that still nests `active` is rejected with 422 rather than silently dropped - on the wire `watch_spec` is an untyped dict, so that rejection is the only thing between a pre-rework client and a paused item being announced as scheduled.

`watch_spec` and `watch_active` are additive on `InfoItemOut`; both are generated-only on the SDK, with no hand-written wrapper because no SDK consumer needs one yet. **`watch_spec` is a required response field, so deploy the service before bumping an SDK pin to v5.2.0** - a 5.2.0 client reading a 4.6.x response raises on the missing key.

**No dashboard behaviour changes.** Pause/resume still PATCHes Watcher and cadence still displays Watcher's `default_schedule_config`; the control-plane cutover lands with the announcement channel, so the flip happens once against a live path rather than leaving authoritative-looking columns that nothing enforces.

`scripts/import_watch_specs.py` carries the live values across. It joins from Watcher's `archiver_info_item_id` rather than Archiver's drift-prone `watcher_item_id`, dry-runs by default, commits per row so one unreachable item does not discard the rest, exits non-zero on anomalies, and is idempotent **by design** - it runs once here and again immediately before the announcement producer's first publish, because Watcher stays authoritative in between. Runbook: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

## v4.6.0 (2026-08-09)

[both] **SourceRevision records observation provenance - `source_media_type`, `spec_fingerprint`, `command_id`, SDK v5.1.0** (archiver#139, step 3 of the #137 epic). Three new nullable `information.source_revisions` columns, all three additive on `SourceRevisionOut`.

They exist because the forthcoming `content.revisions` consumer receives them on `SourceRevisionObservedEvent` (cannobserv#301) and had nowhere to put them. Read-only for now: no request body accepts them, so rows written through `POST /source-revisions` carry `null` in all three, and existing rows are unaffected - no backfill.

- **`source_media_type`** is what the *origin* served. It does not duplicate `content_media_type`, which describes the text extracted under `source_specs` - an HTML page is served `text/html` and the text extracted from it is not, so the two differ for one revision and neither substitutes for the other. It inherits `BlobAvailableEvent.media_type`'s normalization (charset dropped, `application/octet-stream` for an absent header), so it cannot express "the origin sent no `Content-Type` at all".
- **`spec_fingerprint`** identifies which `source_specs` the producer extracted under. **Recorded and compared, never enforced** - a value that disagrees with the InfoSource's current specs does not invalidate the revision and does not fail the write. archiver#140 moves spec delivery onto an eventually-consistent announcement channel, making "extracted under a superseded spec" an expected transient state. Without the column, *the origin changed*, *our extraction spec changed*, and *the producer was behind on announcements* are one indistinguishable new fingerprint. The comparison itself landed later in this same release - see the `spec_match` / `spec_position` entry below.
- **`command_id`** correlates the revision back to the `content.fetch` command that produced the bytes.

SDK: `SourceRevisionOut` gains the three optional fields; no wrapper signature changes. Consumers on v5.0.0 keep working - additive response fields only.

[service] **Archiver ingests SourceRevisions from the bus - new `content.revisions` consumer** (archiver#139, answers #118). Its **first consumer role**; it has only ever produced. Watcher publishes `source_revision_observed` (cannobserv#301, co-core ≥0.8) and the registry decides what to persist, replacing Watcher's `POST /source-revisions`.

The write goes through the same `record_revision` call the HTTP route makes, so `source_revision_captured` on `info.changes` is unchanged for existing subscribers - the outbox row still commits in the revision's transaction, and the event is still keyed on `source_revision_id`. Idempotency is the existing `(info_source_id, content_fingerprint)` constraint, which makes at-least-once redelivery a no-op emitting no duplicate event. Archiver allocates the `source_revision_id`: it is deliberately absent from the wire, because a service that does not own the registry does not mint registry ids.

Operationally:

- **Group `archiver.revisions`** on `content.revisions`, created at `0` rather than `$` so nothing published before the group existed is dropped. Consumer-group lag is now Archiver's own health concern for the first time - threshold work is #130.
- **Gated on `ARCHIVER_BUS_CONSUMER=1`**, set only in `deploy/archiver.service`. Presence of `ARCHIVER_REDIS_URL` is not sufficient: consuming *removes* messages from the group, so a stray process sourcing `/etc/archiver/.env` would silently swallow revisions. Same never-in-an-env-file rule as `ARCHIVER_ALLOW_PRODUCTION_DB`.
- **Ack strictly after commit.** A crash between the two redelivers into an idempotent write; the other order loses a revision.
- **Unknown `info_source_id` is ack-and-drop** with a WARNING - the registry is the authority on what exists. Unusable or undecodable frames go to `content.revisions.dlq`; transient failures stay pending for redelivery or `XAUTOCLAIM`.
- **`blob_uri` lands in `content_cache_uri`, not durable storage.** It is a VM-local `file://` on Replicator's host with a TTL clocked from last fetch reference. An absent `blob_expires_at` records absence rather than a guessed horizon.

**`spec_fingerprint` is now compared, not only recorded - new `spec_match` / `spec_position`** (cannobserv#309, co-core ≥0.8.1). This entry originally shipped the recording half alone, because the contract said only that the value be *stable for a given spec*: Archiver held the authoritative `source_specs` with no way to derive the same string the producer had, and reimplementing the producer's derivation would have flagged mismatches on specs that never changed. co-core now owns the derivation (`co_core.pure.extract`), so both sides run one function.

Two new nullable columns, additive on `SourceRevisionOut`, computed at ingest on **both** write paths (inert on the HTTP path, which reports no fingerprint):

- **`spec_match`** - `current` (matched a spec the registry still holds), `superseded` (**the flag**: well-formed and matching none of them), or `incomparable`. `NULL` means nothing was reported to compare.
- **`spec_position`** - which `source_specs` index the producer extracted under, set only for `current`. `0` is the primary spec; **anything higher is selector rot in progress** - the primary stopped matching and the producer fell through to a cross-check alternative. Arguably the more actionable of the two signals, and it exists only because the derivation is per-spec rather than over the whole list.

**Every uncertain branch resolves to `incomparable`, never `superseded`** - an unrecognised derivation tag, a malformed value, or `source_specs` of our own with no canonical form. That asymmetry is the design: a false mismatch is indistinguishable from the real condition the field exists to detect. Two of those rules come from the contract rather than from registry policy - an absent fingerprint is not a mismatch (a producer that has not adopted the field yet would otherwise flag on every revision), and a derivation this co-core cannot compute must skip.

All three `spec_*` columns track the **most recent** observation of a revision, not the one that created it: a re-observation is an idempotent no-op for the row's identity but refreshes the verdict (and emits no event). Otherwise a registry that moved to a new spec would leave already-recorded content asserting `current` for a spec it no longer holds - and a producer stuck on the old spec, the case the flag exists for, would never raise one. The WARNING fires on a change of verdict rather than on every at-least-once redelivery.

Still **flag, never reject**: nothing here fails a write, and `superseded` / fallback positions are logged at WARNING alongside being stored. Because appending a cross-check alternative changes the list but not the fingerprint of the spec in use, a spec edit does not flag every subsequent revision - the flag fires when the fallback actually moves.

Dependency floor moves to `co-core>=0.8.1,<0.9` (from `>=0.8,<0.9`); the derivation does not exist below it.

**Minor validation tightening on `content_fingerprint`.** The rule moved to `src/core/fingerprints.py` so both write paths share it, and testing it directly surfaced a hole: the pattern was `^sha256:[0-9a-f]{64}$` matched with `re.match`, and Python's `$` also matches immediately *before* a trailing newline - so `"sha256:<hex>\n"` was accepted. Under the `(info_source_id, content_fingerprint)` uniqueness key that is a second spelling of one digest, and therefore a second row rather than an idempotent no-op. Now matched with `fullmatch`. A request body whose fingerprint carries a trailing newline changes from **201** to **422**; no stored row can have been affected without already being a duplicate.

`POST` and `PATCH /source-revisions` are unchanged and stay - they are the authoring/backfill path, and retiring them is a separate call from retiring Watcher's use of them (CannObserv/watcher#253, which must land *after* this).

## v4.5.1 (2026-07-29)

[service] **Outbox publisher dead-letters poison rows instead of retrying them forever** (archiver#107). New nullable `information.changes_outbox.dead_lettered_at` column; the unpublished partial index (`ix_changes_outbox_unpublished_created`) is narrowed to `published_at IS NULL AND dead_lettered_at IS NULL`.

The drain loop now distinguishes *permanent* from *transient* per-row failures. A **deterministic** build failure - unknown `event_type`, or an unvalidatable payload (e.g. the pre-`bindings` legacy `source_revision_captured` rows that flooded the journal on the archiver#109 activation) - stamps `dead_lettered_at` on the first failure, so the row stops being selected. A **transient** publish failure (Redis down/slow/loading - the builtin and redis-py `ConnectionError`/`TimeoutError` plus `BusyLoadingError`) retries **indefinitely** and is exempt from the dead-letter ceiling, so a long-but-genuine outage can never silently drop a valid event. A high ceiling (`MAX_PUBLISH_ATTEMPTS = 100000`, ~a day of continuous failure) is a pure backstop that retires only a **non-transient** publish failure (e.g. a server-side `ResponseError`/`WRONGTYPE`) that persists past it. Dead-lettering logs at ERROR with `row_id` / `event_type` / `reason`; `payload` + `last_error` are kept in-row for post-mortem. No API/schema/SDK surface change; the `.dlq` stream + replay story is deferred to Phase 3 (Replicator).

## v4.5.0 (2026-07-28)

[service] **Change-bus producer swapped onto the shared co-core bus layer; `info.changes` wire envelope reshaped** (archiver#106, Phase 2b of #72). Depends on **co-core / co-core-aio v0.5.2** (cannobserv#261 bus layer + cannobserv#263 redis-pin fix).

The outbox drain loop no longer hand-rolls the XADD. It now reconstructs each stored event into its typed co-core model and publishes via `co_core_aio.bus.AsyncBusPublisher.execute(BusPublish(...))`, building the wire fields with `co_core.pure.adapters.bus.envelope.to_wire`. The typed payloads (`SourceRevisionCapturedEvent` / `InfoItemPrimaryChangedEvent` / `InfoItemBinding`) moved to **co-core** (`co_core.pure.models.changes`, lifted in cannobserv#261); archiver's local `src/core/changes/payloads.py` and the ad-hoc `RedisLike` Protocol are deleted. Emit sites now build the strict `*Emit` subclasses (`extra="forbid"`).

- **Wire change (`info.changes` consumers).** The XADD field set changed from the ad-hoc `{key, payload}` to the canonical envelope - `key` / `payload` / `event_type` / `schema_version` / `occurred_at` / `content_type`. `payload` is unchanged (the full event JSON, self-describing). **Safe now - nothing consumes `info.changes` yet** (Replicator, the first consumer, arrives in Phase 3).
- **Idempotency-key fix.** The old publisher keyed *every* event on `source_revision_id`, so `info_item_primary_changed` shipped with an empty `key`. co-core's `idempotency_key` now derives the correct per-type key (the `{info_item_id}:{new_info_source_id}` composite for primary-changed).
- **Outbox unchanged** - still archiver-owned, still the producer-side delivery guarantee. Event payloads (schemas, `schema_version` values) are byte-for-byte identical; only the transport wrapper and the source-of-truth for the models changed.
- **Dependency:** `co-core-aio` pin gains the `[bus]` extra. Its extra briefly pinned `redis<7` - a spurious *client*-library ceiling (the Redis **server** ≥7.0 floor it was derived from can't be expressed as a client pin, and redis-py 7.x has no relevant break); fixed upstream in **cannobserv#263** (co-core/co-core-aio **v0.5.2** relaxes it to `redis<8`). Archiver locks co-core/co-core-aio **0.5.2** and stays on redis-py **7.4.1** - no net redis change.

Also resolves archiver#105 (transitive co/v1 wire bump, wp#568) for the archiver - the service has no direct co/v1 call sites, so being on co-core v0.5.1 is the whole remedy.

## v4.4.0 / SDK v5.0.0 (2026-07-21)

[both] **Retire the `info_item_source_revisions` pin table - `POST /info-items/{id}/source-revisions` removed, SDK v5.0.0** (archiver#101, 2026-07-21). **Breaking.**

The per-item revision *pin* table served two purposes that both dissolved across earlier refactors: an automatic content timeline (never wired - post-#185 the standalone Watcher writes `source_revisions`, not pins) and explicit revision pinning (zero automatic writers, zero downstream consumers). An InfoItem's content timeline is a query over its InfoSource bindings (active primary + previous primaries), not this table. No bus event, Replicator, or other reader depended on it.

Service changes:
- **Removed** `POST /api/v1/info-items/{info_item_id}/source-revisions` (the `bind_source_revision` endpoint) and its request/response models `InfoItemSourceRevisionCreate` / `InfoItemSourceRevisionOut`.
- **Migration** `4413805453dd` drops `information.info_item_source_revisions`. **Irreversible data drop** - the table had a public write path, so a production DB may hold operator-created pin rows; `downgrade` recreates the table but NOT its rows. The migration logs the pre-drop row count; confirm it is acceptable before `alembic upgrade head` on production. No data any *reader* consumed is lost.
- Core: removed the `bind_revision` tool and the `InfoItemSourceRevision` ORM model.
- The `source_revision_captured` and `info_item_primary_changed` bus events are unchanged - neither referenced pins.

SDK changes (v4.3.0 → **v5.0.0**):
- **Removed** `ArchiverClient.bind_revision(...)` and the `InfoItemSourceRevisionOut` export. Callers pinning revisions have no replacement - the operation no longer exists. The top-level `post_source_revision` / `patch_source_revision_cache` methods (the `/source-revisions` record + cache endpoints) are unaffected.

## v4.3.0 (2026-07-20)

[both] **RepSpec documents are editable while draft - `PATCH /rep-specs/{id}`, SDK v4.3.0** (archiver#83, 2026-07-20).

RepSpecs were POST/GET-only and immutable once written. They are now *tiered*-mutable. Design record: `docs/plans/2026-07-20-83-rep-spec-document-editing-adr.md`.

| Tier | Condition | Mutable |
|---|---|---|
| 1 | always | `name` |
| 2 | **draft** - zero assignment rows, active *or* deactivated | `document` |
| 3 | any assignment row exists | nothing - clone + migrate (#95) |

The freeze is not conservatism for its own sake: `InfoItemRepSpec` is effective-dated, so an assignment row asserts which document produced the artefact at its `public_url`. Rewriting an assigned spec's document in place would make that unverifiable. The draft gate therefore counts **all** assignment rows, including deactivated ones - a deactivated assignment still means a replication run happened under that document.

`provider` is frozen in every tier, drafts included. Document updates are whole-document **replacement**, not merge patch (merge cannot express key removal, which would make `object_options` entries unremovable under the envelope's `additionalProperties: false`).

Service changes:
- New `PATCH /api/v1/rep-specs/{rep_spec_id}` accepting `{name?, document?}` (`extra: forbid`). **Omitting** a field leaves it unchanged; explicitly sending `null` is a 422 (both columns are `NOT NULL`, so `null` has no "clear" meaning - conflating it with omission would silently swallow a malformed request). Omitting both is a no-op. Errors: 404 `lookup`, 409 `conflict` with `data.assignment_count`, 422 `schema` (validation failure or attempted provider change).
- `RepSpecOut` gains `updated_at: datetime | None` (additive) - **required and nullable**, matching the other nullable projections (`InfoItemRepSpecOut.deactivated_at` etc.): the server always emits it, null meaning never edited. Deliberately not backfilled from `created_at`.
- All three write paths that create or gate assignments now take `SELECT … FOR UPDATE` on the RepSpec row: `update_rep_spec` (when a document edit is requested - a name-only edit consults no gate and needs no lock), `assign_rep_spec`, and the atomic `POST /info-items` path via the new `lock_rep_specs` helper, which inserts `InfoItemRepSpec` rows directly rather than going through `assign_rep_spec`. The draft gate is a read-then-write; without the lock, under READ COMMITTED a concurrent assignment could be inserted between the count and the commit, landing a rewritten document on an assigned spec. `lock_rep_specs` sorts IDs before locking so two concurrent creates naming the same specs in different order cannot deadlock.
- Migration `291c95e00110` adds the nullable `information.rep_specs.updated_at` column. No backfill.
- Dashboard: document editor on the RepSpec detail screen for drafts; read-only "frozen" notice with the assignment count otherwise. Mirrors the InfoSource source-specs editor (HTMX in-place swap, toast on success, inline `role="alert"` error preserving submitted text, non-HTMX 303/422 fallback).

SDK surface changes (4.2.0 → 4.3.0):
- New `update_rep_spec(rep_spec_id, *, name=None, document=None) -> RepSpecOut`. Omitted kwargs are not sent (omit-on-`None`, matching `upsert_domain`) - so the SDK never triggers the server's explicit-`null` rejection. Raises `NotFound`, `Conflict` (`data["assignment_count"]`), or `ValidationError`.
- `RepSpecOut.updated_at` available on responses (additive, required-and-nullable).

## v4.2.3 (2026-07-19)

[sdk] **SDK v4.2.0 - generated tree regenerated (gains `/domains`), typed Domain methods, drift-gated** (archiver#92, 2026-07-20).

The committed `generated/` tree was stale (pre-v4.1: no `api/domains` module, no `DomainOut`/`PageDomainOut`, untyped `/health`). Regenerated from the current 27-path dashboard-pruned spec; a committed `clients/python/archiver-openapi.json` snapshot is now the contract-of-record (mirrors the watcher pattern), `regen.sh` refreshes snapshot + tree in lockstep, and the CI `client-drift` job now also gates `archiver` via `scripts/check_client_drift.py`.

SDK surface changes (4.1.0 → 4.2.0):
- `list_domains` returns `PageDomainOut`; `get_domain`, `upsert_domain`, `archive_domain`, `restore_domain` return `DomainOut` (previously raw dicts). `delete_domain` still returns `None`. Call signatures unchanged; `upsert_domain` keeps omit-on-`None` PATCH semantics.
- `list_info_sources` gains a `domain_name=` filter kwarg (additive).
- `InfoSourceOut.source_specs` (and the other spec-list response fields) now hold typed item models instead of plain dicts - use `.to_dict()` to recover the dict form. Inputs still accept plain dicts.
- `archiver_client.__version__` fixed - it was left at `4.0.0` by the 4.1.0 bump (the existing `test_version.py` guard now passes).

`GET /api/v1/domains`, `/info-items`, `/info-sources`, and `/rep-specs` declared `offset` with `ge=0` but no ceiling, so a value beyond `2**63 - 1` reached SQL as `OFFSET $2::BIGINT` and asyncpg raised `DataError`, surfacing as a 500. All four routes now declare `le=2**63 - 1`, so FastAPI returns a 422 validation error. Offsets up to and including `2**63 - 1` remain accepted. Consistent with the existing convention: the API 422s on out-of-range pagination params where the dashboard clamps (see `docs/UI.md`).

[service] **`build_id` on `GET /health`; BUILD_ID stamp marks dirty trees** (archiver#89).

`GET /health` now returns `{"status": "ok", "build_id": ...}` - `build_id` is read from the `BUILD_ID` environment variable and is `null` when unset. Additive field; existing consumers checking `status` are unaffected. New response model `HealthOut` in `src/api/schemas/health.py`.

The systemd unit's BUILD_ID stamp (`deploy/archiver.service`) switches from `git rev-parse --short HEAD` to `git describe --always --dirty`, so a service started from an uncommitted working tree reports `<sha>-dirty` instead of a clean SHA. Deploy note: the unit-file change takes effect only after the operator reinstalls the unit (copy to /etc/systemd/system + `systemctl daemon-reload`).

## v4.2.2 (2026-07-19)

[service] **Restore `ix_info_sources_domain_name`** (archiver#82).

Migration `fa99ef9f1dbd` recreates the index on `information.info_sources.domain_name`. It was dropped in `fff827419c6c` together with `fk_info_sources_domain_name` as ORM/DB alignment cleanup after #48 removed both from the model - not because the index was unwanted. Three read paths filter or group by the column (domain detail listing, its heading COUNT, domain list GROUP BY) and the table is expected to grow. **The foreign key stays dropped** - that remains a deliberate model decision; only the index returns.

No API or SDK surface change. Deploy note: plain `CREATE INDEX`, which takes a brief write lock; negligible at current table size, but use `postgresql_concurrently` if applying to a large instance.

## v4.2.1 (2026-06-13)

[service] **Health badges: distinguish non-200 from network error** (archiver#59).

`GET /dashboard/health/watcher` now uses `badge--warning` ("degraded") for reachable-but-non-200 responses, with the status code in the tooltip (e.g. "Watcher returned 503"). Network/connect failures still use `badge--danger` ("error"). `GET /dashboard/health/redis` tooltip now prefixes the exception class name (e.g. "ConnectionError: …") to distinguish timeout from connection refused.

**Breaking change (internal only):** `WatcherClient.health_check()` now returns `int` (HTTP status code) instead of `bool`. Callers must compare `== 200` rather than a truthy check. Only `src/dashboard/routes/index.py` calls this method.

## v4.2.0 (2026-06-10)

[service] **Watcher control-plane integration - provisioning hooks** (archiver#55, Steps 1-3).

`POST /api/v1/info-items` (when `initial_url` is supplied) and `POST /api/v1/info-items/{id}/info-sources` now attempt a best-effort WatchedItem provisioning/sync call to the Watcher service after committing. `PATCH /api/v1/info-sources/{id}/source-specs` pushes updated specs to Watcher for any InfoItem whose active binding points at the updated source. All three calls are post-commit and fire-and-forget: a Watcher failure is logged but does not affect the HTTP response or roll back the Archiver write. Provisioning is a no-op when `WATCHER_BASE_URL` / `WATCHER_API_KEY` are not set.

New DB column: `information.info_items.watcher_item_id VARCHAR(50) NULL` - stores the Watcher-allocated WatchedItem ID once a WatchedItem has been provisioned. Not yet surfaced in `InfoItemOut`.

## v4.1.1 (2026-06-05)

[service] **`page_title` added to `POST /api/v1/tools/preview-extraction` response.**

`PreviewExtractionResult` gains `page_title: str` - the value of the HTML `<title>` element extracted from the full document before any CSS/XPath selector narrows scope. Empty string when absent. Non-breaking additive field; existing consumers are unaffected.

## v4.1.0 (2026-06-04)

[both] **Domain registry + dashboard UX redesign** (archiver#49).

**Schema (service).**
- New `information.domains` table: `id` (ULID PK), `name` (VARCHAR 253 UNIQUE), `notes`, `is_active`, `archived_at`, `created_at`, `updated_at`.
- `info_sources.domain_name VARCHAR(253) NULL REFERENCES domains(name) ON DELETE SET NULL` - auto-populated from URL hostname at create time via `get_or_create_domain`.
- Three Alembic migrations: `create_domains_table`, `add_domain_name_to_info_sources`, `backfill_info_sources_domain_name`.

**New API routes (service).**
- `GET/PATCH/DELETE /api/v1/domains/{name}` - upsert/fetch/delete a domain.
- `POST /api/v1/domains/{name}/archive` + `/restore` - lifecycle transitions.
- `GET /api/v1/domains` - paginated list with `?is_active=` and `?archived=` filters.
- `GET /api/v1/info-sources` gains `?domain_name=` filter.
- `InfoSourceOut` gains `domain_name: str | None`.

**New SDK methods (4.1.0, backward-compatible).**
- `list_domains`, `get_domain`, `upsert_domain`, `delete_domain`, `archive_domain`, `restore_domain`.

*Housekeeping (2026-07-19).* `clients/python/uv.lock` now pins `archiver-client` at 4.1.0, matching the version `clients/python/pyproject.toml` has declared since this release. The lock was left at 4.0.0 here and only caught later (archiver#90). No functional change.

**Dashboard.** New workflow-first layout: Register flow (`/dashboard/register`), Domains pages (`/dashboard/domains/`), InfoItem hub page (5-section scroll replacing tabs), sortableChips Alpine component, expanded home page (CTA, health strip, domain overview, Recent Activity with Item column).

## v4.0.0 (2026-06-03)

[both] **InfoSource simplification - `source_specs` list, `url` column, no fragments** (archiver#48).

Ground-up simplification of the InfoSource and InfoItemSource data model. **Breaking API changes.**

**Schema.** `info_sources` table:
- `source_spec` (single JSONB object) → `source_specs` (mutable JSONB array of extraction specs)
- `url` promoted from computed column to a real `TEXT NOT NULL` column (not unique - multiple InfoSources may share the same URL for different extraction strategies)
- `parent_info_source_id`, XOR check constraint, and fragment pagination index removed
- `schema_version` column dropped (version lives inside each spec element)

`info_item_sources` table:
- `role` column and `ck_info_item_sources_role_values` CHECK constraint dropped
- Unique index condition simplified from `deactivated_at IS NULL AND role IS NULL` → `deactivated_at IS NULL`

**SourceSpec schema.** `target` section removed. Each spec element is now `{schema_version, extraction, fingerprint}` only.

**API changes.**
- `POST /info-sources`: body changes from `{source_spec, parent_info_source_id}` to `{url, source_specs}`. No more 409 on duplicate URL - multiple InfoSources at the same URL are valid.
- `PATCH /info-sources/{id}/source-specs`: new endpoint to update the spec list without URL succession.
- `GET /info-sources`: `?parent_info_source_id=` filter replaced with `?url=` exact-match filter.
- `POST /info-items/{id}/info-sources`: `role` field removed. Every binding is a primary binding; always emits `info_item_primary_changed` on the bus.
- `POST /info-items`: `initial_source_spec` replaced by `initial_url` + `initial_source_specs`.
- `POST /api/v1/tools/preview-extraction`: `url` is now an explicit required body field; `source_spec` contains only `extraction` + `fingerprint` (no `target`).

**Bus event.** `source_revision_captured` payload: `bindings[*].role` field removed; `schema_version` bumped from 1 to 2. Consumers must branch on `schema_version` before destructuring.

**SDK.** Breaking - bumped to v4.0.0.
- `create_info_source(url, source_specs)` replaces `(source_spec, parent_info_source_id=None)`
- `add_info_source(item_id, source_id)` - `role` parameter removed
- `list_info_sources(url=)` replaces `(parent_info_source_id=)`
- `create_info_item`: `initial_url` + `initial_source_specs` replace `initial_source_spec`
- `preview_extraction(url, source_spec)` - `url` now explicit
- New: `update_info_source_specs(info_source_id, source_specs)`
- `InfoSourceOut`: `url: str`, `source_specs: list` - no `parent_info_source_id`
- `InfoItemSourceOut`: no `role` field

**Deploy coordination required.** Watcher reads `source_spec` (singular) and `source_spec["target"]["url"]`; it must be updated to read `source_specs` (array) and top-level `url` in the same deploy window. Bus consumers that branch on `bindings[*].role` must be updated to handle `schema_version: 2` before this ships.

## v3.6.0 (2026-05-29)

[both] **Primary InfoSource succession - vocabulary, API exposure, and change-bus event** (archiver#44).

Closes the three gaps that made URL succession unworkable in practice:

**Vocabulary.** "Current primary" (`role IS NULL AND deactivated_at IS NULL`) and "previous primary" (`role IS NULL AND deactivated_at IS NOT NULL`) are now standard terms in the project's guidelines. Fragment bindings do not auto-transfer when a primary is replaced.

**API / SDK.** `InfoItemSourceOut` gains `is_active: bool` and `deactivated_at: datetime | null` (always present, backward-compatible additive fields). `GET /api/v1/info-items/{id}` accepts a new `include_deactivated: bool = false` query param; when `true`, previous primaries and other deactivated source bindings are included in `info_item_sources`. New `DELETE /api/v1/info-items/{id}/info-sources/{source_id}` deactivates an active binding and returns the updated row - use to retire the current primary before binding a new one. SDK: `get_info_item` accepts `include_deactivated`; new `deactivate_info_source_binding` wrapper; `InfoItemSourceOut` model updated (v3.2.1 → v3.3.0).

**Succession guard.** `POST /info-items/{id}/info-sources` with `role=null` now returns **409 Conflict** (with `data.existing_info_source_id`) when an active primary already exists, rather than letting the DB partial-unique index raise an opaque error. The error message guides callers to the explicit DELETE → POST succession workflow.

**Change-bus event.** New `info_item_primary_changed` event emitted to `info.changes` every time a NULL-role binding is successfully created. Fields: `schema_version=1`, `info_item_id`, `old_info_source_id` (null on first assignment, non-null on succession), `new_info_source_id`. Subscribers (Watcher, Replicator) use this to discover URL succession.

## v3.5.4 (2026-05-22)

[service] **OpenAPI field descriptions on entity Out schemas** (archiver#42). All fields in `InfoItemOut`, `InfoSourceOut`, `RepSpecOut`, and `SourceRevisionOut` now carry `Field(description=...)`, surfaced in `GET /openapi.json`. No response shape changes; no SDK changes.

## v3.5.3 (2026-05-21)

[both] **`dashboard_url` field on InfoItem responses** (archiver#41). All InfoItem GET/POST endpoints (`GET /api/v1/info-items`, `GET /api/v1/info-items/{id}`, `POST /api/v1/info-items`, `GET /api/v1/tools/find-info-items`) now include `dashboard_url: str | null` in the response body. When `ARCHIVER_PUBLIC_BASE_URL` is set in the environment, `dashboard_url` is `"{ARCHIVER_PUBLIC_BASE_URL}/info-items/{id}"`; otherwise it is `null`. Consumers (e.g. Watcher's dashboard) can use this to link users directly to the Archiver detail page without separately configuring the Archiver public URL. SDK: `InfoItemOut` gains a typed `dashboard_url: None | str | Unset` attribute (v3.2.0 → v3.2.1).

## v3.5.2 (2026-05-21)

[service] **SDK version decoupled from service version** (archiver#38). The SDK
(`archiver-client`) now versions independently - its version in
`clients/python/pyproject.toml` bumps only when the SDK surface changes (new
methods, changed types, removals). A service-only release does not imply an SDK
bump. No API or SDK surface changes in this release; `archiver-client` remains
at v3.2.0.

## v3.5.1 (2026-05-21)

[service] **API Keys settings page - data-persistence and UX fixes** (archiver#37). Three mutating routes (`POST`, `DELETE`, `PATCH /dashboard/settings/api-keys`) called `session.flush()` instead of `session.commit()`; mutations appeared to succeed but rolled back silently on request completion. Fixed. Also: Alpine component registration race on hard refresh resolved (script load order); `window.open` name collision in `x-init` resolved; toggle-to-create form, column reorder (Label before Prefix), and inline Edit/Save/Cancel row workflow added.

## v3.5.0 (2026-05-20)

[service] **Admin dashboard - Epics 3-7** - Five new dashboard route families (archiver#30-#34). All routes are HTML/HTMX; no API or SDK changes.

- **Info Items** (`/dashboard/info-items/`) - paginated list, three-step wizard create, detail with Sources / Rep Specs / Revision History tabs, bind-source, assign/deactivate rep-spec, PATCH public-url, bind-revision.
- **Info Sources** (`/dashboard/info-sources/`) - paginated list with shape and URL filters, create with SourceSpec JSON editor, detail with bound items and revision history.
- **Source Revisions** (`/dashboard/source-revisions/`) - paginated list with info-source filter, detail with cache status, danger-zone clear-cache action.
- **Replication Specifications** (`/dashboard/rep-specs/`) - paginated list with provider filter, create with document JSON editor, detail with active assignments.
- **Home** (`/dashboard/`) - summary count tiles, HTMX health badge (`/dashboard/health`), recent captures table.

## v3.4.0 (2026-05-19)

[service] **API key auth migrated from env-var to DB** - `require_api_key`
now validates `X-API-Key` against SHA-256 hashes stored in
`information.api_keys` instead of the `ARCHIVER_API_KEY` env var
(archiver#29). **Deployment note:** the env var is no longer read; operators
must seed at least one `api_keys` row before upgrading or all API calls will
return 401. `last_used_at` is updated on each successful auth. New
`GET/POST/DELETE/PATCH /dashboard/settings/api-keys` routes let dashboard
users manage their keys.

## v3.3.0 (2026-05-19)

[service] **Admin dashboard - Epic 1 foundation** - New `/dashboard/` route family
(archiver#28). Adds `information.app_users` and `information.api_keys` tables;
`AppUser` is upserted on every dashboard request from `X-ExeDev-UserID` /
`X-ExeDev-Email` proxy headers. Unauthenticated requests redirect 307 to
`/__exe.dev/login`. The dashboard shell (HTMX 2.0.8 + Alpine.js 3.x, CO purple
design-token CSS) is live at `/dashboard/`. No API contract changes; no SDK
changes.

## v3.2.0 (2026-05-16)

[service] **GET /info-items and GET /info-items/{id} now populate sub-resources** -
Both endpoints previously returned `info_item_sources: []` and
`info_item_rep_specs: []` regardless of bound state (archiver#26). Both fields
now reflect active (non-deactivated) rows. The list endpoint uses two batched
`IN` queries rather than per-item lookups. Callers that relied on the empty
arrays as a sentinel should switch to checking the returned values directly.

[service] **Bus event versioning** - `SourceRevisionCapturedEvent` now
carries `schema_version: int = 1` on the wire (archiver#24). The field
is producer-emitted and consumer-readable; future incompatible reshapes
bump this monotonically rather than requiring downstream consumers to
infer the shape from field presence. Additive fields do not require a
bump.

The convention applies to all current and future event types on
`info.changes`: every payload carries `schema_version`, and consumers
must parse with extra-field tolerance (`ConfigDict(extra="ignore")` for
Pydantic mirrors). See AGENTS.md "Bus event versioning convention".

No SDK change - the SDK does not consume `info.changes`. SDK version
is bumped 1:1 with the service per the pinning policy; no regen
required.

## v3.1.0 (2026-05-16)

[service] **Performance** - `find_info_item` (`GET /api/v1/tools/find-info-items`)
substring search is now backed by PostgreSQL `pg_trgm` GIN indexes on
`information.info_items(name)` and `(description)`, so case-insensitive
`ILIKE '%q%'` queries stay sub-linear as the catalog grows
(archiver#23). The migration enables the `pg_trgm` extension. Apply with
`uv run alembic upgrade head`; no SDK changes.

[both] **Behaviour change** - cross-family extraction algorithm bindings
are now rejected at bind time (archiver#22). The Archiver codifies the
"InfoItem = fetch group" invariant: every InfoSource bound to an InfoItem
(primary, cross_check, sub_aspect) has its `extraction.algorithm`
evaluated against the primary's fetched bytes - no chaining off primary's
extracted output. Mixed content-kind families silently misextract and are
now rejected.

**Content-kind families:**
- `html_text` - `css`, `xpath`, `regex`, `full_page`
- `json` - `jsonpath`

`regex` lives in `html_text` because the dominant production use is
regex-against-HTML; `full_page` lives in `html_text` because the natural
whole-document JSON extraction is `jsonpath: $`. Both are revisitable if
new use-cases emerge.

**Wire-format:** A cross-family bind attempt now returns `422 domain`
with `errors[0].code = "algorithm_family_mismatch"`,
`errors[0].path = "/extraction/algorithm"`, and structured
`data = {"expected_family": "...", "actual_algorithm": "..."}` so clients
can render a useful message without parsing the human-readable string.

**Docs (L1):**
- `src/core/source_spec_schema/v1.json` declares the cascade contract at
  the top level in its `description`.
- `AGENTS.md` (symlinked from `CLAUDE.md`) Vocabulary section anchors the
  fetch group invariant on `InfoItem` and points at the enforcement
  modules.

**SDK:** No code changes. OpenAPI response model is unchanged (errors
flow through the existing `ErrorEnvelope`). Version is bumped 1:1 with
the service per the pinning policy; no regen required.

See archiver#22 and watcher's InfoItem-first design
(`CannObserv/watcher/docs/plans/2026-05-15-watched-item-infoitem-first-design.md`)
for the downstream consumer (selector-rot detection).

## v3.0.0 (2026-05-16)

[both] **Breaking** - `info_item_sources.role` semantics are refactored
(archiver#21). The primary binding is now implicit: the unique active
root-shaped (URL-bearing) binding on an InfoItem is its primary by
construction, with `role IS NULL`. `role` is reserved for fragment-shaped
bindings and takes one of `'cross_check'` (same content, different
selector - used for selector-rot detection) or `'sub_aspect'` (different
content area on the same fetched page - operator-watchable).

The `'primary'` and `'secondary'` role strings are removed. Callers that
sent `role='primary'` get a 422 with `kind=body` (Pydantic Literal
rejection); callers that omitted `role` previously got a 422 (it was
required) and now succeed (defaults to `null`).

**Schema enforcement:**
- DB: `CHECK (role IS NULL OR role IN ('cross_check', 'sub_aspect'))`
  and unique active root binding per InfoItem
  (`uq_info_item_sources_active_root`).
- App: `bind_info_source` validates shape consistency (NULL ↔ root,
  fragment role ↔ fragment source) and that fragment bindings share
  the InfoItem's active root.

**Change-bus payload reshaped.** `SourceRevisionCapturedEvent.info_item_ids:
list[str]` is replaced by `bindings: list[InfoItemBinding]` where each
binding carries `{info_item_id, role}`. Consumers filter on `role` per
their semantics (Replicator typically wants `role IS NULL` only).

**SDK changes:**
- `add_info_source(info_item_id, info_source_id, role=None)` - `role` is
  now optional. Type is `Literal['cross_check', 'sub_aspect'] | None`.
- Regenerated models: `InfoItemSourceCreate.role` and
  `InfoItemSourceOut.role` are nullable; create-side enforces the enum.

**Migration:** Single Alembic revision normalizes existing
`role='primary'` rows to NULL, swaps the partial-unique index, and adds
the CHECK constraint. Pre-prod (no live data), so no compatibility shim.

See archiver#21 and CannObserv/watcher#157 (Watch reshape that this
unblocks).

## v2.2.0 (2026-05-13)

[both] Additive, non-breaking - `POST /source-revisions` now accepts an
optional `source_revision_id` in the request body. Watcher uses this to
pre-allocate the ULID so it can write the `content_cache_uri` scratch
file under its final `<source_revision_id>.bin` filename BEFORE the
POST round-trips (rather than holding bytes in memory or in a relational
column until the server returns an id).

Idempotency on `(info_source_id, content_fingerprint)` still wins on
re-POST - when an existing row matches, the server returns that row's id
and ignores the client-supplied value. A supplied ULID that's already
bound to a *different* `(info_source_id, content_fingerprint)` pair
returns **409 Conflict** with `data.existing_info_source_id` and
`data.existing_content_fingerprint` for triage.

**New SDK kwarg:**
- `post_source_revision(..., source_revision_id=None)` - pass-through to
  the body field. Default `None` preserves prior behavior (server
  allocates).

See CannObserv/watcher#156.

## v2.1.0 (2026-05-12)

[sdk] **Breaking (semi-private)** - the hand-written `ValidationIssue`
dataclass returned by `validate_source_spec`, `validate_rep_spec`, and
`validate_rep_fields` is replaced by the generated `FieldError` model
(`archiver_client.FieldError`). The two had the same shape on the wire,
but `ValidationIssue` silently dropped the server's optional `code`
field; the generated `FieldError` surfaces it. `ValidationIssue` was
never in `__all__`, so direct typed-import callers should be rare -
those that exist must rename to `FieldError`.

**New public exports:** `FieldError`, `ValidationResult`. Both now live
in `archiver_client.__all__` so consumers can type-annotate validate-tool
results directly. See archiver#19.

## v2.0.1 (2026-05-12)

[sdk] **Bug fix** - `ValidationIssue.path` returned by `validate_source_spec`,
`validate_rep_spec`, and `validate_rep_fields` is now a JSON-Pointer string
(e.g. `"/target"`), matching the server's `FieldError.path` contract.
Previously the parser ran `list(...)` over the server's string and emitted a
character-split list (`['/', 't', 'a', ...]`). The dataclass field type
changed from `list[str | int]` to `str`. `ValidationIssue` is not in
`__all__`, so impact on typed consumers is minimal. See archiver#17.

## v2.0.0 (2026-05-12)

[both] **Breaking** - all error response bodies now use a unified envelope
shape (`{detail: {kind, message, errors[], data}}`). `InformationError`
subclasses surface `.kind`, `.message`, `.errors`, `.data` parsed from the
envelope. New `Conflict` subclass of `InformationError` is raised for 409
responses; inspect `.data` (e.g. `existing_info_source_id`) for the bind
target. See archiver#15.

[sdk] **SDK surface fix** - `PageInfoItemOut` and `PageInfoSourceOut` are
now re-exported from `archiver_client` directly. Both were documented as
v1.2.0 exports but never landed in `__all__`. Callers no longer need to
reach into `archiver_client.generated.models.*` to type-annotate list
responses. See archiver#14.

## v1.3.0 (2026-05-11)

[both] Additive over v1.2.0 - backwards compatible. New `/rep-specs`
endpoints with matching SDK methods.

**New SDK methods:**
- `create_rep_spec(provider, name, document) -> RepSpecOut`
- `get_rep_spec(rep_spec_id) -> RepSpecOut`
- `list_rep_specs(*, provider=None, limit=None, offset=None) -> PageRepSpecOut`

**New typed exports:** `RepSpecOut`, `PageRepSpecOut`.

## v1.2.0 (2026-05-11)

[both] **Breaking** - list endpoints now return a `Page` envelope instead of a bare list.

**Changed SDK signatures:**
- `list_info_items(*, limit=None, offset=None) -> PageInfoItemOut`
- `list_info_sources(*, parent_info_source_id=None, limit=None, offset=None) -> PageInfoSourceOut`

Both envelopes carry `items`, `has_more`, `limit`, `offset`. `limit` defaults to
100 server-side (max 500); `offset` defaults to 0. Pass `None` from the SDK to
accept server defaults. `has_more` is derived via a `limit+1` probe - no total
count is computed. Ordering is stable across pages via a unique tiebreaker on
the row id, so offset-paged iteration is safe.

**New typed exports:** `PageInfoItemOut`, `PageInfoSourceOut`.

**Migration for callers:**
```python
# Before (v1.1.0)
items = await client.list_info_items()
for it in items:
    ...

# After (v1.2.0)
page = await client.list_info_items()
for it in page.items:
    ...
while page.has_more:
    page = await client.list_info_items(offset=page.offset + page.limit)
    for it in page.items:
        ...
```

## v1.1.0 (2026-05-10)

[both] Additive over v1.0.0 - every v1.0.0 method retains its signature and return type.

**New SDK methods:**
- `create_info_source(source_spec, *, parent_info_source_id=None) -> InfoSourceOut`
- `get_info_source(info_source_id) -> InfoSourceOut`
- `list_info_sources(*, parent_info_source_id=None) -> list[InfoSourceOut]` *(return shape updated to `PageInfoSourceOut` in v1.2.0)*

**New typed export:** `InfoSourceOut`.

[service] **Implicit server behaviour change:** `POST /info-items` with an
`initial_source_spec.target.url` that already has an InfoSource row now
returns **409 Conflict** (with `existing_info_source_id` and `url` in
`detail`). Previously the duplicate would surface as a 500
`IntegrityError`. SDK callers that pattern-match on status codes (Watcher
retry logic in particular) should treat 409 as "InfoSource already
exists; bind via `add_info_source` instead of recreating."

## v1.0.0 (2026-05-09)

[both] Phase 4 cutover. Replaces the retired v0.x `InfoSpec` model with the
`InfoItem`/`InfoSource`/`SourceRevision`/`RepSpec` v2 model. Not
compatible with v0.x clients.
