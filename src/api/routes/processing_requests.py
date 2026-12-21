"""Processing request routes (archiver#662 slice C).

A client asks Archiver to run ``audio_features`` or ``align`` over inputs Archiver
recorded; Archiver sends ``content.process`` under the in-flight throttle and
records Processor's answer from ``content.derived``. Contract: ``docs/PROCESSING.md``.
"""

from typing import Any

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import get_db_session
from src.api.errors import FieldError, raise_envelope
from src.api.schemas.processing_request import (
    InlineReason,
    ProcessingRequestCreate,
    ProcessingRequestOut,
)
from src.api.schemas.types import ULIDStr
from src.api.scopes import requires
from src.api.serializers import processing_request_to_out
from src.core import alignment_reader
from src.core.alignment_reader import MAX_INLINE_BYTES, OutputUnavailable, read_output
from src.core.models import ProcessingRequest
from src.core.services import processing_requests as processing

router = APIRouter(prefix="/processing-requests", tags=["processing-requests"])

# Which request field each refusal is about; unlisted codes point at the body.
_REFUSAL_PATHS = {
    "unsupported_processor": "/processor",
    "invalid_inputs": "/inputs",
    "unknown_input": "/inputs",
    "invalid_spec": "/spec",
}


@router.post(
    "",
    response_model=ProcessingRequestOut,
    status_code=202,
    responses={200: {"model": ProcessingRequestOut, "description": "Already answered"}},
    openapi_extra=requires("create"),
)
async def request_processing(
    body: ProcessingRequestCreate,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> ProcessingRequestOut:
    """Ask Archiver to run a media processor over recorded inputs (archiver#662).

    - **202**: a new request, ``queued`` or, with a free slot, ``requested``.
    - **200**: a request already answers: one stored under the same spec
      fingerprint (an empty outcome included), one still open, or one failed with
      a verdict: ``extraction_error`` from a Processor that names its build
      (archiver#704). Nothing is written. Any other failure (``attempts_exhausted``,
      a give-up, among them) and a pre-split ``extraction_error`` never answer: a
      repeat issues again.
    - **422** with the refusal's code: ``invalid_inputs``, ``unknown_input``,
      ``invalid_spec``, ``invalid_command``.

    Poll ``GET /processing-requests/{request_id}`` for the outcome.
    """
    try:
        request, created = await processing.request_processing(
            session, processor=body.processor, inputs=body.inputs, spec=body.spec
        )
    except processing.ProcessingRequestError as e:
        raise_envelope(
            422,
            "domain",
            str(e),
            errors=[FieldError(path=_REFUSAL_PATHS.get(e.code, ""), message=str(e), code=e.code)],
            source_exc=e,
        )
    if created:
        await session.commit()
    else:
        response.status_code = 200
    return await _out(session, request)


@router.get(
    "/{request_id}",
    response_model=ProcessingRequestOut,
    openapi_extra=requires("read"),
)
async def get_processing_request(
    request_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> ProcessingRequestOut:
    """Read a processing request (archiver#662), its JSON output inline when readable.

    **404** when there is no such request.
    """
    request = await processing.find_request(session, ULID.from_str(request_id))
    if request is None:
        raise_envelope(404, "lookup", "processing request not found")
    return await _out(session, request)


async def _out(session: AsyncSession, request: ProcessingRequest) -> ProcessingRequestOut:
    """Read the view, end the transaction, then read the output inline.

    The bucket read can wait a minute. A cache hit still holds the advisory lock
    every processing write takes, and any read holds its transaction open: both
    end before the wait (#521). A commit, never a rollback: the factory's
    ``expire_on_commit=False`` keeps what was loaded, and a cache hit wrote nothing.
    """
    view = await processing.view(session, request)
    await session.commit()
    inline, reason = await _inline(request)
    return processing_request_to_out(view, inline=inline, inline_reason=reason)


async def _inline(request: ProcessingRequest) -> tuple[Any, InlineReason | None]:
    """The stored output, parsed, or ``None`` and why; nothing to say without an output."""
    if request.state != processing.STATE_STORED or request.empty or not request.output_digest:
        return None, None
    media_type = (request.output_media_type or "").split(";")[0].strip()
    if not (media_type == "application/json" or media_type.endswith("+json")):
        return None, "not_json"
    if (request.output_size_bytes or 0) > MAX_INLINE_BYTES:
        return None, "too_large"
    reader = alignment_reader.bound()
    if reader is None:
        return None, "reader_not_configured"
    try:
        return await read_output(reader, request.output_uri, request.output_digest), None
    except OutputUnavailable:
        return None, "unavailable"
