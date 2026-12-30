"""Authoring tool endpoints under /api/v1/tools/*.

Non-mutating helpers that an LLM agent (or human operator) calls while
composing Information Items + SourceSpecs. Mutating CRUD lives on the existing
/api/v1/info-items and sub-resource routes. The exceptions are operator bus
controls: the registry republish trigger, DLQ triage (archiver#238), and
dead-lettered outbox triage (archiver#191).
"""

from typing import TYPE_CHECKING, NoReturn

from co_core_aio.fetch import AsyncFetchDriver
from fastapi import APIRouter, Depends, Query, Request
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.api.deps import (
    get_db_session,
    get_db_session_factory,
    get_fetch_driver,
    get_redis_client,
)
from src.api.errors import FieldError, raise_422, raise_envelope
from src.api.schemas.info_item import InfoItemOut
from src.api.schemas.pagination import Page
from src.api.schemas.tools import (
    ChunkPreviewOut,
    DeadLetteredOutboxRowOut,
    DeadLetterOut,
    DiscardDeadLettersRequest,
    DiscardDeadLettersResponse,
    DiscardOutboxRowsRequest,
    DiscardOutboxRowsResponse,
    FetchAndRenderRequest,
    FetchAndRenderResult,
    PreviewExtractionRequest,
    PreviewExtractionResult,
    ProposeSelectorsRequest,
    RearmOutboxRowsRequest,
    RearmOutboxRowsResponse,
    RearmResultOut,
    ReprocessDeadLettersRequest,
    ReprocessDeadLettersResponse,
    ReprocessResultOut,
    RepublishRegistryResponse,
    ResolveRepFieldsRequest,
    ResolveRepFieldsResponse,
    SelectorCandidateOut,
    TriageDlqStr,
    ValidateRepFieldsRequest,
    ValidateRepFieldsResponse,
    ValidateRepSpecRequest,
    ValidateRepSpecResponse,
    ValidateSourceSpecRequest,
    ValidateSourceSpecResponse,
    ValidateWatchSpecRequest,
    ValidateWatchSpecResponse,
)
from src.api.scopes import requires
from src.api.serializers import info_item_to_out
from src.core.changes.dlq_triage import (
    DiscardInterruptedError,
    ReprocessInterruptedError,
    discard_dead_letters,
    list_dead_letters,
    reprocess_dead_letters,
)
from src.core.changes.outbox_triage import (
    REARMABLE_TOPICS,
    discard_dead_lettered,
    list_dead_lettered,
    rearm_dead_lettered,
)
from src.core.power_map.snapshots import load_orgs
from src.core.public_base_url import public_base_url
from src.core.rep_fields import effective_rep_fields
from src.core.rep_fields_schema.validator import (
    validate_rep_fields,
    validate_rep_fields_against_spec,
)
from src.core.rep_spec_schema.validator import validate_rep_spec
from src.core.services.info_item_identifiers import identifiers_for
from src.core.services.item_status import load_watches
from src.core.source_spec_schema.validator import validate_source_spec
from src.core.tools.fetch_and_render import FETCH_RENDER_UNSUPPORTED, fetch_and_render
from src.core.tools.find_info_item import find_info_item
from src.core.tools.preview_extraction import (
    ExtractionFailedError,
    SourceSpecValidationError,
    preview_extraction,
)
from src.core.tools.propose_selectors import propose_selectors
from src.core.tools.target_fetch import TargetHttpError, TargetUnreachableError
from src.core.watch_spec_schema.validator import validate_watch_spec

if TYPE_CHECKING:
    from redis.asyncio import Redis as RedisAsync

router = APIRouter(prefix="/tools", tags=["tools"])


