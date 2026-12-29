"""Copy an item's current version now, and follow the copy (archiver#748).

A RepSpec assignment copies the *next* version. These routes ask for the one already
stored, through the function the dashboard's Replicate now uses, and read the command
back. Contract: ``docs/REPLICATE_NOW.md``.
"""

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import ApiPrincipal, get_api_principal, get_db_session
from src.api.errors import FieldError, raise_envelope
from src.api.schemas.replication import (
    InfoItemRepSpecDetailOut,
    ReplicateRequest,
    ReplicationCommandOut,
)
from src.api.schemas.types import ULIDStr
from src.api.scopes import requires
from src.api.serializers import info_item_rep_spec_to_out, replication_command_to_out
from src.core.models import InfoItemRepSpec
from src.core.services.fetch_discontinuity import Actor
from src.core.services.replication_issuance import (
    ANSWERED_BY_OPEN,
    ANSWERED_BY_STORED_OR_OPEN,
    ManualIssuanceError,
    issue_for_assignment,
    lock_assignment,
    manual_issuance_refusal,
    skip_refusal,
)
from src.core.services.replication_status import command_view

router = APIRouter(prefix="/info-items", tags=["replication"])


@router.post(
    "/{info_item_id}/rep-spec-assignments/{assignment_id}/replicate",
    response_model=ReplicationCommandOut,
    status_code=202,
    responses={200: {"model": ReplicationCommandOut, "description": "Already answered"}},
    openapi_extra=requires("create"),
)
async def replicate_assignment(
    info_item_id: ULIDStr,
    assignment_id: ULIDStr,
    response: Response,
    body: ReplicateRequest | None = None,
    principal: ApiPrincipal = Depends(get_api_principal),
    session: AsyncSession = Depends(get_db_session),
) -> ReplicationCommandOut:
    """Copy the item's current version to this assignment's destination (archiver#748).

    **The copy is permanent and public.** Assigning alone doesn't make one: it waits for
    the next version. The body is optional.

    - **202**: a new command, ``requested``. Poll ``GET …/{assignment_id}`` for the outcome.
    - **200**: nothing was issued. This version is already stored at this destination
      (``complete``), or its command is still open. With ``refresh``, only an open one.
    - **404**: no such InfoItem, or the assignment isn't its own.
    - **422** with the refusal's code. Nothing to copy: ``not_active``,
      ``media_assignment``, ``no_active_source``, ``no_revision``,
      ``assignment_unreachable``. Refused and recorded as a ``skipped`` command, named in
      ``data``: ``blob_absent``, ``blob_expired_locally``, ``unrenderable``,
      ``destination_collision``, ``unsupported_command``.
    """
    refresh = body is not None and body.refresh
    assignment = await lock_assignment(
        session, ULID.from_str(info_item_id), ULID.from_str(assignment_id)
    )
    if assignment is None:
        raise_envelope(404, "lookup", "Assignment not found")
    try:
        outcome = await issue_for_assignment(
            session,
            assignment,
            actor=Actor.api(principal.user_id, principal.key_id),
            answered_by=ANSWERED_BY_OPEN if refresh else ANSWERED_BY_STORED_OR_OPEN,
        )
    except ManualIssuanceError as e:
        code, message = manual_issuance_refusal(e)
        raise_envelope(
            422,
            "domain",
            message,
            errors=[FieldError(path="", message=message, code=code)],
            source_exc=e,
        )
    # Before a skip is raised, or its row is lost with the error.
    await session.commit()
    if outcome.skipped is not None:
        row = outcome.skipped
        code, message = skip_refusal(row.reason)
        raise_envelope(
            422,
            "domain",
            message,
            errors=[FieldError(path="", message=message, code=code)],
            data={
                "command_id": row.command_id,
                "source_revision_id": str(row.source_revision_id),
                "detail": row.detail,
            },
        )
    if not outcome.new:
        response.status_code = 200
    view = await command_view(session, assignment.id, command_id=outcome.command.command_id)
    return replication_command_to_out(view)


@router.get(
    "/{info_item_id}/rep-spec-assignments/{assignment_id}",
    response_model=InfoItemRepSpecDetailOut,
    openapi_extra=requires("read"),
)
async def get_rep_spec_assignment(
    info_item_id: ULIDStr,
    assignment_id: ULIDStr,
    command_id: str | None = Query(
        default=None,
        description="Read this command of the assignment's instead of the latest.",
    ),
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemRepSpecDetailOut:
    """Read one RepSpec assignment with its latest replication command (archiver#748).

    Active or not. A new version issues its own command, which is then the latest: pass
    ``command_id`` to keep following yours.

    **404**: no such InfoItem, the assignment isn't its own, or ``command_id`` isn't one of
    the assignment's.
    """
    assignment = await session.get(InfoItemRepSpec, ULID.from_str(assignment_id))
    if assignment is None or assignment.info_item_id != ULID.from_str(info_item_id):
        raise_envelope(404, "lookup", "Assignment not found")
    view = await command_view(session, assignment.id, command_id=command_id)
    if view is None and command_id is not None:
        raise_envelope(404, "lookup", "replication command not found for this assignment")
    return InfoItemRepSpecDetailOut(
        **info_item_rep_spec_to_out(assignment).model_dump(),
        command=None if view is None else replication_command_to_out(view),
    )
