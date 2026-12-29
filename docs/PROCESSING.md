# archiver — Processing requests (archiver#662 slice C)

A client asks Archiver to run one of Processor's media transforms over inputs Archiver recorded;
Archiver sends Processor one `content.process` command and records the answer from
`content.derived`. The wire models are co-core's (`ContentProcessCommandEmit`,
`ProcessingCompleteEvent`, `ProcessingFailedEvent`, `FeaturesSpec`, `AlignSpec`, from 0.54.10).
Code: `src/core/services/processing_requests.py`. Routes and SDK wrappers: [API.md](API.md).

**On in production since the CannObserv/cli#1562 Gate C go** (it shipped dark):
`deploy/archiver.service` sets `ARCHIVER_PROCESSING_ISSUANCE` ([ENVIRONMENT_BUS.md](ENVIRONMENT_BUS.md)).
Off, a request is recorded `queued` and nothing is sent; the queue drains when it is switched back
on.

## The request

`POST /processing-requests` (`create`):

| Field | Meaning |
|---|---|
| `processor` | `audio_features`: the speech envelope of one analysis copy. `align`: per-Segment offsets between two envelopes. `extract` is Watcher's and is not offered. |
| `inputs` | Digests, bare hex or `sha256:<hex>`, in order. `audio_features`: one, the `content_fingerprint` of a stored `analysis-audio/1` output ([MEDIA.md](MEDIA.md)). `align`: two, reference then target, each the `output.digest` of a stored, non-empty `audio_features` request. |
| `spec` | The processor's co-core spec (`FeaturesSpec`, `AlignSpec`), integers only. Validated by its model and sent whole (`to_spec()`), so its defaults are filled. |