@router.post(
    "/validate-source-spec",
    response_model=ValidateSourceSpecResponse,
    response_model_exclude_none=True,
    openapi_extra=requires("read"),
)
async def validate_source_spec_route(
    body: ValidateSourceSpecRequest,
) -> ValidateSourceSpecResponse:
    """Validate a SourceSpec document against the v1 JSON Schema.

    Always returns 200 — the response body's ``valid`` flag carries the
    validation outcome, and ``errors`` carries field-level issues. This
    differs from create/patch routes (which return 422 on invalid input);
    here, validation IS the purpose, so the result is the response.
    """
    ok, errors = validate_source_spec(body.document)
    return ValidateSourceSpecResponse(
        valid=ok,
        errors=[FieldError(path=e["path"], message=e["message"]) for e in errors],
    )


@router.post(
    "/validate-rep-spec",
    response_model=ValidateRepSpecResponse,
    response_model_exclude_none=True,
    openapi_extra=requires("read"),
)
async def validate_rep_spec_route(
    body: ValidateRepSpecRequest,
) -> ValidateRepSpecResponse:
    """Validate a RepSpec document against the v1 envelope + provider sub-schema.

    Always returns 200 — the response body's ``valid`` flag carries the
    validation outcome, and ``errors`` carries field-level issues.
    """
    ok, errors = validate_rep_spec(body.document)
    return ValidateRepSpecResponse(
        valid=ok,
        errors=[FieldError(path=e["path"], message=e["message"]) for e in errors],
    )


@router.post(
    "/validate-rep-fields",
    response_model=ValidateRepFieldsResponse,
    response_model_exclude_none=True,
    openapi_extra=requires("read"),
)
async def validate_rep_fields_route(
    body: ValidateRepFieldsRequest,
) -> ValidateRepFieldsResponse:
    """Validate a rep_fields bag against the v1 schema and optional required_fields list.

    When ``required_fields`` is supplied, also checks that every 'ns.key' path
    resolves to a non-null value in the bag. Always returns 200 — validation is
    the purpose.
    """
    if body.required_fields is not None:
        # A raw bag with no InfoItem, so no linked org: org=None is permanent
        # here, not a placeholder awaiting #304 (archiver#303).
        ok, errors = validate_rep_fields_against_spec(body.bag, body.required_fields, org=None)
    else:
        ok, errors = validate_rep_fields(body.bag)
    return ValidateRepFieldsResponse(
        valid=ok,
        errors=[FieldError(path=e["path"], message=e["message"]) for e in errors],
    )


@router.post(
    "/resolve-rep-fields", response_model=ResolveRepFieldsResponse, openapi_extra=requires("read")
)
async def resolve_rep_fields_route(
    body: ResolveRepFieldsRequest,
) -> ResolveRepFieldsResponse:
    """Enrich a raw rep_fields bag with slug companions and acronym_or_title derivations.

    Idempotent: existing ``_slug`` keys are preserved. Unknown namespaces and
    non-string values pass through unchanged.
    """
    # A raw bag with no InfoItem, so no linked org: permanent, not awaiting #304.
    resolved = effective_rep_fields(body.bag, org=None)
    return ResolveRepFieldsResponse(bag=resolved)


@router.get("/find-info-items", response_model=list[InfoItemOut], openapi_extra=requires("read"))
async def find_info_items_route(
    q: str = Query(
        min_length=1,
        description="Substring matched against name + description (case-insensitive).",
    ),
    limit: int = Query(default=20, ge=1, le=100, description="Maximum matches to return."),
    session: AsyncSession = Depends(get_db_session),
) -> list[InfoItemOut]:
    """Search Information Items by name or description (substring, case-insensitive).

    Use this *before* ``create_info_item`` to avoid duplicating an existing
    Information Item. Returns up to ``limit`` matches, newest first.
    """
    items = await find_info_item(session, q, limit=limit)
    base_url = public_base_url()
    orgs = await load_orgs(session, items)
    item_ids = [item.info_item_id for item in items]
    identifiers = await identifiers_for(session, item_ids)
    watches = await load_watches(session, item_ids)
    return [
        info_item_to_out(
            item,
            base_url=base_url,
            org=orgs.get(item.pm_org_id) if item.pm_org_id else None,
            identifiers=identifiers.get(item.info_item_id, []),
            watch=watches[item.info_item_id],
        )
        for item in items
        if item.info_item_id in watches  # deleted since the search
    ]


