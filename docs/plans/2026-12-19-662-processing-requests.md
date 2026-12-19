# #662 slice C: processing requests

Ships dark behind `ARCHIVER_PROCESSING_ISSUANCE`. Inputs: the #662 body, the relay comments
(7856989167, 7861848439, 7862448785, 7862538710, 7862339506, 7863275630, 7863525987, 7863636185),
co-core 0.54.10's `ContentProcessCommandEmit`, `ProcessingCompleteEvent`, `ProcessingFailedEvent`,
`FeaturesSpec` and `AlignSpec`.

## Contract decisions

- **Processors:** `audio_features` (1 input: a stored `analysis-audio/1` digest Archiver recorded
  from `media_stored`) and `align` (2 inputs, reference then target: `output_digest`s of stored
  `audio_features` requests). `extract` is Watcher's and is refused here.
- **Input URIs are derived, never taken:** `gs://co-gcs-replicator/blobs/<hex>.bin` for the
  analysis copy and `gs://co-gcs-processor/blobs/<hex>.bin` for an envelope (the store form
  Processor requires). `media_type` is the contract's: `audio/ogg` for `audio_features`, null for
  `align`.
- **`info_source_id` is derived from the inputs**, per the contract: the analysis copy's
  preservation source, or the target envelope's request source. The body takes none.
- **Spec sent whole:** the body's `spec` is validated by the processor's model and sent as its
  `to_spec()`, so defaults are filled and `algorithm_version` is always present.
- **Cache index:** (processor, input digests in order, `spec_fingerprint`). A finished request
  matches on the **fact's** `spec_fingerprint` (Processor's word, never a local digest). A request
  still open matches on the fingerprint computed at the request. Cacheable outcomes: stored
  (empty included) and a terminal `extraction_error` (an `align` miss is "no alignment"). Any
  other failure, and an abandon, lets a new request re-issue.
- **Facts:** media's rule: the first success decides and outranks a failure or an abandon; a
  terminal failure fails the request only from its latest command. A fact for a command Archiver didn't issue
  (Watcher's `extract`) is acked and dropped quietly. A fact Archiver can't apply (an output type
  that doesn't match the processor) fails the request, reason `unexpected_output`, and is acked.
  Undecodable frames are acked with a WARNING: no DLQ (broker#185 (a)).
- **Retries (Watcher's issuer rule):** a silent command is re-issued once, only after Processor
  answers a command Archiver issued later, and only when it has been open past Processor's own
  bound (`REISSUE_GRACE`, 30 min > 2 × 3 × 240 + 120 s). The 24 h hard limit closes a request
  `abandoned`.
- **Throttle:** `ARCHIVER_PROCESSING_MAX_IN_FLIGHT`, default 2, counted on `content.process`
  alone (per stream, the cli operator's ruling). Unit-only, like the flag.
- **The group:** `archiver.derived` on `content.derived`, created at startup from `$` whatever
  the flag says. Joins `OWNED_GROUPS`; `content.derived.dlq` stays out of `TRIAGE_DLQS`.
- **Inline output:** `GET` reads a JSON output (`+json` media type) of at most 1 MiB from
  `co-gcs-processor` as `archiver-alignment-reader` (credential `alignment-reader`, the
  capture reader's shape), hash-checked. Otherwise the output is described, not inlined.

## Tables

- `processing_requests`: `request_id`, `processor`, `info_source_id`, `input_digests` (ARRAY,
  ordered), `inputs` (JSONB as sent), `spec` (JSONB as sent), `spec_fingerprint`, `media_type`,
  `state` (queued/requested/stored/failed/abandoned), `reason`, `detail`, `created_at`,
  `issued_at`, `closed_at`, and the outcome: `empty`, `output_digest`, `output_uri`,
  `output_size_bytes`, `output_media_type`, `processor_version`, `fact_spec_fingerprint`,
  `spec_schema_version`, `decided_by_command_id`.
- `processing_commands`: `command_id`, `request_id`, `reissue_of`, `attempt`, `issued_at`,
  `state`, `reason`, `detail`, `terminal`, `last_fact_at`, `closed_at`.

## Steps

1. Group loop: per-consumer `start_id` and `dead_letters`.
2. Models and migration.
3. Service: request, dispatch under N, facts, re-issue, reaper half.
4. `content.derived` consumer, `OWNED_GROUPS`, the reaper sweep, startup wiring.
5. The alignment reader and the unit credential.
6. API, SDK 5.27.0, v4.60.0, docs.
