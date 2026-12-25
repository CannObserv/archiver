# archiver — Schema: the physical layer

Per-table contracts and invariants for the source side of the registry: the InfoSources an item
can be bound to, their content-addressed SourceRevisions, and the item↔source bindings. Split from
[SCHEMA.md](SCHEMA.md), which keeps the items, specs and assignments; identifiers are verbatim there
and here.

## Entities

- **`InfoSource`** (`info_sources`) — physical layer. `url TEXT NOT NULL` (non-unique — multiple
  InfoSources may share the same URL for different extraction strategies). `source_specs JSONB`
  (mutable array): first element is the primary extraction spec; subsequent elements are
  fallbacks, tried in order; the first spec whose extraction is non-empty wins. Each spec: `{schema_version, extraction,
  fingerprint}` — no `target` section; URL is on the InfoSource directly. `extraction.algorithm`
  is `css | xpath | jsonpath | full_page | raw_bytes`; one list keeps to one family, `full_page`
  pairing with any (#356; `families.py`, `v1.json`). Which media type honours which is co-core's
  extractor's call (#317).
  **`raw_bytes`** (#714, cannobserv#914) reads any file as one line, `sha256:<hex of the file>`.
  It stands alone or comes last after `full_page` only (`raw_bytes_order_errors`, 422
  `kind: schema`): after a selector it would hide one that stopped matching.
  **`[full_page, raw_bytes]` is the list for a document**: compared by its text when it has any,
  by its bytes when it has none (a scan, a Word file, a zip, an image). Limits:
  [RETRIEVAL.md](RETRIEVAL.md#known-limits). Optional
  `extraction.ignore_selectors` (#378, HTML only; contract in `v1.json`).
  **`[]` means not extracted** (#696): a URL-only item, such as a media recording that
  Replicator fetches and Watcher must never fetch as a page. Such a source is never
  announceable (`source_is_announceable`), so its items never go out live on `info.registry`;
  clearing a live source's specs to `[]` announces them revoked. Every write path accepts it
  (`create_info_source`, `update_info_source_specs`, the API, the dashboard), and
  `audit_stored_documents` reads it as valid. It is stated, never implied: an omitted list (API)
  or a blank textarea (dashboard) is refused. Adding a spec later announces through the normal
  path.
  `last_observed_at TIMESTAMPTZ NULL` (archiver#151) — when Watcher last **successfully
  extracted** this source, changed or unchanged: "verified current as of T". A provenance fact,
  materially stronger than "no record of a change", which conflates *verified same* with *never
  looked* — a change-only pipeline (`content.revisions`) structurally cannot assert it. Three
  properties every reader must hold:
  - **Reported, not locally verified.** Watcher's claim on `info.watch-status` is the only
    source; there is no cross-check. If Watcher stamps it wrongly, the registry records it wrongly.
  - **A lower bound, not exact freshness.** The producer coalesces publishes, so the column
    under-reports by up to the republish period. Safe direction — it never claims content is
    fresher than it is — but a downstream treating it as exact will be subtly wrong.
  - **Written only by the watch-status consumer**, monotonically (never backwards), onto the
    item's *active* binding, and only when the observation postdates that binding — an
    observation older than the binding was of some earlier source and says nothing about this one.
  - **Deliberately internal for now.** No HTTP route or SDK model exposes it — the dashboard is
    the only reader. That is a conscious hold, not an oversight: the column's two caveats above
    (reported, and a lower bound) are easy to state on a page an operator is already reading and
    easy to lose across a wire, and no consumer has asked for it yet. Surfacing it on
    `InfoSourceResponse` is a deliberate future call carrying an SDK regen and a `CHANGELOG`
    entry; until someone needs it, the narrower surface is the cheaper one to be right about.
  `capture_policy JSONB NULL` (archiver#380 slice C, D2) — what a viewport capture of this source
  sends and whether each new revision triggers one: `{viewport: {width, height}, full_page, wait,
  on_revision}`, a `src.core.capture_policy.CapturePolicy` stored with every default filled. Each
  viewport side `1..4096`; `wait` is `null` (after `load`), `networkidle`, `selector` (non-blank
  CSS) or `delay` (`0 < seconds <= 30`), Replicator's limits. Unknown keys refused; validated on
  write (`PATCH /info-sources/{id}/capture-policy`, replaced whole, `null` clears; the dashboard's
  Capture Policy card) and by the stored-document sweep. A save sends no capture. **`NULL` is "no policy"** - on-demand captures send the default
  (1280×800, full page, after `load`) and no revision triggers one - stored as SQL `NULL`, never
  JSON `null` (`none_as_null`). The issuance rules: [BUS.md](BUS.md), `content.capture`.
  `render varchar(16) NOT NULL DEFAULT 'http'` (archiver#379) — how Watcher's `content.fetch` for
  this source is carried out: `http`, a plain request, or `browser`, Replicator's confined renderer,
  which stores the DOM at the `load` event (replicator#63). `ck_info_sources_render` holds it to
  co-core's `RenderMode` exactly. Announced on `info.registry` beside `active`, **`http` as
  `null`**, so every `http` source's frame is the one Watcher saw before the column existed.
  Written only by `set_render` (`PATCH /info-sources/{id}/render`, the dashboard's Fetch Mode
  card): a change is a fingerprint discontinuity, refused without an explicit acknowledgement,
  and with one it re-announces every item the source backs and logs `fetch render mode changed`
  at WARNING. The API's refusal is a **409** `render_discontinuity` storing nothing; its `data`
  names `render_before`/`render_after`, the `info_item_ids` it would re-announce,
  `latest_source_media_type`, and `not_fetchable_media_type` when a change to `browser` meets a
  non-HTML one (a warning, not a refusal: resend with `acknowledge_discontinuity: true`). Saving
  the current mode is a 200 that announces nothing; a mode outside the two is a 422.
  **Throughput is documented, not limited:** Replicator renders one page at a time, a few seconds
  each, beside viewport capture, inside its 120 s per-command deadline, so flipping many sources
  drains slowly. **Previews fetch over HTTP only:** `preview-extraction` and `fetch-and-render`
  take a URL, not a source, and Archiver has no browser, so on a `browser` source they show the
  HTTP response, and a selector authored on it may not match the rendered DOM. An acknowledged change is recorded in `fetch_discontinuities` (below). `browser`
  is for HTML only: Replicator closes a download or a non-HTML document `not_fetchable`. Once
  #376 stores fetch headers, its D5 refusal (a change to `browser` while the source carries any
  header but `user-agent`, or a credential) belongs in `set_render`.
  `wait JSONB NULL` (archiver#615, cannobserv#820) — what a `browser` fetch waits for after
  `load` before Replicator stores the DOM: `{"kind": "networkidle"}`, `{"kind": "selector",
  "selector": "<non-blank CSS>"}` or `{"kind": "delay", "seconds": <0 < s <= 30>}`
  (`src.core.browser_wait`, capture's grammar). **`NULL` = no condition**, store at `load`, as SQL
  `NULL` (`none_as_null`). Stored **canonical** (only the kind's own fields), so it never equals
  an Emit's dump, which carries explicit nulls. **`ck_info_sources_wait_browser`** (`wait IS
  NULL OR render = 'browser'`): co-core's Emit refuses any other pairing, and the full-set
  snapshot builds every event before its per-entry `try`, so one such row would abort the whole
  republish. **Archiver holds the 30 s delay bound**: the registry Emit accepts a longer one and
  Replicator would refuse every fetch `invalid_request_options`. Announced beside `render`
  (`null` for none), on the delta and the snapshot alike; Watcher passes it onto `content.fetch`
  (watcher#486) and Replicator waits for it (replicator#285), failing the check `wait_timeout`
  and storing nothing when it isn't met within its bound. Written only by `set_render`, beside
  the mode: omitted keeps it, `null` clears it, a map sets it; **a flip to `http` clears it**
  (recorded), and a map beside `http` is a 422 `wait_needs_browser`. A change is a fingerprint
  discontinuity like a flip (same acknowledgement, one re-announcement, its own
  `fetch_discontinuities` row); the 409's `data` gains `wait_before` / `wait_after`. Swept by
  `audit_stored_documents` as kind `wait`. The motivating case: #621.
- **`FetchDiscontinuityRow`** (`fetch_discontinuities`, archiver#567) — one acknowledged change
  to how a source is fetched, written by `record_fetch_discontinuities` in the save's own
  transaction: `set_render` now, #376's resolved `user-agent` when built. One row per source a
  save moves (a Domain save sets `domain_name`); immutable, kept forever, cascades with its
  source. `field` is `render`, `wait` (#615) or `user_agent`; `before_value`/`after_value` (a `render` row holds
  both modes; a `wait` value is `browser_wait.wait_text`'s compact, key-sorted JSON, `NULL` for
  none; a `user_agent` `NULL` is Watcher's pin); `ck_fetch_discontinuities_moved` refuses
  a row whose before equals its after. `changed_at` defaults to `now()`, the transaction's
  start, before Watcher can issue a fetch under the new settings. `surface` is `api`,
  `dashboard` or `backfill` (by hand, from the WARNING); `changed_by` (`app_users`) and
  `changed_by_key` (`api_keys`) are ids, `SET NULL`, so the read role reads the table whole.
  **Readers label at read time; nothing is stored on a revision** (`src/core/services/
  fetch_discontinuity.py`): a revision's position is its fetch's issue time (`command_id`'s ULID
  time, else `captured_at`), and it is *first after* a change when its predecessor's position
  is before `changed_at` and its own at or after; a `change_detected` fact carries a NOTE when a
  change falls after its lower bound and at or before `occurred_at` (NOTIFICATION_COMPOSER.md).
  Every label says "may". Listed by `GET /info-sources/{id}/fetch-discontinuities` (`read`);
  shown on the source page and revision detail (SOURCE_PAGES.md). Design:
  `docs/plans/2026-11-30-567-discontinuity-marker-design.md`.
- **`SourceRevision`** (`source_revisions`) — content-addressed snapshot. Identity is
  `(info_source_id, content_fingerprint)`; fingerprint is always `sha256:<hex>`, enforced on both
  write paths (`src/core/fingerprints.py`) because a differently-spelled fingerprint for identical
  content is a silent duplicate row rather than a failed write.
  **Two writers** since archiver#139: `POST /source-revisions` (authoring/backfill) and the
  `content.revisions` bus consumer. Both go through `src/core/services/source_revision.py`, so both
  emit the identical `source_revision_captured` event.
  Three columns are **observation provenance** — populated only by the bus path, `NULL` on
  everything the API wrote:
  - `source_media_type` — what the *origin* served. Not a duplicate of `content_media_type`, which
    describes the text extracted under `source_specs`; an HTML page is served `text/html` and the
    text extracted from it is not. Inherits `BlobAvailableEvent.media_type`'s normalization, so it
    cannot express "the origin sent no `Content-Type` at all".
  - `spec_fingerprint` — which `source_specs` the producer extracted under, e.g.
    `spec1:sha256:<hex>`. **Recorded and compared, never enforced**: a value disagreeing with the
    InfoSource's current specs does *not* invalidate the revision and does not fail the write.
    archiver#140 makes spec delivery eventually consistent, so extraction under a superseded spec
    is an expected transient state. Without the column, *the origin changed*, *our spec changed*,
    and *the producer was behind on announcements* are one indistinguishable new fingerprint.
  - `spec_match` / `spec_position` — the comparison against the InfoSource's authoritative specs,
    using co-core's shared derivation (`co_core.pure.extract`, cannobserv#309
    — both sides run one function rather than two readings of an algorithm). `spec_match` is
    `current` (matched; `spec_position` says *which* spec), `superseded` (**the flag** — well
    formed, matches none we hold), or `incomparable`; `NULL` means no fingerprint was reported.
    **Every uncertain branch resolves to `incomparable`, never `superseded`** — an unrecognised
    derivation tag, a malformed value, or specs of our own that have no canonical form. A false
    mismatch is indistinguishable from the real condition the field exists to detect, so "cannot
    compare" and "compared, and it differs" must never collapse. `spec_position > 0` is its own
    signal: a fallback was used, so the primary spec stopped matching — selector rot in
    progress. Both are logged at WARNING as well as stored. A `raw_bytes` fallback is neither
    rot nor logged: the file has no readable text (#714).
    **All three `spec_*` columns describe the most recent observation of the pair, not the one
    that created the row.** A re-observation is an idempotent no-op for the revision itself, but
    it refreshes these three together (and emits no event — the identity is unchanged). Without
    that, a registry that moved to a new spec would leave already-recorded content asserting
    `current` for a spec it no longer holds, and the producer stuck on the old spec — the case
    the flag exists for — would never raise one. The WARNING fires on a change of verdict, not on
    every at-least-once redelivery.
  - `command_id` — correlation back to the `content.fetch` command behind the bytes.
  - `blob_fingerprint` / `persisted_at` (archiver#276) — the **raw-bytes** digest (bare hex; never
    `content_fingerprint`), the permanent store's address, and the *minimum* `blob_persisted`
    `occurred_at` for it. NULL until watcher#329. See `PersistCommand`. **The digest moves with
    `content_cache_uri`** under the refresh rule below while `persisted_at` is NULL - a persist
    sends the two together, and Replicator refuses a digest that does not name the URI's bytes; a
    changed URI without a digest clears it, the same URI keeps it - and is **frozen** once
    persisted: the persisted bytes stand for the revision.
    **`file`** on every `/source-revisions` response (archiver#714, SDK 5.30.0) is the raw file:
    null until `persisted_at`, then `content_fingerprint` (this raw digest, not the revision's
    own), `uri`, `size_bytes`, `media_type`, `media_type_mismatch`. Derived on read, never stored
    (`src/core/services/revision_file.py`). `size_bytes` comes from `persist_commands` by digest,
    since `content_size_bytes` is the extracted text's and a revision of bytes already kept has no
    command of its own. `media_type_mismatch` names both types when `source_media_type` contradicts
    the source URL's extension. Two types one co-core extractor reads are one kind, and so are two
    names of one type (`image/jpg`), an Office file served as a zip, and a `.csv` or `.xlsx` served
    as `application/vnd.ms-excel`.
    `application/octet-stream`, `text/plain` or no type contradict nothing.
  `content_cache_uri` / `content_cache_expires_at` are a **cache, not durable storage** — on the bus
  path Replicator's temp-store blob (`gs://co-gcs-blobs` since 2026-08-20; rows from before the
  flip carry the VM-local `file://` form), on a TTL clock the registry does not own. A `NULL`
  expiry records that the horizon is unknown; it is never a guessed TTL. Durable bytes are what
  RepSpec replication is for.
  **Both describe the most recent observation of the pair, like the `spec_*` columns**
  (archiver#201). Replicator's TTL runs from the blob's *last reference*, so a full re-fetch of
  unchanged bytes re-announces a later horizon; a row that kept the first one would refuse
  (`blob_expired_locally`) a replication the consumer would serve — for a stable item, forever,
  since no later revision arrives to correct it. So a re-observation refreshes the two together
  under a forward-only horizon: an older or equal `blob_expires_at` is ignored, an absent
  reference never erases a stored one, and an unknown horizon never replaces a known one. No
  event is emitted — the identity is unchanged. The producer half is Watcher's (re-announcing an
  unchanged fingerprint whose horizon moved; linked from #201); until it lands this branch only
  sees at-least-once redeliveries.
  **The current revision is the one fetched last, not captured last** (archiver#725).
  `captured_at` stays the first capture's, so a file that changed and changed back would lose to
  the version in between. The expiry above moves on every full fetch, so it decides
  (`src/core/services/revision_order.py`: Replicate now and its previews, retrievals, the fetch
  mode warning). With no expiry a revision sorts last, unless it is the source's last captured
  (one posted over HTTP with no blob). So the dashboard's Clear Cache drops the URI and keeps the
  expiry; a `PATCH` that nulls it loses the order. History lists stay on `captured_at`.
- **`InfoItemSource`** (`info_item_sources`) — operator-declared item↔source binding. No `role`
  column — every binding is a primary binding. Two distinct states:
  - **Current primary** — the one active row (`deactivated_at IS NULL`). Enforced one-per-InfoItem
    by partial unique index `uq_info_item_sources_active`. Its InfoSource URL is what Watcher
    fetches each tick.
  - **Previous primary** — a deactivated row (`deactivated_at IS NOT NULL`). Preserved indefinitely
    as succession history. Watcher may continue watching previous primaries for unanticipated
    changes.
  - **One row per tenure** (archiver#392). The primary key is a ULID `id`, minted from
    `created_at` for pre-existing rows, so a pair bound, retired and bound again has two rows, each
    bounding one stint. A swap back to a previous primary inserts; nothing reactivates a row.
    `id`'s server default `information.gen_ulid()` serves the previous release, whose inserts name
    no `id` (expand-only).
  - **One writer, and every insert emits** (archiver#390). `bind_info_source` is the only code in
    `src/` that inserts a row, and it stages `info_item_primary_changed` in the same transaction;
    `tests/core/test_binding_guard.py` refuses any other writer, and any other emitter.
  - **Binds of one source serialize** (archiver#51): the tool locks the source row (`FOR NO KEY
    UPDATE`); `require_unbound_source` refuses a source an item holds. Why not `FOR UPDATE`: its docstring.
  - **Both directions are indexed.** `ix_info_item_sources_item (info_item_id)` serves an item's
    bindings, history included, and the `ON DELETE CASCADE` from `info_items`. A lookup by
    `info_source_id` alone needs its own index — Postgres has no skip scan. Partial index
    `ix_info_item_sources_active_source` covers that direction (archiver#176), matching the same
    `deactivated_at IS NULL` predicate its consumers filter by: reaching *items* from a *source*
    is by definition a question about current bindings.
