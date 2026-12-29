# archiver — Replicate now, over the API (archiver#748)

Copy an item's **current version** to a RepSpec assignment's destination, and follow the copy.
Routes and SDK wrappers: [API.md](API.md). Table: [SCHEMA_BUS.md](SCHEMA_BUS.md),
`ReplicationCommand`. The dashboard's button: [INFO_ITEM_ACTIONS.md](INFO_ITEM_ACTIONS.md).

**Assigning a RepSpec doesn't copy the current version.** An assignment copies each *new* version
from then on. If the page never changes, nothing is ever saved. Ask for the current one with
`replicate_now` on the assign, or with `…/replicate` at any time after.

**A copy is a permanent public write.** No route takes one back.

**One function issues them.** The API and the dashboard both call
`replication_issuance.issue_for_assignment`, so their checks and refusals are the same. Only the API
passes `answered_by`, which lets an existing command answer; the dashboard's button issues on every
click. Don't add a second way to issue.

## Asking

`POST /info-items/{id}/rep-spec-assignments/{assignment_id}/replicate` (`create`). The body is
optional: `{"refresh": true}` sends the copy again even when this version is already stored.

| Answer | When |
|---|---|
| **202** | a new command, `requested`. Replicator makes the copy later, normally within seconds |
| **200** | nothing was issued: this version is already stored at this destination (`complete`), or its command is still open (`requested`) |
| **200** with `refresh` | only an open command, which is making the copy anyway |
| **404** | no such item, or the assignment isn't its own |
| **422** | refused, below |

- **Safe to repeat.** The assignment's row is locked for the call, so two retries at once issue one
  command.
- **The same version at the same path.** After a `rep_fields` edit the path moves, so the next call
  makes a copy at the new one. After `failed`, `abandoned` or `skipped`, a call issues again.
- **`refresh` puts back a missing file; it never replaces one.** Replicator doesn't overwrite.
  Matching bytes change nothing and answer `complete`. Different bytes end in `failed` with
  `destination_conflict`, and the stored copy is untouched: a re-fetch can change a version's raw
  bytes while its text stays the same.
- **The current version is the one fetched last**, not the one captured last (archiver#725).
  `captured_at` is when it was *first* captured, so it can be much older than the copy.
- **On a 200, read `public_url` on the command.** The assignment's own `public_url` belongs to its
  newest command, which can be another version's after content changes back.

Refusals are `kind: "domain"`, with the code in `errors[].code`. These mean there is nothing to
copy, and write nothing:

| Code | When |
|---|---|
| `not_active` | the assignment is deactivated |
| `media_assignment` | its RepSpec files preserved media, not versions ([MEDIA.md](MEDIA.md)) |
| `no_active_source` | the item has no active source |
| `no_revision` | the source has not been captured yet. The first version will be copied by itself |
| `assignment_unreachable` | a safeguard: no known request reaches it |

The rest are **recorded** as a `skipped` command, which the dashboard shows too. `data` holds its
`command_id`, `source_revision_id` and, if there is more to say, `detail`:

| Code | When |
|---|---|
| `blob_absent` | no stored file is recorded for the version: it never had one, or the dashboard's Clear Cache dropped the link |
| `blob_expired_locally` | its temporary copy expired before it was kept |
| `unrenderable` | `rep_fields` can't render the path for this version |
| `destination_collision` | another active assignment renders the same path |
| `unsupported_command` | the RepSpec doesn't make a command Replicator accepts |

- **A 200 comes before a recorded refusal**: a stored copy answers even after its temporary bytes
  expire.
- **There is no expiry warning.** Bytes that can't be read are a refusal; bytes that expire soon are
  copied at once.

## With the assign

`POST /info-items/{id}/rep-spec-assignments` takes `replicate_now: true`. **The assignment stands
whatever becomes of the copy**, so the answer is still a 201. Its `replicate_now` is null when it
wasn't asked for, else:

| `outcome` | `code`, `message` | `command` |
|---|---|---|
| `requested` | null | the command issued |
| `refused` | one of the codes above | the `skipped` command, or null when there was nothing to copy |

- **Retrying an assign that timed out** answers 409 with `data.existing_assignment_id`, and copies
  nothing. Call `…/replicate` on that id.
- **`POST /info-items` has no such option.** A new item has no version yet, and its first one is
  copied by itself.

## Following it

`GET /info-items/{id}/rep-spec-assignments/{assignment_id}` (`read`) returns the assignment, active
or not, with `command`: its latest, or null when it has never had one. **Pass `?command_id=` to
follow your own.** A new version issues its own command, which is then the latest. Poll until
`closed_at` is set.

| `state` | Meaning |
|---|---|
| `requested` | on its way. **With a `reason`, an attempt failed and Replicator is still retrying** |
| `complete` | stored at `public_url` |
| `failed` | Replicator gave up: `reason` and `detail` say why |
| `abandoned` | no answer within 6 h, the default (`ARCHIVER_REPLICATION_REAP_HORIZON`). A late success still turns it `complete` |
| `skipped` | refused before anything was sent: `reason` is the code above |

`reason` is an open vocabulary: Replicator adds to it without notice.

## Who asked

The row records `trigger='manual'`, the key's owner in `requested_by` and the key in
`requested_by_key`, which is null for a dashboard click. The API returns neither.

## Known limits

- **One command at a time.** `GET` reads the latest or a named one; there is no list. The
  dashboard's history shows them all.
- **A repeated refusal writes a `skipped` row each time.** Don't poll `POST …/replicate`.
- **A version that arrives during the assign isn't copied.** The two transactions can't see each
  other, so `replicate_now` copies the version before it. The window is milliseconds, and any assign
  has it. A later `…/replicate` copies the version that was missed.
- **An archived item's version can still be copied**, as from the dashboard. Archiving stops the
  fetching, not a copy of what is already stored.
- **A dashboard click doesn't wait for an API call** on the same assignment, so the two can issue one
  command each. For one version at one path, the second does what a `refresh` does.
