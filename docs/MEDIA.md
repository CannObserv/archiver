# archiver — Media preservation (archiver#662)

A client asks Archiver to preserve an Information Item's media (a hearing's video, its audio);
Archiver sends Replicator one `content.media` command and records what comes back on
`content.artifacts`. The spec is #410's Q7 decision (§4 stems, §6 closing); the wire models are
co-core's (`ContentMediaCommandEmit`, `MediaStoredEvent`, `MediaFailedEvent`, from 0.54.10;
`keep_originals` and `kept_uri` from 0.54.12).
Code: `src/core/services/media_preservation.py`. Routes and SDK wrappers: [API.md](API.md).

**On in production since the CannObserv/cli#1562 Gate C go** (it shipped dark): `deploy/archiver.service`
sets `ARCHIVER_MEDIA_ISSUANCE` ([ENVIRONMENT_BUS.md](ENVIRONMENT_BUS.md)). Off, a request is
recorded `queued` and nothing is sent; the queue drains when it is switched back on.

## The request

`POST /info-items/{id}/media-preservations` (`create`):

| Field | Meaning |
|---|---|
| `outputs` | Any of `full`, `audio_track`, `audio_rendition`, `analysis-audio/1`, each once. The first three are **kept**: filed at the item's media assignment. `analysis-audio/1` is a working copy for Processor in Replicator's blob store, never filed. |
| `kind` | `video` or `audio`; required with `full`, whose stem it names. |
| `info_source_id` | The source to fetch. Omitted: the active binding's. Named: any source the item has ever bound. |
| `refresh` | Fetch again even when a stored preservation already answers. |

**202** with a new preservation; **200** with an existing one that already answers: same item and
source, every requested output among its own, the same `kind` when `full` is asked, and either
still open (returned even on `refresh`: it is fetching anyway) or `stored` with each requested
output `stored` or `not_applicable` (never on `refresh`). Nothing is written on a 200. A paused
or archived item preserves like any other.

Refusals are a 422, `kind: "domain"`, with the code in `errors[].code`; nothing is written:

| Code | Path | When |
|---|---|---|
| `invalid_outputs` | `/outputs` | an output repeated (an unknown one is the body's 422) |
| `kind_required` | `/kind` | `full` without `kind` |
| `no_source` | `/info_source_id` | no source named and no active binding |
| `source_not_bound` | `/info_source_id` | the named source was never bound to the item |
| `domain_suspended` | `/info_source_id` | the source's host is a paused or archived Domain (#697); a covering preservation still answers 200 |
| `no_media_assignment` | `/outputs` | a kept output, and no active media assignment |
| `ambiguous_media_assignment` | `/outputs` | more than one active media assignment |
| `unrenderable` | `/outputs` | a kept output's stem does not render (a missing `rep_fields` value) |
| `invalid_destination` | (body) | co-core's Emit refuses the command |

`GET …/media-preservations/{preservation_id}` (`read`) reads it back: `state` (`queued`,
`requested`, `stored`, `failed`, `abandoned`), one `outputs` entry per requested output (`status`
null until a fact reports it), the `destination` as sent, the latest `command_id` and `attempt`,
and the stored fact's `tools` and `fetched`, and `kind_mismatch` (below). Each output carries
`kept_uri`, its permanent copy (below). 404 for another item's.

## The media assignment

A RepSpec whose document carries `"purpose": "media"` (absent means `revision`):
`provider` `gcs`, no `{source_revision.*}` (there is no revision), no discriminator rule. Its
`path_template` may use `{media.kind}` and `{media.label}`, both supplied per output and so
refused in `required_fields`; a revision document refuses `{media.*}`. One stem renders per kept
output (§4); Replicator appends `-<sha256>.<ext>`:

| Output | `media.kind` | `media.label` |
|---|---|---|
| `full` | the request's `kind` | the request's `kind` |
| `audio_track` | `video` | `audio` |
| `audio_rendition` | `audio` | `audio` |

A media assignment is **never a replication target**: revisions skip it, and
`issue_for_assignment` refuses it (`media_assignment`). The template contract: [SCHEMA.md](SCHEMA.md)
`RepSpec`.

## The command and its facts

- **The throttle.** At most `ARCHIVER_MEDIA_MAX_IN_FLIGHT` (default 2) commands open at once,
  oldest queued first. Dispatch runs on each request, each fact and each reaper sweep, serialized
  by an advisory lock. `content.media` is uncapped, like `content.replicate`. A queued row
  co-core's Emit refuses at send (a later tightening) closes `failed` (`invalid_destination`)
  alone, and the queue moves on.
- **`media_stored`** always closes its command (§6). The first success decides: the preservation
  takes that fact's outputs, `tools`, `fetched` and `stored_command_id`; a later success only
  closes its own command.
- **`media_failed`** closes its command only when `terminal`; a non-terminal one is recorded.
  The preservation fails only on its latest command's terminal failure, and never once stored.
  A fact older than one already applied is ignored; an unknown `command_id` is ack-and-drop.
- **The reaper** abandons a command open past `ARCHIVER_MEDIA_REAP_HORIZON` (default 24 h, floor
  16 h 10 m), on the replication reaper's timer. 24 h is past Replicator's restart (~8 h, after
  replicator#371) and transient (~12 h) cases and broker's 21 h 10 m pending-entry age, so
  broker's warning fires before Archiver abandons; the floor is Replicator's bound, three 4 h
  deadlines plus the 4 h 10 m reclaim. A preservation's first command is re-issued once (outputs are
  content-addressed, so a late duplicate is harmless); after that, or with issuance off, the
  preservation is `abandoned` (`no_fact_before_horizon`). No early re-issue when a later command
  answers first: Replicator's 4 h 10 m reclaim makes it unsafe.
- **A suspended host sends nothing** (#697). Replicator has no notion of suspension, and yt-dlp's
  requests are unpaced, so `content.fetch-policy` cannot stop them (#693 R2): Archiver decides
  when it issues. The host is the source's `domain_name`, judged by `domain_suspended`, the
  predicate `info.registry` uses ([DOMAINS.md](DOMAINS.md)).
  - A request on a suspended host is refused `domain_suspended`.
  - `dispatch` holds a queued row whose host was suspended after it queued. It is filtered out of
    the queue query, so it never takes a slot from the rows behind it. Once the host resumes it is
    sent on the next request, fact or reaper sweep (at most 15 min).
  - The reaper returns a preservation whose command it abandons on a suspended host to `queued`
    instead of re-issuing it; on resume it is sent again as a first command.
- **Kept outputs have two copies** (#700, option D, #693 decision 7). The cohort's is in
  Replicator's permanent store, content-addressed (`gs://co-gcs-replicator/blobs/<sha256>.bin`);
  the publication copy is at the destination. Replicator writes the permanent copy first, then
  files the destination by server-side copy (replicator#388).
  - **Always asked:** every command that names `full`, `audio_track` or `audio_rendition` sends
    `keep_originals: true`, with `kept_storage_class` null (the bucket's default, STANDARD).
    Retention is the issuer's policy (#693 R1), so there is no request field and no knob; a
    per-source choice waits for `media_policy`. `analysis-audio/1` alone keeps nothing more: it
    is in the permanent store already.
  - **Recorded as reported:** each output's `kept_uri`, on `media_outputs` and on the GET, from
    `media_stored` and from a terminal `media_failed` alike. It is independent of `status`: a
    destination copy that failed may still have kept the bytes. Never derived from the digest
    (#698's rule): a derived URI could name absent bytes.
  - **No flag day:** a Replicator without the field decodes it away, and its facts carry no
    `kept_uri`, so the column says plainly that nothing was kept.
  - **Coverage is unchanged:** a stored preservation with no kept copies still answers a
    `refresh=false` repeat. Its copies come from a server-side backfill, publication →
    permanent, never a re-download (operator, #700).
  - **The outputs from before option D have theirs** (#709): Replicator copied all six
    (replicator#406), and migration `709c4e8a1d36` recorded each `kept_uri` from its manifest,
    as text. They are the only values no fact reported.
- **A caller's `kind` is checked against the stored bytes** (#699). `kind` is the caller's
  assertion, and it names `full`'s stem before anything is fetched; Replicator never receives it
  and reads the bytes. `kind_contradiction` reads the stored outputs for evidence against it:
  - `full` stored with a `video/*` or `audio/*` `media_type` of the other kind;
  - `audio_track` closed `not_applicable`, `source_is_audio`, under `kind: video`.

  `fetched` is not evidence: a correct video preservation can fetch an mp3 beside its mp4. The
  file is already written under the asked kind's stem, so this **flags, never refuses**:
  `apply_media_stored` logs a WARNING ("Media kind contradicted by the stored bytes") and the
  GET's `kind_mismatch` names the evidence (null otherwise). It is derived on read
  (`PreservationView.kind_mismatch`), so no column, and a row stored before the check is judged
  too. Longer term `kind` belongs on the source, as the issuer's `media_policy` (#693 §1, R1).

Tables `media_preservations`, `media_commands`, `media_outputs` (migrations `a696349b2223`,
`e30ea13b876d`, `709c4e8a1d36`): [SCHEMA_BUS.md](SCHEMA_BUS.md).

## Not yet

Drive sources (`source_credentials_alias` is always null), and a dashboard request action. The
dashboard shows a media assignment and the item's preservations read-only
([MEDIA_PAGES.md](MEDIA_PAGES.md)).
