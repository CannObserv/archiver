"""Retrieval routes under ``/info-items/{id}`` (archiver#714 slice C).

A retrieval is one fetch of an item's active source, tracked until the raw file is
kept. Registering an item queues one; these routes ask for another and read them
back. Contract: ``docs/RETRIEVAL.md``.
"""

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import get_db_session
from src.api.errors import FieldError, raise_envelope
from src.api.schemas.pagination import Page
from src.api.schemas.retrieval import RetrievalCreate, RetrievalOut
from src.api.schemas.types import ULIDStr
from src.api.scopes import requires
from src.api.serializers import retrieval_to_out
from src.core.services import retrievals

router = APIRouter(prefix="/info-items", tags=["retrievals"])


@router.post(
    "/{info_item_id}/retrievals",
    response_model=RetrievalOut,
    status_code=202,
    responses={200: {"model": RetrievalOut, "description": "Already answered"}},
    openapi_extra=requires("create"),
)
async def request_retrieval(
    info_item_id: ULIDStr,
    response: Response,
    body: RetrievalCreate | None = None,
    session: AsyncSession = Depends(get_db_session),
) -> RetrievalOut:
    """Ask for an InfoItem's active source to be fetched and its file kept (archiver#714).

    Watched or not. The body is optional.

    - **202**: a new retrieval, ``queued`` or, with a free slot, ``requested``.
    - **200**: no fetch is needed. An open retrieval of this source, or one already
      fetched or kept; a source kept before retrievals existed answers ``kept``.
      With ``refresh``, only an open one. The file can be older than the latest
      scheduled check's: ``refresh`` fetches the current one.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``no_source``, ``not_extracted`` (the source has
      no specs), ``item_archived``, ``domain_suspended``. A 200 comes first: a kept
      file answers even where a new fetch would be refused.

    Poll ``GET …/retrievals/{retrieval_id}`` for the outcome.
    """
    try:
        row, queued = await retrievals.request_retrieval(
            session,
            ULID.from_str(info_item_id),
            refresh=body is not None and body.refresh,
        )
    except LookupError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except retrievals.RetrievalRefused as e:
        raise_envelope(
            422,
            "domain",
            str(e),
            errors=[FieldError(path="", message=str(e), code=e.code)],
            source_exc=e,
        )
    # Even when nothing was queued: a source already kept may have just got its row.
    await session.commit()
    if not queued:
        response.status_code = 200
    [view] = await retrievals.views(session, [row])
    return retrieval_to_out(view)


@router.get(
    "/{info_item_id}/retrievals",
    response_model=Page[RetrievalOut],
    openapi_extra=requires("read"),
)
async def list_retrievals(
    info_item_id: ULIDStr,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    session: AsyncSession = Depends(get_db_session),
) -> Page[RetrievalOut]:
    """List an InfoItem's retrievals, newest first, of every source it has had.

    **404** when there is no such InfoItem.
    """
    try:
        rows, has_more = await retrievals.list_retrievals(
            session, ULID.from_str(info_item_id), limit=limit, offset=offset
        )
    except LookupError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    return Page[RetrievalOut](
        items=[retrieval_to_out(v) for v in await retrievals.views(session, rows)],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{info_item_id}/retrievals/{retrieval_id}",
    response_model=RetrievalOut,
    openapi_extra=requires("read"),
)
async def get_retrieval(
    info_item_id: ULIDStr,
    retrieval_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> RetrievalOut:
    """Read one of an InfoItem's retrievals.

    **404** when there is no such retrieval, or it is another item's.
    """
    row = await retrievals.find_retrieval(
        session, ULID.from_str(info_item_id), ULID.from_str(retrieval_id)
    )
    if row is None:
        raise_envelope(404, "lookup", "retrieval not found")
    [view] = await retrievals.views(session, [row])
    return retrieval_to_out(view)
