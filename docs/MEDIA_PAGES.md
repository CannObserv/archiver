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
  replicated", else `revision`).
  - Active Assignments reads `media` from `_assignments_context`, part of the partial's contract
    (#219).
  - A media spec's rows read "Media preservation, never replicated", with no badge and no
    **Replicate now**.

Both Replicate now routes still refuse a media assignment if it is posted directly, for example
from a stale tab. The answer is the same error toast.
