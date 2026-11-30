---
title: Durable marker for a fingerprint discontinuity (render flip, UA change)
date: 2026-11-30
status: built (approved 2026-11-30; PR #577, live dc3b56b94993 on 2026-11-30)
issue: archiver#567 (closed)
---

# Fetch discontinuity marker (#567) - design

**Issue:** archiver#567 · **Epic:** #503, Tier 3 · **Producers:** #379 (`set_render`, live),
#376 D3 (the resolved `user-agent`, not built) · **Readers:** the source page, revision
detail, notifications (#369), #501

This design was checked against `main` at `2f623e86`, co-core `0.53.4` and production's read
role, all on 2026-11-30. The brief's review is posted on #567 (corrections 1-9). The design
rests on four of them:
- `change_detected` carries no `command_id` (1);
- the discontinuity is only possible, and it's in the *extracted* fingerprint (2);
- the first revision after a change may never be written (3);
- a fetch `command_id` is a ULID minted at issue (5).

## Problem

Some changes Archiver makes move the bytes Replicator stores for the same URL. A render-mode
flip (#379) does this, and so will a change to the resolved `user-agent` (#376 D3). When the
extracted text moves too, Watcher reports a change, Archiver writes a new revision, and both
look like the source changed. Today there are only two traces: the save's acknowledgement,
and a structured WARNING in a journal that rotates. A reader of the source's history, a
notification subscriber, or anything that diffs two revisions can't tell "we changed how we
fetch" from "the page changed".

**What success looks like:**
- Every acknowledged change is recorded durably, in the save's own transaction: when, what
  moved, from what to what, and by whom.
- Each reader that compares two observations across such a change says so.
- Both producers write the same record.
- Nothing about fetching, fingerprinting or replication changes.

**Measured today:**
- 22 sources, all `http`;
- 0 `fetch render mode changed` lines since #379 went live (2026-11-28);
- 123 revisions, 97 of them carrying a `command_id`;
- 46 notification rows.

The value is latent until the first flip, or until #376 is built.

## Decisions

### D1. Record at save; derive the labels at read (Q1)

**Each producer writes one row per source it moves, into a new table
`information.fetch_discontinuities`, in the save's transaction.** No column is added to
`source_revisions`, and ingest doesn't change. Each reader works out from that record, at read
time, whether a comparison it shows spans a change (D2).

| Column | Type | Notes |
|---|---|---|
| `fetch_discontinuity_id` | ULID PK | |
| `info_source_id` | ULID, FK `info_sources` `ON DELETE CASCADE` | The record means nothing without its source (`capture_commands`' precedent). Nothing deletes a source today. |
| `field` | text, CHECK in (`render`, `user_agent`) | What moved. |
| `before_value`, `after_value` | text, nullable | For `render`: `http` or `browser`, and a CHECK holds both non-null. For `user_agent`: the resolved value, where `NULL` means Watcher's pin. |
| `domain_name` | text, nullable | Set when a Domain save moved this source (#376). `NULL` for a source-level save. |
| `changed_at` | timestamptz, NOT NULL, default `now()` | The transaction's start. That's before any fetch under the new settings could be issued, up to clock skew between the hosts (D2). |
| `surface` | text, CHECK in (`api`, `dashboard`, `backfill`) | D5. |
| `changed_by` | ULID, FK `app_users` `SET NULL`, nullable | D5. |
| `changed_by_key` | ULID, FK `api_keys` `SET NULL`, nullable | D5. API saves only. |

A CHECK holds `before_value IS DISTINCT FROM after_value`. Both producers already skip a
no-change save, and the CHECK makes that structural for #376's second writer.

Index `(info_source_id, changed_at)`. Rows are immutable and kept forever, so there's no
reaper. Unlike #380's ledger there's nothing in flight to close, and the volume is a handful of
rows a year.

**Why not a flag on the first revision after the change, written at ingest:**
- **It can't hold the notification case.** A post-change fetch whose text matches *any* earlier
  revision writes no row (`ON CONFLICT DO NOTHING` on `(info_source_id, content_fingerprint)`).
  Watcher still reports the change.
- **It decides once, at insert time,** with the same information a read has later. A stored
  flag adds a migration to the busiest table and a lookup on every insert, and buys nothing.
- **Readers already have to join the record** to say *what* moved and *who* moved it.

What each reader uses:

| Reader | Reads | D |
|---|---|---|
| Source page | The rows themselves, interleaved with Revision History | D7 |
| Revision detail | Whether the revision is the first after a change (D2's rule) | D2, D7 |
| Notifications | Whether the change fact spans a change (D3's rule) | D3 |
| #501's visual diff | Nothing (captures carry neither `render` nor headers) | For #501 |
| API callers | The rows, through a list route | D7 |

### D2. Attributing a revision: by issue time, with "may" wording (Q2)

**A revision's position is the time its fetch was issued.** That time comes from the ULID
timestamp of `command_id` when `command_id` parses as a ULID. Otherwise it falls back to
`captured_at`, which covers the HTTP authoring path and any non-ULID id.

**A revision R is "first after" change M** when M sits between R and R's predecessor P, in
position order:

> position(P) < M.changed_at ≤ position(R)

If several changes fall in that gap, R names all of them. A source's first revision is never
labelled, because there's nothing it's compared with.

Why this works:
- **`changed_at` is the save transaction's start.** Watcher sees the new settings only after
  the commit and the outbox publish. So a fetch *issued* before `changed_at` used the old
  settings, up to clock skew between the two hosts. The case the brief raises, a fetch issued before
  the flip that lands after it, is placed correctly, which ordering by `captured_at` alone would
  get wrong.
- **The label always says "may".** A change moves the raw bytes but moves the extracted text
  only sometimes. So the first revision after it may be a real change, an artefact of the
  change, or both (correction 2).

Its limits are written down, not engineered around:
- **Watcher's lag.** A fetch issued after `changed_at` but before Watcher applied the new
  generation still used the old settings, and it takes the label instead of the revision after
  it. The gap is the outbox publish plus Watcher's `info.registry` consume, seconds [not
  measured] against a check interval of 1 h to 1 d (`watch_status.applied_interval`: 20 items
  at `1d`, 1 at `6h`, 1 at `1h` [measured 2026-11-30]). `watch_status.applied_generation` holds only the
  latest value per item, so it can't date the apply after the fact. Stamping the apply time
  onto the record from the watch-status consumer would close this gap. It's left out (YAGNI)
  until a flip shows it matters.
- **The ULID reading is a sibling's habit, not a contract.** co-core says only
  "issuer-assigned". If Watcher ever mints non-ULID ids, the rule falls back to `captured_at`,
  which is wrong only for a fetch in flight across the change. Making it normative in co-core
  would be a cross-repo ask, which the coordinator relays only with the operator's consent.
  This design doesn't ask.
- **Two clocks.** `command_id`'s time is Watcher's host clock, and `changed_at` is Archiver's
  database clock. The rule is exact only up to the skew between them. That's milliseconds under
  NTP, inside the seconds-long propagation gap above [not measured], so it can misplace only a
  fetch issued within that skew of the save. D3's `occurred_at` is Watcher's clock too.
- **No sibling field is requested.** Echoing the mode on outcome facts is closed by co-core's
  own rule ("the outcome facts do not echo the mode, by #272's rule"), and changing what
  Watcher or Replicator sends is out of this issue's scope.

### D3. Notifications: label, never hold (Q3)

**A `change_detected` fact that spans a change gets a NOTE line in its composed body.** It
works the way `extraction_changed == "spec"` already adds `SPEC_CHANGED_NOTE`: always, not a
toggle, because it qualifies the change itself. Nothing is held, and every subscriber gets the
notice they'd get today, plus the line.

The rule is computed in `record_fact` before composing, with one indexed query per fact, or
two when `previous_changed_at` is null. The fact carries no `command_id` (correction 1), and
the revision it describes may not be ingested yet, because `content.revisions` and `info.watch-events` are separate, unordered streams. So it
uses the fact's own times:

> lower < M.changed_at ≤ fact.occurred_at, for M on `fact.info_source_id`

Here `lower` is the first available of:
1. `previous_changed_at`;
2. the `captured_at` of the revision `(info_source_id, previous_fingerprint)`;
3. nothing. With no lower bound there's no label, because the comparison's start is unknown.

The line reads:

> NOTE: the first change since this source's fetch settings changed (render http → browser,
> 2026-12-08T10:00:00Z) — the difference may come from that change, not the page

(As built: `SPEC_CHANGED_NOTE`'s em-dash form, `build_fetch_change_note`.)

It names each change in the span. Custom templates get a `fetch_change_note` variable
(`TEMPLATE_VARIABLES` and its equality test grow by one). The default body appends the line.

**Why not hold:**
- **Archiver can't tell an artefact from a real change.** A held notice has no rule that
  releases it, only a person, and a held real change is a missed one.
- **The operator who made the change** acknowledged it at save. The subscriber is the one who
  needs the context, and the line gives it to them.

**Known limits:**
- **A fact Watcher computed from a fetch issued before the change** (in flight across it)
  takes the label, and the item's next change, the real discontinuity, doesn't.
- **If the change moved no extracted text,** the item's next real change is labelled, however
  much later it comes. The line's date lets the reader judge.

At most one fact per item per change is labelled.

### D4. Replication: unchanged, no label (Q4)

**The first revision after a change persists and replicates like any other.**
- Its bytes are real: they're what the source served to the new fetch, and the archive is a
  record of fetches.
- A label in the path would need a new key in co-core's pinned `RENDER_KEYS` vocabulary ("a
  key written into an assigned RepSpec can never be withdrawn").
- A replicated object joins back through its command: `replication_commands.source_revision_id`
  (FK, indexed `ix_replication_commands_revision`) names the revision, and so its source and the
  record. The rendered path can't be relied on for that, because a template may leave out `{id}`.
  Production's one RepSpec does [measured 2026-11-30].

`info.changes`' `source_revision_captured` is unchanged too. An additive field there would be a
co-core change with no consumer asking for it.

### D5. By whom: `set_render` takes an actor (Q5)

**`set_render(..., *, acknowledge_discontinuity, actor: Actor)`** takes a required keyword,
so every caller has to say who it is.

`Actor` is a frozen dataclass in the new service module with three fields: `surface`,
`user_id` and `key_id`.
- **The dashboard** passes `surface="dashboard"` and the signed-in `AppUser.id`
  (`get_dashboard_user`). `key_id` is `None`.
- **The API** passes `surface="api"` and `ApiPrincipal.user_id` and `.key_id`
  (`get_api_principal`, #381). The route gains that dependency, and becomes its first caller.

**Only ids are stored.** The read role reads `app_users` and `api_keys` by an allowlist that
withholds `email`, `external_id` and `key_hash` (`reader_grants.RESTRICTED`). Ids are on the
allowlist, so the new table needs no restriction, and the default privileges make it readable.
- **The dashboard** may show the user's email to signed-in operators, as the topbar and
  Register already do.
- **The API** returns ids only.

The WARNING keeps its message (`fetch render mode changed`) and its fields. It gains three:
`fetch_discontinuity_id`, `surface`, and `changed_by`. All are additive, so a grep still
matches.

### D6. Two producers, one record (Q6)

One service, `src/core/services/fetch_discontinuity.py`:

```python
@dataclass(frozen=True)
class FetchDiscontinuity:
    info_source_id: ULID
    field: Literal["render", "user_agent"]
    before: str | None
    after: str | None
    domain_name: str | None = None

async def record_fetch_discontinuities(
    session: AsyncSession, changes: Sequence[FetchDiscontinuity], actor: Actor
) -> list[ULID]: ...
```

**One row per source.** A Domain save that moves 14 sources writes 14 rows that share
`domain_name` and `changed_at` (one transaction, one `now()`), so "one save, 14 sources" can be
recovered without a grouping key.

**In `set_render`,** the call goes after the acknowledgement check and the announcement, and
before the WARNING, so the WARNING can name the new row. This keeps the brief's two hazards:
- **"Nothing stored without acknowledgement" holds,** because the unacknowledged path raises
  before the insert.
- **The insert doesn't reorder locks.** Its foreign keys take `FOR KEY SHARE` on:
  - the source row, which the transaction already holds `FOR NO KEY UPDATE`;
  - the `app_users` and `api_keys` rows. `KEY SHARE` conflicts only with deleting those rows
    or changing their keys. It doesn't conflict with the `last_used_at` stamp, which is a
    no-key `UPDATE` and is committed before the route runs anyway.

  `test_render_mode_locking.py` stays green unchanged.
- **The no-change early return** writes nothing.

### D7. The surfaces (Q7)

- **Source page:**
  - A *Changes* list in the Fetch Mode card shows the source's records, newest first: when,
    field, before → after, how it was made (dashboard or API, the user's email, the key's
    label), and the Domain when one moved it. Its empty state says the source's fetch settings
    have never been changed. (Built inside the Fetch Mode card rather than as its own card, so a
    confirmed save's swap lists itself.)
  - Revision History interleaves a divider row for each change. The list is newest first, so the
    divider sits directly *below* the change's next revision by position (the revision D2's
    rule names as first after it), wherever that revision lands in the list's `captured_at`
    order. A revision whose fetch was in flight across the change then stays below the
    divider, on the old side, agreeing with its own detail page. If no revision follows yet,
    the divider sits at the top of the list. (Corrected in the build: CR 4's text said
    "above" and "at `changed_at`", which would have put the first-after revision and an
    in-flight one on the wrong side.)
- **Revision detail:** when D2's rule names a change, a notice reads: "The first revision
  fetched after this source's fetch settings changed (render http → browser, at …). Its
  difference from the previous revision may come from that change." It links the source page's
  card.
- **API:**
  - `GET /api/v1/info-sources/{id}/fetch-discontinuities`, `read` scope, a standard `Page`,
    newest first.
  - The SDK gains `list_fetch_discontinuities(info_source_id, limit=None, offset=None)`.
  - That's a contract change: CHANGELOG, an SDK minor (5.21.0), and #409's tag after merge.
  - **No field on `SourceRevisionOut` or `InfoSourceOut`.** No API caller diffs revisions
    today. The list plus D2's rule is enough, and a derived field can be added later as an
    additive change.
- **The global revisions list** (`/dashboard/source-revisions/`) is unchanged.

### D8. Backfill: none needed (Q8)

No flip has been logged, and every source is still at its default. If one happens before the
build ships, the WARNING line has what a row needs: the time, `info_source_id`, before and
after. It doesn't have an actor. So the operator can add one row, by hand, with
`surface='backfill'` and null actors. The read role can't write it. A row from a later backfill
would carry `surface='backfill'` too.

**The operator's decision (2026-11-30): hold flips until the build is live.** No production
source changes render mode before then. So `backfill` stays in the vocabulary only as the
escape hatch, and no row is expected to use it.

## The build (after approval)

**One PR, migration first.** Split it A/B only if CR load calls for it:
- **A:** the table, the service, `set_render`'s actor and both callers, the list route and
  SDK, and the source page card and dividers.
- **B:** revision detail's notice and the notification NOTE.

**Tests (TDD), at least:**
- an acknowledged flip writes exactly one row, with the actor, on both surfaces;
- an unacknowledged flip and a no-op save write none;
- the WARNING is unchanged apart from its added fields;
- the locking tests pass as they are, plus one where an uncommitted `app_users` update doesn't
  block the save;
- D2's rule: in flight across the change, a non-ULID `command_id`, several changes in one gap,
  and a first revision;
- D3's rule: each of the three lower bounds, a fact with no lower bound, and the template
  variable census;
- the route's scope census, pagination, and a 404 for an unknown source;
- the partial contract for the new card.

**Docs:**
- `docs/SCHEMA_SOURCES.md` gets the table, not `SCHEMA.md`, which holds items and specs;
- `docs/API.md` gets one row (it's at 9,847 of 10,000 tokens, so re-measure);
- `docs/SOURCE_PAGES.md`;
- `docs/NOTIFICATION_COMPOSER.md` for the NOTE;
- `CHANGELOG.md`;
- `render_mode.py`'s module docstring, whose "durable marker … is a follow-up" becomes a pointer
  here.

None of these are over budget. BUS.md, BUS_CONSUMERS.md and ARCHITECTURE.md (#574) aren't
touched.

**Deploy:** one migration, additive and reversible. Avoid the patching window, Mon 2026-12-07
06:00-08:00Z.

## For #376

The UA resolver's build has to do three things:

1. **Record each move.** For each source whose *resolved* `user-agent` moves, call:
   ```python
   record_fetch_discontinuities(session, [FetchDiscontinuity(
       info_source_id=..., field="user_agent",
       before=<resolved UA or None>, after=<resolved UA or None>,
       domain_name=<host for a Domain save, else None>)], actor)
   ```
   That set of sources is the one its acknowledgement counts and its WARNING names. `None`
   means Watcher's pin. The values are plain, and public-equivalent (#376 D4).
2. **Call it in the save's own transaction, after its locks, and only once the save is
   acknowledged:**
   - `update_domain`: after the host's items and the Domain row;
   - the InfoSource save: after the source row.

   The insert's `FOR KEY SHARE` on N source rows conflicts with neither of those, nor with
   `set_render`'s `FOR NO KEY UPDATE`.
3. **Thread an `Actor` through both surfaces' saves,** as D5 does for `set_render`, and keep
   `fetch user-agent changed` as the WARNING message, adding the record's id to its fields.

A render flip writes only a `render` row, even though under `browser` the browser's own
user agent replaces Watcher's. The render row already marks that change.

## For #501

**No read needed.** `ContentCaptureCommand` carries `url`, `viewport`, `full_page` and `wait`.
A capture is always a browser render at Replicator's own user agent, so neither a render flip
nor a fetch UA change moves what two captures compare. If #376 ever puts headers on captures,
revisit this.

## Known limits

- **Attribution is by issue time.** Its residual errors are Watcher's apply lag, the ULID
  habit, and clock skew between the hosts (D2), all covered by the "may" wording rather than
  hidden. D3's notification rule carries the same skew.
- **A notification is labelled from its own times,** so a fact computed from a fetch that was
  in flight across the change takes the label from the real discontinuity (D3).
- **If a change moved no extracted text,** the item's next real change is labelled, however
  much later it comes (D3).
- **Actors are recorded from the build on.** Earlier changes, if any, are `backfill` rows with
  null actors (D8).

## Out of scope

- Changing how Watcher or Replicator fetch or fingerprint, or what they send.
- Holding or suppressing notifications.
- Labelling replication paths or `info.changes` payloads.
- Flipping a production source.
- #376's header build.

## Operator decisions (2026-11-30)

The design was approved, and the three questions were settled:

1. **Notifications:** the NOTE is always on, like the spec NOTE, with no per-subscription
   toggle (D3).
2. **API:** a list route only, with no derived field on `SourceRevisionOut` (D7).
3. **Flips before the build ships:** held. No production render flip until the build is live
   (D8).
