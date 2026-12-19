# #662 slice B: media preservation (plan)

Slice B of [#662](https://github.com/CannObserv/archiver/issues/662). It ships **dark**:
issuance sits behind `ARCHIVER_MEDIA_ISSUANCE`. The spec is
[#410's Q7 decision](https://github.com/CannObserv/archiver/issues/410#issuecomment-7818515121):
§2 the command, §3 the outputs, §4 the stems, §6 the facts. The wire models are co-core 0.54.10's
(cannobserv#861, `docs/change_bus/media.md`).

## Problem

A client (cli#1175) asks Archiver to preserve an Information Item's media. Archiver issues
`content.media`, Replicator fetches the media and stores the outputs, and the outcome comes back as
`media_stored` / `media_failed` on `content.artifacts`. The caller polls a preservation resource
for its outputs' digests and URIs. A paused or archived item still preserves.

## Contract decisions (posted on #662 for the coordinator)

1. **A RepSpec opts in with `"purpose": "media"`.** This is a new optional key on the v1 envelope;
   when it is absent the purpose is `"revision"`, today's meaning. The key is additive, so no
   stored document changes. A media document:
   - must use the `gcs` provider (Replicator refuses any other with `provider_disabled`, §4);
   - **refuses `source_revision.*` placeholders** when the RepSpec is created or updated (§4).
     Today a revision template *requires* `{source_revision.id}` or `{source_revision.fingerprint}`;
     a media template needs neither, because Replicator appends `-<sha256>.<ext>`;
   - may use `{media.kind}` and `{media.label}`, a reserved namespace like `source_revision.*`.
     Neither purpose may list it in `required_fields`, and a revision template may not use it.

   Replication never fans out to a media assignment. A manual *Replicate now* on one is refused
   (`media_assignment`).
2. **The request names the item's kind** (`kind`: `video` | `audio`). It is required when `full` is
   requested. §4 fills `full`'s `media.kind` / `media.label` from "the item's kind", which the
   design keeps in a `rep_fields` key the template author names, so Archiver can't find it on its
   own.
3. **`POST /api/v1/info-items/{id}/media-preservations`** (scope `create`) takes
   `{outputs, kind?, info_source_id?, refresh?}`:
   - `outputs`: a non-empty, unique list drawn from `full`, `audio_track`, `audio_rendition` and
     `analysis-audio/1`.
   - `info_source_id`: defaults to the item's active binding. Any source the item has ever bound
     is allowed (§ "a recorded copy … bound as a second Information Source").
   - **Kept outputs** (all but `analysis-audio/1`) render one stem each from the item's single
     active media assignment. A request is refused with 422 when there is no such assignment
     (`no_media_assignment`), when there is more than one (`ambiguous_media_assignment`), or when a
     stem won't render (`unrenderable`).
   - **The response:**
     - `202` with a new preservation;
     - `200` with an existing one when one covers the request. "Covers" means same item and
       source, every requested output among its outputs, the same `kind` when `full` is asked,
       and either still open or closed with each requested output `stored` or `not_applicable`.
     - `refresh: true` skips the closed half, so an open one is still returned: it is fetching
       anyway.
   - The request is never refused because the item is paused, archived or not watched.
4. **`GET …/media-preservations/{pid}`** (scope `read`) returns the state; the reason and detail;
   per output its status, digest (`content_fingerprint`, bare hex), URI, public URL, media type,
   size, `source_sha256`, method and reason; the `fetched` list; the tool versions; and
   `duration_us` (the longest fetched duration).
5. **States:** `queued` → `requested` → `stored` | `failed` | `abandoned`.
   - While `ARCHIVER_MEDIA_ISSUANCE` is off, preservations stay `queued`.
   - The dispatcher issues the oldest queued preservation while fewer than
     `ARCHIVER_MEDIA_MAX_IN_FLIGHT` (default 2) media commands are open. It runs on `POST`, on each
     closing fact, and on every reaper tick. A transaction-scoped advisory lock serializes it, so N
     can't be overshot.
6. **Facts:**
   - `media_stored` always closes the command (§6).
   - A terminal `media_failed` closes it `failed`; a non-terminal one is recorded and the command
     stays open.
   - The first success decides, and a success outranks a failure or an abandon (capture's C1).
   - An unknown `command_id` is acked and dropped.
7. **The reaper** abandons a command still open past `ARCHIVER_MEDIA_REAP_HORIZON` (default 86,400 s;
   Replicator's worst case is 12 h 10 m). If the flag is on, it re-issues once under a fresh
   `command_id` with what the old command sent (`MAX_MEDIA_REISSUES = 1`), as capture's reaper
   does.
   - **Changed from the #662 refinement 3:** no early re-issue once a later command has its fact.
     Replicator's crash path reclaims a command only after 4 h 10 m idle, so a later command can
     legitimately finish first. Re-issuing then would fetch hours of media twice.

## Tables

- **`media_preservations`:** the request. Its columns are the item, the source, the URL sent, the
  outputs, `kind`, the assignment and rendered `destination` (JSONB, as sent, or `NULL`), `refresh`,
  the state and timestamps, `reason` / `detail`, and from the fact `tools` and `fetched` (JSONB).
- **`media_commands`:** one row per `content.media` sent: `command_id`, the preservation, `attempt`,
  `reissue_of`, the state, `reason` / `detail` / `status_code` / `terminal` / `attempts`,
  `last_fact_at` and `closed_at`. The throttle counts open rows here.
- **`media_outputs`:** one row per (preservation, output), carrying the fact's per-output result.
  It is indexed on `content_fingerprint`, because slice C looks up analysis copies by digest.

## Steps (red → green each)

1. The template gate and the envelope schema (`purpose`, `media.*`), and the renderer's media
   vocabulary (with an example default, so every preview renders a media template).
2. Replication issuance skips media assignments, and the manual path refuses them.
3. The models and the migration.
4. The service: request (validation, dedupe, stems), dispatch and throttle, apply stored/failed,
   and the reaper.
5. The `content.artifacts` branches, the reaper timer, and the three setting knobs.
6. The API routes, schemas and serializers, plus key-scope coverage.
7. The SDK: regenerate, add wrappers (`request_media_preservation`, `get_media_preservation`), and
   bump the minor version.
8. Docs: a new `docs/MEDIA.md` (BUS.md and BUS_CONSUMERS.md are over budget, #574) linked from
   API, BUS, BUS_CONSUMERS, SCHEMA and ENVIRONMENT_BUS, plus the CHANGELOG.

## Out of scope

- The dashboard's display of a media assignment or a preservation (a follow-up issue).
- Slice C.
- Turning the flag on, which is the operator's step after broker#185's thresholds and
  `replicator.media` are in place.