@router.post(
    "/fetch-and-render", response_model=FetchAndRenderResult, openapi_extra=requires("create")
)
async def fetch_and_render_route(
    body: FetchAndRenderRequest,
    driver: AsyncFetchDriver = Depends(get_fetch_driver),
) -> FetchAndRenderResult:
    """Fetch a target URL and return its body + headers for downstream tools.

    Use during SourceSpec authoring to inspect what the extractor will see (e.g.
    pipe the body into ``propose_selectors`` or ``preview_extraction``). Body
    payloads larger than 5 MiB are truncated; ``truncated`` flags the case.
    **Over HTTP only.** Archiver has no browser, so ``render=True`` is a 501,
    and on a source whose render mode is ``browser`` (archiver#379) this shows
    the HTTP response, which can be the empty shell the mode exists to avoid.
    A selector authored on that shell may not match the rendered DOM.

    A target that answers, with any status, is a 200: a non-2xx is reported in
    ``status_code``, not refused. A fetch that fails (DNS, a refused connection,
    a timeout, a TLS error that outlasts the retries) returns 422 with the
    standard error envelope, ``kind="domain"`` and ``code`` ``target_unreachable``
    at ``/url``, as ``preview-extraction`` and ``propose-selectors`` do (#561).
    """
    if body.render:
        raise_envelope(501, "unimplemented", FETCH_RENDER_UNSUPPORTED)
    try:
        result = await fetch_and_render(driver, str(body.url), render=False)
    except TargetUnreachableError as e:
        _raise_fetch_refusal(e)
    return FetchAndRenderResult(
        url=result.url,
        status_code=result.status_code,
        headers=result.headers,
        body=result.body,
        body_bytes_total=result.body_bytes_total,
        truncated=result.truncated,
        screenshot_url=result.screenshot_url,
    )


def _raise_fetch_refusal(e: TargetUnreachableError | TargetHttpError) -> NoReturn:
    """422 ``kind="domain"`` for a refused fetch, shared by the three fetching tools.

    Preview and propose raise both (#473); fetch-and-render raises only
    ``TargetUnreachableError`` (#561), since a non-2xx is its answer.

    ``target_unreachable``: a transport error. ``target_http_error``: the target
    answered a non-2xx, so nothing was read; ``data`` carries ``status_code`` and
    ``challenge`` (``cf-mitigated: challenge``, advisory only) beside the message.
    """
    if isinstance(e, TargetHttpError):
        code = "target_http_error"
        data = {"status_code": e.status_code, "challenge": e.challenge}
    else:
        code, data = "target_unreachable", None
    raise_422(
        str(e),
        kind="domain",
        errors=[FieldError(path="/url", message=str(e), code=code)],
        data=data,
        source_exc=e,
    )


