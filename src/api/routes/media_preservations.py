"""Media preservation routes under ``/info-items/{id}`` (archiver#662 slice B).

A client asks Archiver to preserve an Information Item's media; Archiver sends
``content.media`` to Replicator under the in-flight throttle and records what
comes back on ``content.artifacts``. Contract: ``docs/MEDIA.md``.
"""

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import get_db_session
from src.api.errors import FieldError, raise_envelope
from src.api.schemas.media_preservation import MediaPreservationCreate, MediaPreservationOut
from src.api.schemas.types import ULIDStr
from src.api.scopes import requires
from src.api.serializers import media_preservation_to_out
from src.core.services import media_preservation as media

router = APIRouter(prefix="/info-items", tags=["media-preservations"])

# Which request field each refusal is about; unlisted codes point at the body.
_REFUSAL_PATHS = {
    "invalid_outputs": "/outputs",
    "invalid_kind": "/kind",
    "kind_required": "/kind",
    "no_source": "/info_source_id",
    "source_not_bound": "/info_source_id",
    "domain_suspended": "/info_source_id",
    "no_media_assignment": "/outputs",
    "ambiguous_media_assignment": "/outputs",
    "unrenderable": "/outputs",
}


@router.post(
    "/{info_item_id}/media-preservations",
    response_model=MediaPreservationOut,
    status_code=202,
    responses={200: {"model": MediaPreservationOut, "description": "Already answered"}},
    openapi_extra=requires("create"),
)
async def request_media_preservation(
    info_item_id: ULIDStr,
    body: MediaPreservationCreate,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> MediaPreservationOut:
    """Ask Archiver to preserve an InfoItem's media (archiver#662).

    - **202**: a new preservation, ``queued`` or, with a free slot, ``requested``.
    - **200**: an existing preservation already answers: one still open, or one
      stored with every requested output ``stored`` or ``not_applicable``
      (never on ``refresh``). Nothing is written.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``invalid_outputs``, ``kind_required``,
      ``no_source``, ``source_not_bound``, ``domain_suspended`` (the source's host
      is a paused or archived Domain, archiver#697; a covering preservation still
      answers 200), ``no_media_assignment``, ``ambiguous_media_assignment``,
      ``unrenderable``, ``invalid_destination``.

    Poll ``GET …/media-preservations/{preservation_id}`` for the outcome.
    """
    try:
        preservation, created = await media.request_preservation(
            session,
            ULID.from_str(info_item_id),
            outputs=body.outputs,
            kind=body.kind,
            info_source_id=ULID.from_str(body.info_source_id) if body.info_source_id else None,
            refresh=body.refresh,
        )
    except LookupError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except media.MediaRequestError as e:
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
    return media_preservation_to_out(await media.view(session, preservation))


@router.get(
    "/{info_item_id}/media-preservations/{preservation_id}",
    response_model=MediaPreservationOut,
    openapi_extra=requires("read"),
)
async def get_media_preservation(
    info_item_id: ULIDStr,
    preservation_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> MediaPreservationOut:
    """Read one of an InfoItem's media preservations (archiver#662).

    **404** when there is no such preservation, or it is another item's.
    """
    preservation = await media.find_preservation(
        session, ULID.from_str(info_item_id), ULID.from_str(preservation_id)
    )
    if preservation is None:
        raise_envelope(404, "lookup", "media preservation not found")
    return media_preservation_to_out(await media.view(session, preservation))