**Inputs are never taken from the caller, and never rebuilt** (#698). The caller names digests;
Archiver sends each as the URI its producer's fact reported, read from its own record:
`media_outputs.uri` (Replicator's `media_stored`) for an analysis copy, and
`processing_requests.output_uri` (Processor's `processing_complete`) for an envelope. Each came
from co-core's `BlobStore.uri_for` in the producer's configured bucket, so it is accepted by
construction and stays right when a bucket moves; a rebuilt `blobs/<hex>.bin` would diverge
silently. A stored row with no recorded URI is not an input (`unknown_input`). Today both read
`gs://co-gcs-replicator/blobs/<hex>.bin` and `gs://co-gcs-processor/blobs/<hex>.bin`. The
command's `info_source_id`
(reporting only) is the analysis copy's preservation source, or the target's. `media_type` is the
contract's: `audio/ogg` for `audio_features`, null for `align`.

**The cache.** A request is keyed on (`processor`, the input digests in order, the spec's
fingerprint). **200** returns a request that already answers, and writes nothing:

- one still open, matched on the fingerprint computed at its request;
- one `stored` (an `empty` outcome included), matched on the **fact's** `spec_fingerprint`:
  Processor's word, never a local one. A fact whose fingerprint is null (co-core's derivation
  raised) or differs from Archiver's (a co-core skew) never answers from the cache: each repeat
  runs again.

**A verdict answers; a give-up never does** (#704, after #694). Since co-core 0.54.13 Processor
tells them apart: a give-up after three strikes (child timeouts, crashes, OOM kills) is
`attempts_exhausted`, and `extraction_error` is a verdict only (an `align` miss: "no alignment";
CannObserv/processor#224). The same release puts `processor_version` on every failure fact
(CannObserv/processor#225), and Archiver records it on the failed request.

- **A verdict answers with 200:** a `failed` request whose reason is `extraction_error` **and**
  whose `processor_version` is set, matched on the fingerprint computed at its request. The same
  inputs and spec fail the same way again, so a repeat isn't rerun.
- **Anything else issues again, with 202 and a new request:** `attempts_exhausted` (a cached
  give-up would be a permanent miss for a load blip), every other failure, an abandon, and an
  `extraction_error` with no `processor_version`. That last is a pre-split fact, which may be a
  give-up (#694). Production held no failed request when this shipped (2026-12-21).
- **Order:** stored, then open, then a verdict.

`processor_version` is recorded, never keyed.

**`align` is at `algorithm_version` 4 since co-core 0.61.0** (#741; 3 was #718, 2 was #712;
`audio_features` stays at 1). The version is part of the spec, so it moves the fingerprint: a spec
that names no version is sent at 4 and is never answered by an earlier version's result. Results
at versions 1 to 3 stay cached under their own fingerprints and answer only a spec that names
that `algorithm_version`. With no such result stored, Processor refuses that spec as
`extraction_error`, a verdict cached on its fingerprint. **Order, for any version bump:**
Processor moves first, Archiver after it is live, with no aligns in between. The reverse caches
the old Processor's refusals as verdicts under the fingerprint every default request uses.

Refusals are a 422, `kind: "domain"`, with the code in `errors[].code`; nothing is written. An
unknown `processor` or body field is the body's own 422.

| Code | Path | When |
|---|---|---|
| `invalid_inputs` | `/inputs` | the wrong number for the processor, or one that is not a sha256 digest |
| `unknown_input` | `/inputs` | no stored analysis copy, or no stored non-empty envelope, has that digest |
| `invalid_spec` | `/spec` | the processor's spec model refuses it (a float, an unknown key, a hop past its window) |
| `invalid_command` | (body) | co-core's Emit refuses the command |

`GET /processing-requests/{request_id}` (`read`) reads it back: `state` (`queued`, `requested`,
`stored`, `failed`, `abandoned`), the `inputs` and `spec` as sent, the latest `command_id` and
`attempt`, and once stored the `output` (`empty`, `digest`, `uri`, `size_bytes`, `media_type`,
`processor_version`, `spec_fingerprint`, `spec_schema_version`).

**The output inline.** A stored JSON output (`+json`: an alignment) of at most 1 MiB comes back
parsed in `output_inline`, read from its own content address and hash-checked against its digest.
Otherwise `output_inline` is null and `output_inline_reason` says why: `not_json` (an envelope),
`too_large`, `reader_not_configured`, `unavailable` (the read failed). The POST answers the same
way, so a cache hit carries its alignment.

**Reading a version-4 alignment.** `start_method` and `end_method` on each Segment name the rule
that gave the offset: `windows`, `fine`, `neighbours` or `shared` today, null on a refused boundary.
Documents from versions 1 to 3 have neither field, even where a boundary has an offset:
`start_status` and `end_status` say what was refused, never a missing method. Under `fine`,
`*_windows`, `*_located` and `*_agreeing` count short slices, not windows, `*_peak_ratio` is null,
`window_ms` isn't the length of what was counted, and `*_uncertainty` isn't comparable with a
`windows` one. Under `neighbours` or `shared` the uncertainty is copied from a neighbour, so it may
be a `fine` one. The document is co-core's (`AlignmentDocument`); Archiver passes it through and
doesn't model it.

## The command and its facts

- **The throttle.** At most `ARCHIVER_PROCESSING_MAX_IN_FLIGHT` (default 2) commands open at once,
  counted on `content.process` alone, oldest queued first. Dispatch runs on each request, each
  fact and each reaper sweep, serialized by an advisory lock. `content.process` is uncapped,
  like every command stream. A queued row co-core's Emit refuses at send closes `failed`
  (`invalid_command`) alone, and the queue moves on.
- **The ceiling is 2** (#695, `MAX_IN_FLIGHT_CEILING`); a higher setting is clamped to it, with a
  WARNING once per value. The cap is the fairness mechanism protecting Watcher's `extract` on
  Processor's serial consumer: a Watcher command can wait behind every open Archiver command,
  N × 3 attempts × 240 s + 120 s. At N=2 that is 1,560 s, under Watcher's 1,800 s line; at N=3 it
  is 2,280 s (Processor spec Section 4, `docs/specs/2026-09-29-processor-service-design.md`). N is
  the total across processors, so the bound holds as processors are added. Raising the ceiling
  is a code change citing a Processor spec amendment, and
  `test_the_ceiling_keeps_watchers_worst_wait_under_its_line` fails first.
- **The group.** `archiver.derived` reads `content.derived` from `$`: the stream's history is
  other issuers' answers. It is created at startup whatever the issuance flag says, under
  `ARCHIVER_BUS_CONSUMER` like the other groups. **No DLQ** (broker#185 (a)): an undecodable
  frame is acked with a WARNING, and the broker grants nothing on `content.derived.dlq`.
- **Other issuers' facts.** Watcher's `extract` facts share the stream. A fact for a command
  Archiver never issued is acked and dropped at DEBUG.
- **`processing_complete`** always closes its command. The first success decides the request's
  `output`, and it outranks a failure or an abandon. An output whose type isn't the processor's
  (`application/vnd.cannobserv.audio-envelope` from `audio_features`, `…alignment+json` from
  `align`) fails the request `unexpected_output`.
- **`processing_failed`** closes its command only when `terminal`; `transient` is recorded. The
  request fails only on its latest command's terminal failure, and never once stored. A fact
  older than one already applied is ignored.
- **Re-issue (Watcher's issuer rule).** Processor answers in order, so a command still silent
  when one issued after it is answered was lost, once past `REISSUE_GRACE` (30 min, above
  Processor's own bound of 2 × 3 × 240 s + 120 s), and only while issuance is on. It is abandoned
  (`no_fact_after_a_later_answer`), which frees its in-flight slot, and re-issued once under a
  fresh `command_id` when it was a first attempt its open request still waits on. A lost
  re-issue abandons its request; a lost command whose request is already settled is just closed.
- **The reaper** abandons a command open past 24 h (`no_fact_before_horizon`), and its request
  with it, on the replication reaper's timer. It never re-issues.

Tables `processing_requests`, `processing_commands` (migrations `6879724eef70`, `924ad7aa8c33`):
[SCHEMA_BUS.md](SCHEMA_BUS.md).

## Provisioning

The inline read is its own identity: the service account `archiver-alignment-reader` with
`roles/storage.objectViewer` on `gs://co-gcs-processor`, never the processor-text reader's key.
One key per reader, so either can be revoked alone. `deploy/archiver.service` loads it since the
flip (2026-12-19, step 3); without a key every JSON output reads `reader_not_configured`.

1. **Done 2026-12-19:** the account, `objectViewer` on `co-gcs-processor` (bucket-level, nothing
   else), and its key at `/etc/archiver/alignment-reader.json` (CannObserv/cli#1558
   issuecomment-7864282607). Place a key with
   `sudo install -o root -g root -m 0600 <key> /etc/archiver/alignment-reader.json`, never
   `umask 077; sudo tee`: the umask doesn't carry through sudo here, and that left the key
   `644` for 10 s.
2. **After slice C deploys**, prove the read with this release's own reader, as the unit's user
   and with the credential the unit will load. Any stored output's digest proves the identity,
   the key and the grant (a Watcher text prints `not-json`); the bytes are never printed:

   ```bash
   sudo systemd-run --pipe --wait --quiet -p User=archiver -p WorkingDirectory=/srv/archiver/live \
     -p LoadCredential=alignment-reader:/etc/archiver/alignment-reader.json \
     /srv/archiver/live/.venv/bin/python -m src.core.tools.check_alignment_reader 'sha256:<hex>'
   ```

   Exit 0 prints `ok <bytes> json|not-json`; 1 `unavailable: <reason>`; 2 no reader.
3. **Done 2026-12-19:** step 2 printed `ok 41 not-json` on release 5b02f71c0ca6
   (CannObserv/cli#1558 issuecomment-7870233817). **The flip:** uncomment both lines in `deploy/archiver.service` (`LoadCredential=alignment-reader:…`
   and its empty `SetCredential=` fallback), update
   `tests/deploy/test_archiver_unit_alignment_reader.py`, and deploy. The journal says
   `processing output reader configured (bucket co-gcs-processor)`.

Rollback re-comments both lines and redeploys.

## Not yet

Any processor but these two, a cross-item list, and the alignment JSON on the dashboard. InfoItem
detail lists the requests on the item's sources ([MEDIA_PAGES.md](MEDIA_PAGES.md)), never reading
an output.