@router.post(
    "/preview-extraction", response_model=PreviewExtractionResult, openapi_extra=requires("create")
)
async def preview_extraction_route(
    body: PreviewExtractionRequest,
    driver: AsyncFetchDriver = Depends(get_fetch_driver),
) -> PreviewExtractionResult:
    """Validate, fetch, extract, and fingerprint with a candidate SourceSpec.

    Composes ``validate_source_spec`` + a 2xx-only fetch + the extractor
    Processor would dispatch for the response's media type (RSS/Atom: one line
    per item) + the canonical-text fingerprint, so an authoring agent can verify
    the spec yields the expected content before persisting.

    **Over HTTP only.** It takes a URL, not a source, and Archiver has no
    browser: for a source whose render mode is ``browser`` (archiver#379) it
    extracts from the HTTP response, which can be an empty shell, so a selector
    that previews here may not match the DOM Replicator renders.

    Returns 422 with the standard error envelope: ``kind="schema"`` when the spec
    fails validation or no extractor honours it on this body (``css`` on XML,
    ``jsonpath`` on HTML, ``css`` or ``xpath`` on JSON, an invalid ``xpath`` or
    ``jsonpath``), ``kind="domain"`` with ``code`` ``target_unreachable`` (the
    fetch failed), ``target_http_error`` (the target answered a non-2xx, e.g. a
    403 bot challenge: nothing is extracted, and ``data`` carries
    ``status_code`` and ``challenge``) or ``extraction_failed`` (the body would
    not parse).
    """
    try:
        result = await preview_extraction(driver, body.url, body.source_spec)
    except SourceSpecValidationError as e:
        raise_422(
            "source_spec validation failed",
            kind="schema",
            errors=[FieldError(path=err["path"] or "", message=err["message"]) for err in e.errors]
            or [FieldError(path="", message=str(e))],
            source_exc=e,
        )
    except (TargetUnreachableError, TargetHttpError) as e:
        _raise_fetch_refusal(e)
    except ExtractionFailedError as e:
        raise_422(
            str(e),
            kind="domain",
            errors=[FieldError(path="/url", message=str(e), code="extraction_failed")],
            source_exc=e,
        )

    return PreviewExtractionResult(
        chunks=[
            ChunkPreviewOut(
                index=c.index,
                chunk_type=c.chunk_type,
                label=c.label,
                text=c.text,
                char_count=c.char_count,
            )
            for c in result.chunks
        ],
        total_chars=result.total_chars,
        fingerprint_algorithm=result.fingerprint_algorithm,
        computed_fingerprint=result.computed_fingerprint,
        page_title=result.page_title,
    )


@router.post(
    "/propose-selectors",
    response_model=list[SelectorCandidateOut],
    openapi_extra=requires("create"),
)
async def propose_selectors_route(
    body: ProposeSelectorsRequest,
    driver: AsyncFetchDriver = Depends(get_fetch_driver),
) -> list[SelectorCandidateOut]:
    """Suggest selector candidates for content matching ``description``.

    The response's media type picks the algorithm, as ``preview-extraction``
    dispatches (#2): ``css`` for HTML, ``xpath`` for XML (RSS and Atom included;
    each step matches by ``local-name()``, so a namespaced feed works), ``jsonpath``
    for JSON. PDF, CSV and XLSX take ``full_page`` only: one candidate with an empty
    ``selector`` when the full-page text contains the description. Each candidate's
    ``algorithm`` is the ``extraction.algorithm`` to pair it with.

    Heuristic: case-insensitive substring match on the text the extractor gives,
    the tightest element kept, ranked by ``stability_score``. Empty match set, or a
    body that won't parse, returns ``[]``. Operators always verify the chosen
    candidate via ``preview_extraction`` before persisting a SourceSpec.

    Returns 422 with the standard error envelope, ``kind="domain"``, as
    ``preview-extraction`` does (#473): ``code`` ``target_unreachable`` (the
    fetch failed) or ``target_http_error`` (the target answered a non-2xx, e.g.
    a 403 bot challenge: nothing is proposed, and ``data`` carries
    ``status_code`` and ``challenge``).
    """
    try:
        candidates = await propose_selectors(
            driver, str(body.url), body.description, top_k=body.top_k
        )
    except (TargetUnreachableError, TargetHttpError) as e:
        _raise_fetch_refusal(e)
    return [
        SelectorCandidateOut(
            selector=c.selector,
            algorithm=c.algorithm,
            sample_text=c.sample_text,
            stability_score=c.stability_score,
        )
        for c in candidates
    ]


@router.post(
    "/validate-watch-spec",
    response_model=ValidateWatchSpecResponse,
    response_model_exclude_none=True,
    openapi_extra=requires("read"),
)
async def validate_watch_spec_route(
    body: ValidateWatchSpecRequest,
) -> ValidateWatchSpecResponse:
    """Validate a WatchSpec document against the v1 JSON Schema.

    Always returns 200 — the response body's ``valid`` flag carries the
    validation outcome, and ``errors`` carries field-level issues.
    """
    ok, errors = validate_watch_spec(body.document)
    return ValidateWatchSpecResponse(
        valid=ok,
        errors=[FieldError(path=e["path"], message=e["message"]) for e in errors],
    )


