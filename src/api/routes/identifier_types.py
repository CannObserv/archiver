"""The identifier-type catalog (archiver#661), after Power Map's ``entity-identifier-types``.

Read it rather than hardcoding slugs: an unknown slug is refused
(``unknown_identifier_type``) everywhere one is taken. Paginated like every
Archiver list (Power Map's is bare); ordered by slug. Growing the catalog is an
``admin`` act. No route edits or deletes a type: a type in use keeps the rules
its identifiers were written under, so changing one is a migration.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from src.api.deps import get_db_session
from src.api.errors import FieldError, raise_422, raise_envelope
from src.api.schemas.identifier import IdentifierTypeCreate, IdentifierTypeOut
from src.api.schemas.pagination import Page
from src.api.scopes import requires
from src.api.serializers import identifier_type_to_out
from src.core.services import info_item_identifiers
from src.core.services.info_item_identifiers import PatternInvalidError, SlugTakenError

router = APIRouter(prefix="/identifier-types", tags=["identifier-types"])


@router.get("", response_model=Page[IdentifierTypeOut], openapi_extra=requires("read"))
async def list_identifier_types(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    session: AsyncSession = Depends(get_db_session),
) -> Page[IdentifierTypeOut]:
    """List the identifier types by slug: ``co_ulid`` is seeded."""
    rows, has_more = await info_item_identifiers.list_types(session, limit=limit, offset=offset)
    return Page[IdentifierTypeOut](
        items=[identifier_type_to_out(t) for t in rows],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.post(
    "",
    response_model=IdentifierTypeOut,
    status_code=201,
    openapi_extra=requires("admin"),
)
async def create_identifier_type(
    body: IdentifierTypeCreate,
    session: AsyncSession = Depends(get_db_session),
) -> IdentifierTypeOut:
    """Add an identifier type to the catalog.

    - **201**: added; its identifiers can be written at once.
    - **409**: the slug is taken (``data.slug``).
    - **422**: a malformed slug, or a ``value_pattern`` that does not compile
      (path ``/value_pattern``).
    """
    try:
        t = await info_item_identifiers.add_type(
            session,
            slug=body.slug,
            display_name=body.display_name,
            full_name=body.full_name,
            one_item_per_value=body.one_item_per_value,
            one_value_per_item=body.one_value_per_item,
            immutable=body.immutable,
            value_pattern=body.value_pattern,
        )
    except PatternInvalidError as e:
        raise_422(
            "value_pattern does not compile",
            errors=[FieldError(path="/value_pattern", message=str(e))],
            source_exc=e,
        )
    except SlugTakenError as e:
        raise_envelope(
            409,
            "conflict",
            f"identifier type {body.slug!r} already exists",
            data={"slug": body.slug},
            source_exc=e,
        )
    await session.commit()
    return identifier_type_to_out(t)
