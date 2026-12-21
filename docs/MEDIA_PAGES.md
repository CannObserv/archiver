# Archiver Dashboard - Media on the dashboard

**How the dashboard shows media assignments (archiver#687).** This is its own doc because
[INFO_ITEM_DETAIL.md](INFO_ITEM_DETAIL.md) is over its context budget. The same living-doc rule
applies: a change to a media row, mark or block updates this file in the same commit
([CONVENTIONS.md](CONVENTIONS.md)). The contracts behind it are [MEDIA.md](MEDIA.md) and
[PROCESSING.md](PROCESSING.md).

## A media assignment

A RepSpec whose document carries `"purpose": "media"` files preserved media and is **never a
replication target**: issuance refuses it with `MediaAssignmentError` ([MEDIA.md](MEDIA.md)). Every
screen branches on `document_purpose`, the one predicate, through `is_media`
(`src/dashboard/destinations.py`). It never reads `"purpose"` again. Before #687 each screen showed a
media assignment as a revision destination. It offered **Replicate now**, which could only end in
the refusal toast.

- **InfoItem → Destinations** (`_rep_spec_row.html`):
  - `Destination.output` is `media` (`data-output="media"`). The cell reads "preserved media →"
    with the provider badge, the alias and the **template**, never a path. A render would fill
    `media.*` with the example video (`EXAMPLE_MEDIA`), passing one output's stem off as the
    revision's.
  - A note says one file is written per kept output, with Replicator appending
    `-<sha256>.<ext>`.
  - Last run reads "Media preservation, never replicated", with no badge and no history.
  - Actions offer only **Deactivate**. The row warning (`data-replicate-warning`) is left out: it
    is about the revision Replicate now reads.
- **The lead sentence** counts only the revision rows. A media row beside them adds "A media
  destination files preserved media and is never replicated." With media rows only, it reads
  "Not replicated: a media destination files preserved media and is never replicated. Add a
  destination to publish this item's revisions."
- **Path fields** (`_rep_fields_path.html`, `FieldGroup.media`): the path line reads "Stem, for a
  video's `full` output: …", never "for an example revision".
- **Add a destination** (`PickerEntry.media`):
  - The option ends "- media: never replicated".
  - The picked spec's path is the same stem, with the appended suffix named.
  - The **Replicate the latest revision now** box is replaced by "A media destination files
    preserved media and is never replicated." Ticked by default, the box would assign the spec and
    then report the refusal.
  - Readiness is the gate's as before: `media.*` is reserved, so only the bag's keys are asked.
- **RepSpec list**: a `media` badge (`data-purpose="media"`) beside the provider, from the route's
  `media_ids`.
- **RepSpec detail**: a **Purpose** row in the header (`media` with "files preserved media; never
  replicated", else `revision`), from the route's own `spec_is_media`, never the assignments
  builder's key.
  - Active Assignments reads `media` from `_assignments_context`, part of the partial's contract
    (#219).
  - A media spec's rows read "Media preservation, never replicated", with no badge and no
    **Replicate now**.

Both Replicate now routes still refuse a media assignment if it is posted directly, for example
from a stale tab. The answer is the same error toast.

## InfoItem detail → Media

The hub's sixth section, `<section id="media">`, after Replication: `info_items/_media_section.html`
from `_item_media_context`, its one builder. Read-only: preservations and processing are
requested through the API, and #687 deferred the optional media request action because issuance
is off.

- **Preservations**: the item's own, newest first, through `media_preservation.item_views`.
  - Three queries for the page; a row's latest command follows `_latest_query`'s order.
  - Each row: the id, the source, `kind`, `refresh`, and each requested output with the status a
    fact reported (or "not reported"), plus its reason and detail.
  - Under an output with a `kept_uri` (#700): "permanent copy" and the URI as reported
    (`data-kept-uri`), whatever its status. The publication copy is the destination; neither is
    read.
  - The reading, `requested`/`issued`/`closed`, the latest command and attempt, and the
    preservation's reason and detail once failed or abandoned.
  - **Kind mismatch** (#699): under the reading, in any state, a `kind mismatch` warning badge and
    `PreservationView.kind_mismatch`'s text (`data-kind-mismatch`), plus "`full` is filed under the
    <kind> stem" when `full` was asked. A flag only: nothing is refused or moved
    ([MEDIA.md](MEDIA.md)).
- **Processing**: requests whose `info_source_id` is any source the item has ever bound,
  including previous primaries, through `processing_requests.source_views`.
  - `info_source_id` is reporting only, the request's one link to an item.
  - An `align` request carries its target's source, so it shows on the target's item only, never
    on the reference's.
  - Each row: the processor, the input digests (12 hex, full in `title`), the source, the reading
    and times.
  - Once `stored`: the output digest, media type, size, `processor_version`, or "Empty: no output".
  - **The output is never read**: `output_inline` is a GCS read and a hash check per render. A
    cache answer writes nothing, so a repeat is never a second row.
- **The cap**: 20 rows per block (`MEDIA_CAP`). Past it: "Showing the newest 20 of N".

**Readings** (`src/dashboard/media_view.py`, pure, modeled on `persist_view.py`). Each family's
`Throttle` holds its service's own numbers. Nothing is restated:

| Reading | When | Says |
|---|---|---|
| `issuance_off` | `queued`, `issuance_enabled()` false | nothing is sent until it is on (production today) |
| `held` | `queued`, issuance on, the source's host suspended (#697) | "<host> is paused or archived: nothing is sent until the domain resumes", the host linking to its Domain page (`PreservationView.held_by`, one query for the page) |
| `waiting` | `queued`, issuance on | "Waiting for a free slot: n of N commands open" (`open_command_count`, `max_in_flight`) |
| `requested` | the latest command open | in flight |
| `retrying` | open, carrying a non-terminal failure's `reason` | the reason and detail |
| `stalled` | open with `issued_at <= now - horizon`, the reaper's own comparison | "No answer for over <horizon>" |
| `stored` / `failed` / `abandoned` | as recorded | |

**The horizons:**
- **Media**: `resolve_media_horizon(ARCHIVER_MEDIA_REAP_HORIZON)`, the startup's resolver. Default
  24 h, floor 16 h 10 min. Cached per distinct value, so a bad value warns once, not per render.
- **Processing**: `processing_requests.DEFAULT_REAP_HORIZON` (24 h), since its sweep passes no
  horizon.
- Media re-issues a first command once while issuance is on, so `stalled` means "the reaper takes
  it", not "it will be abandoned".
- Processing's earlier re-issue (`REISSUE_GRACE` after a later answer) isn't shown.

**Static by design.** There is no poll, as with `_capture_summary.html`. These states move over
hours, and a read on each render stays out of the poll-sync rules (#212, #220).