@router.post(
    "/republish-registry-announcements",
    status_code=202,
    response_model=RepublishRegistryResponse,
    openapi_extra=requires("admin"),
)
async def republish_registry_announcements_route(request: Request) -> RepublishRegistryResponse:
    """Trigger an immediate full-set republish on ``info.registry`` (archiver#141).

    The operator's "republish now": sets the event the snapshot loop waits on,
    so the publish happens on the loop's task — 202, never blocking an HTTP
    worker on a full-set publish. 409 when the bus is dormant (no
    ``ARCHIVER_REDIS_URL``, e.g. the dev server): a silent 202 that never
    publishes would read as success.
    """
    trigger = getattr(request.app.state, "registry_snapshot_trigger", None)
    if trigger is None:
        raise_envelope(
            409,
            "conflict",
            "registry snapshot loop is not running (bus dormant — no ARCHIVER_REDIS_URL)",
        )
    trigger.set()
    return RepublishRegistryResponse(triggered=True)


def _require_bus(redis: "RedisAsync | None") -> "RedisAsync":
    """409 when bus-dormant: an empty listing would read as a clean queue."""
    if redis is None:
        raise_envelope(409, "conflict", "no broker client (bus dormant — no ARCHIVER_REDIS_URL)")
    return redis


@router.get(
    "/dead-letters/{dlq}", response_model=Page[DeadLetterOut], openapi_extra=requires("admin")
)
async def list_dead_letters_route(
    dlq: TriageDlqStr,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    redis: "RedisAsync | None" = Depends(get_redis_client),
) -> Page[DeadLetterOut]:
    """List one of archiver's three DLQs, oldest first, for triage (archiver#238).

    Each entry is tried against the running co-core, so ``decodes`` answers the
    version-skew question. 503 when the broker cannot be read, distinct from an
    empty page.
    """
    client = _require_bus(redis)
    try:
        entries, has_more = await list_dead_letters(client, dlq, limit=limit, offset=offset)
    except (RedisError, OSError) as e:
        raise_envelope(503, "server", f"broker read failed: {type(e).__name__}", source_exc=e)
    return Page[DeadLetterOut](
        items=[DeadLetterOut.model_validate(entry, from_attributes=True) for entry in entries],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/dead-letters/{dlq}/discard",
    response_model=DiscardDeadLettersResponse,
    openapi_extra=requires("admin"),
)
async def discard_dead_letters_route(
    dlq: TriageDlqStr,
    body: DiscardDeadLettersRequest,
    redis: "RedisAsync | None" = Depends(get_redis_client),
) -> DiscardDeadLettersResponse:
    """Delete the named entries from one of archiver's three DLQs (archiver#238, #399).

    ``XDEL`` by id, each frame logged in full to journald first. Ids not in the
    queue come back in ``not_found`` rather than failing the request, so a
    retried discard is harmless; such an id is answered from the read, and no
    ``XDEL`` is sent for it. A broker failure part-way through is a 503 whose
    ``data`` carries ``discarded``, ``not_found`` and ``in_doubt`` (the id whose
    delete was in flight, or null): the progress a retry could not reconstruct.
    """
    client = _require_bus(redis)
    try:
        result = await discard_dead_letters(client, dlq, body.entry_ids)
    except DiscardInterruptedError as e:
        raise_envelope(
            503,
            "server",
            str(e),
            data={
                "discarded": list(e.discarded),
                "not_found": list(e.not_found),
                "in_doubt": e.in_doubt,
            },
            source_exc=e,
        )
    return DiscardDeadLettersResponse(
        discarded=list(result.discarded), not_found=list(result.not_found)
    )


@router.post(
    "/dead-letters/{dlq}/reprocess",
    response_model=ReprocessDeadLettersResponse,
    openapi_extra=requires("admin"),
)
async def reprocess_dead_letters_route(
    dlq: TriageDlqStr,
    body: ReprocessDeadLettersRequest,
    redis: "RedisAsync | None" = Depends(get_redis_client),
    session_factory: async_sessionmaker[AsyncSession] = Depends(get_db_session_factory),
) -> ReprocessDeadLettersResponse:
    """Run the named entries through the queue's own handler (archiver#238).

    The handler is the one the consumer loop runs, so an entry is decided exactly
    as a live delivery would be; only a settled one is ``XDEL``ed, after its frame
    is logged. An entry another group parked, or one with no provenance, is left
    alone. Every outcome is per entry, in request order. A broker failure
    part-way through is a 503 whose ``data`` carries ``results`` so far and
    ``in_doubt`` (the id whose delete was in flight, its handler already
    committed; or null).
    """
    client = _require_bus(redis)
    try:
        results = await reprocess_dead_letters(
            client, dlq, body.entry_ids, session_factory=session_factory
        )
    except ReprocessInterruptedError as e:
        raise_envelope(
            503,
            "server",
            str(e),
            data={
                "results": [
                    ReprocessResultOut.model_validate(r, from_attributes=True).model_dump()
                    for r in e.results
                ],
                "in_doubt": e.in_doubt,
            },
            source_exc=e,
        )
    return ReprocessDeadLettersResponse(
        results=[ReprocessResultOut.model_validate(r, from_attributes=True) for r in results]
    )


@router.get(
    "/outbox/dead-lettered",
    response_model=Page[DeadLetteredOutboxRowOut],
    openapi_extra=requires("admin"),
)
async def list_dead_lettered_outbox_route(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    session: AsyncSession = Depends(get_db_session),
) -> Page[DeadLetteredOutboxRowOut]:
    """List dead-lettered outbox rows, oldest first, for triage (archiver#191).

    The rows behind the ``dead_lettered_count`` warning. A database read, so
    unlike the DLQ routes it works bus-dormant, on the dev server included.
    """
    rows, has_more = await list_dead_lettered(session, limit=limit, offset=offset)
    return Page[DeadLetteredOutboxRowOut](
        items=[
            DeadLetteredOutboxRowOut(
                row_id=str(row.id),
                topic=row.topic,
                event_type=row.payload.get("event_type") if isinstance(row.payload, dict) else None,
                payload=row.payload,
                last_error=row.last_error,
                publish_attempts=row.publish_attempts,
                created_at=row.created_at,
                dead_lettered_at=row.dead_lettered_at,
                rearmable=row.topic in REARMABLE_TOPICS,
            )
            for row in rows
        ],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.post(
    "/outbox/dead-lettered/discard",
    response_model=DiscardOutboxRowsResponse,
    openapi_extra=requires("admin"),
)
async def discard_dead_lettered_outbox_route(
    body: DiscardOutboxRowsRequest,
    session: AsyncSession = Depends(get_db_session),
) -> DiscardOutboxRowsResponse:
    """Delete the named dead-lettered outbox rows (archiver#191).

    Each row is logged in full to journald first. One transaction, so a failure
    deletes nothing. An id that is not a dead-lettered row comes back in
    ``not_found`` - a live or published row is never touched - so a retried
    discard is harmless.
    """
    outcome = await discard_dead_lettered(session, body.row_ids)
    return DiscardOutboxRowsResponse(discarded=outcome.discarded, not_found=outcome.not_found)


@router.post(
    "/outbox/dead-lettered/rearm",
    response_model=RearmOutboxRowsResponse,
    openapi_extra=requires("admin"),
)
async def rearm_dead_lettered_outbox_route(
    body: RearmOutboxRowsRequest,
    session: AsyncSession = Depends(get_db_session),
) -> RearmOutboxRowsResponse:
    """Return the named dead-lettered outbox rows to the drain's queue (archiver#191).

    Clears ``dead_lettered_at`` and resets ``publish_attempts``. A row whose
    payload still does not build is ``rejected``, and one whose topic is not
    ``info.changes`` is ``refused``; neither changes. Every outcome is per row,
    in request order.
    """
    results = await rearm_dead_lettered(session, body.row_ids)
    return RearmOutboxRowsResponse(
        results=[RearmResultOut.model_validate(r, from_attributes=True) for r in results]
    )
