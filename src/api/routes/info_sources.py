"""Top-level InfoSource endpoints."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import ApiPrincipal, get_api_principal, get_db_session
from src.api.errors import FieldError, raise_422, raise_envelope
from src.api.schemas.info_source import (
    FetchDiscontinuityOut,
    InfoSourceCapturePolicyPatch,
    InfoSourceCreate,
    InfoSourceOut,
    InfoSourcePatch,
    InfoSourceRenderPatch,
)
from src.api.schemas.pagination import Page
from src.api.schemas.source_revision import SourceVersionOut
from src.api.schemas.types import ULIDStr
from src.api.scopes import requires
from src.api.serializers import (
    fetch_discontinuity_to_out,
    info_source_to_out,
    source_version_to_out,
)
from src.core.models import FetchDiscontinuityRow, InfoSource, SourceRevision
from src.core.services.capture import set_capture_policy
from src.core.services.fetch_discontinuity import Actor
from src.core.services.registry_announcement import announce_for_info_source
from src.core.services.render_mode import (
    CODE_RENDER_DISCONTINUITY,
    CODE_WAIT_NEEDS_BROWSER,
    KEEP,
    RenderDiscontinuity,
    WaitNeedsBrowser,
    set_render,
)
from src.core.services.replication_issuance import latest_revision_for_source
from src.core.services.replication_status import public_urls_by_revision
from src.core.services.revision_file import load_revision_files
from src.core.tools.create_info_source import (
    CreateInfoSourceError,
    InvalidSourceSpecError,
    InvalidUrlError,
    MixedAlgorithmFamilyError,
    create_info_source,
)
from src.core.tools.update_info_source_specs import (
    InfoSourceNotFoundError as UpdateNotFoundError,
)
from src.core.tools.update_info_source_specs import (
    InvalidSourceSpecError as UpdateInvalidSpecError,
)
from src.core.tools.update_info_source_specs import (
    MixedAlgorithmFamilyError as UpdateMixedFamilyError,
)
from src.core.tools.update_info_source_specs import update_info_source_specs

router = APIRouter(prefix="/info-sources", tags=["info-sources"])


@router.post("", response_model=InfoSourceOut, status_code=201, openapi_extra=requires("create"))
async def create_info_source_route(
    body: InfoSourceCreate,
    session: AsyncSession = Depends(get_db_session),
) -> InfoSourceOut:
    """Create a new InfoSource.

    Multiple InfoSources with the same URL are valid — different InfoItems may
    extract distinct semantic content from the same URL using different specs.
    """
    try:
        src = await create_info_source(session, url=body.url, source_specs=body.source_specs)
    except InvalidUrlError as e:
        raise_422("invalid url", kind="domain", source_exc=e)
    except InvalidSourceSpecError as e:
        raise_422("invalid source_spec", kind="schema", errors=e.errors, source_exc=e)
    except MixedAlgorithmFamilyError as e:
        raise_422("mixed algorithm families in source_specs", kind="domain", source_exc=e)
    except CreateInfoSourceError as e:
        raise_422(str(e), kind="domain", source_exc=e)

    await session.commit()
    await session.refresh(src)
    return info_source_to_out(src)


@router.patch(
    "/{info_source_id}/source-specs", response_model=InfoSourceOut, openapi_extra=requires("create")
)
async def patch_info_source_specs(
    info_source_id: ULIDStr,
    body: InfoSourcePatch,
    session: AsyncSession = Depends(get_db_session),
) -> InfoSourceOut:
    """Replace the source_specs list on an existing InfoSource.

    URL is immutable; only source_specs may be updated.
    """
    try:
        src = await update_info_source_specs(
            session,
            info_source_id=ULID.from_str(info_source_id),
            source_specs=body.source_specs,
        )
    except UpdateNotFoundError as e:
        raise_envelope(404, "lookup", "InfoSource not found", source_exc=e)
    except UpdateInvalidSpecError as e:
        raise_422("invalid source_spec", kind="schema", errors=e.errors, source_exc=e)
    except UpdateMixedFamilyError as e:
        raise_422("mixed algorithm families in source_specs", kind="domain", source_exc=e)

    # Fan out: one InfoSource can be the active primary for several InfoItems,
    # and the announcement grain is the item — N bindings, N announcements.
    await announce_for_info_source(session, ULID.from_str(info_source_id))
    await session.commit()
    await session.refresh(src)

    return info_source_to_out(src)


@router.patch(
    "/{info_source_id}/capture-policy",
    response_model=InfoSourceOut,
    openapi_extra=requires("create"),
)
async def patch_info_source_capture_policy(
    info_source_id: ULIDStr,
    body: InfoSourceCapturePolicyPatch,
    session: AsyncSession = Depends(get_db_session),
) -> InfoSourceOut:
    """Set or clear the InfoSource's viewport-capture policy (archiver#380).

    Replaced whole: omitted keys take their defaults, so the response shows the
    stored document. ``on_revision: true`` captures each new revision; ``null``
    clears the policy. Takes effect at the next capture; sends nothing itself.
    """
    try:
        src = await set_capture_policy(session, ULID.from_str(info_source_id), body.capture_policy)
    except LookupError as e:
        raise_envelope(404, "lookup", "InfoSource not found", source_exc=e)
    await session.commit()
    await session.refresh(src)
    return info_source_to_out(src)


def _requested_wait(body: InfoSourceRenderPatch) -> Any:
    """``KEEP`` when the body omits ``wait``; ``None`` to clear; else the canonical map."""
    if "wait" not in body.model_fields_set:
        return KEEP
    return None if body.wait is None else body.wait.canonical()


@router.patch(
    "/{info_source_id}/render", response_model=InfoSourceOut, openapi_extra=requires("create")
)
async def patch_info_source_render(
    info_source_id: ULIDStr,
    body: InfoSourceRenderPatch,
    session: AsyncSession = Depends(get_db_session),
    principal: ApiPrincipal = Depends(get_api_principal),
) -> InfoSourceOut:
    """Set the InfoSource's fetch render mode, http or browser (archiver#379), and its
    browser wait condition (archiver#615).

    A change is a fingerprint discontinuity: rendered bytes differ from HTTP
    bytes for the same URL, so the first revision after it reads as a content
    change. A change re-announces every item the source actively backs on
    info.registry (each generation bumped), is recorded against the calling key
    (listed by GET /info-sources/{id}/fetch-discontinuities), and is logged at
    WARNING.

    - **409** ``render_discontinuity``: a change without
      ``acknowledge_discontinuity: true``. Nothing is stored. ``data`` names the
      items it would re-announce, the latest revision's ``source_media_type``,
      and ``not_fetchable_media_type`` when a change to browser meets a non-HTML
      one, which Replicator closes ``not_fetchable``. Resend with the flag.
    - **422** ``wait_needs_browser``: a ``wait`` beside ``http``. Omit ``wait`` to
      keep the stored one, send ``null`` to clear it; a change to ``http`` clears
      it. A ``wait`` change is a discontinuity like a mode change: the 409 names
      ``/render``, ``/wait`` or both, and ``data`` carries ``wait_before`` and
      ``wait_after``. Each field that moves is recorded.
    - Saving the current mode and wait is a 200 that stores and announces nothing.

    A browser fetch renders one page at a time, a few seconds each, sharing
    Replicator's one browser with viewport capture: flipping many sources
    drains much more slowly than HTTP. preview-extraction and fetch-and-render
    fetch over HTTP only; Archiver can't preview a browser fetch.
    """
    try:
        result = await set_render(
            session,
            ULID.from_str(info_source_id),
            body.render,
            wait=_requested_wait(body),
            acknowledge_discontinuity=body.acknowledge_discontinuity,
            actor=Actor.api(principal.user_id, principal.key_id),
        )
    except LookupError as e:
        raise_envelope(404, "lookup", "InfoSource not found", source_exc=e)
    except WaitNeedsBrowser as e:
        raise_422(
            str(e),
            kind="body",
            errors=[FieldError(path="/wait", message=str(e), code=CODE_WAIT_NEEDS_BROWSER)],
            source_exc=e,
        )
    except RenderDiscontinuity as e:
        change = e.change
        message = (
            f"{len(change.info_item_ids)} item(s) re-announced; the first revision "
            "after the change reads as a content change"
        )
        moved = (("/render", change.render_moved), ("/wait", change.wait_moved))
        paths = [path for path, did_move in moved if did_move]
        raise_envelope(
            409,
            "conflict",
            f"changing {change.describe()} is a fingerprint discontinuity; resend with "
            "acknowledge_discontinuity to store it",
            errors=[
                FieldError(path=path, message=message, code=CODE_RENDER_DISCONTINUITY)
                for path in paths
            ],
            data=change.as_data(),
            source_exc=e,
        )
    await session.commit()
    await session.refresh(result.source)
    return info_source_to_out(result.source)


@router.get("", response_model=Page[InfoSourceOut], openapi_extra=requires("read"))
async def list_info_sources(
    url: str | None = Query(default=None, description="Filter by exact URL."),
    domain_name: str | None = Query(default=None, description="Filter by domain hostname."),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    session: AsyncSession = Depends(get_db_session),
) -> Page[InfoSourceOut]:
    """List InfoSources with offset pagination, optionally filtered by URL or domain."""
    stmt = select(InfoSource).order_by(InfoSource.created_at, InfoSource.info_source_id)
    if url is not None:
        stmt = stmt.where(InfoSource.url == url)
    if domain_name is not None:
        stmt = stmt.where(InfoSource.domain_name == domain_name)
    stmt = stmt.offset(offset).limit(limit + 1)
    rows = list((await session.execute(stmt)).scalars().all())
    has_more = len(rows) > limit
    rows = rows[:limit]
    return Page[InfoSourceOut](
        items=[info_source_to_out(s) for s in rows],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{info_source_id}/fetch-discontinuities",
    response_model=Page[FetchDiscontinuityOut],
    openapi_extra=requires("read"),
)
async def list_info_source_fetch_discontinuities(
    info_source_id: ULIDStr,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    session: AsyncSession = Depends(get_db_session),
) -> Page[FetchDiscontinuityOut]:
    """List the source's fetch discontinuities, newest first (archiver#567).

    Each is an acknowledged change to how the source is fetched: a render flip
    (PATCH /info-sources/{id}/render) or, once archiver#376 is built, a change
    to its resolved user-agent. Either moves the bytes stored for the same URL,
    so the first revision fetched after one may differ because of the change,
    not the page: a revision is "first after" a change when its fetch was issued
    at or after changed_at and its predecessor's before it. Actors are ids only.
    """
    source_id = ULID.from_str(info_source_id)
    if await session.get(InfoSource, source_id) is None:
        raise_envelope(404, "lookup", "InfoSource not found")
    rows = list(
        (
            await session.execute(
                select(FetchDiscontinuityRow)
                .where(FetchDiscontinuityRow.info_source_id == source_id)
                .order_by(
                    FetchDiscontinuityRow.changed_at.desc(),
                    FetchDiscontinuityRow.fetch_discontinuity_id.desc(),
                )
                .offset(offset)
                .limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    return Page[FetchDiscontinuityOut](
        items=[fetch_discontinuity_to_out(r) for r in rows[:limit]],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.get(
    "/{info_source_id}/revisions",
    response_model=Page[SourceVersionOut],
    openapi_extra=requires("read"),
)
async def list_info_source_revisions(
    info_source_id: ULIDStr,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    session: AsyncSession = Depends(get_db_session),
) -> Page[SourceVersionOut]:
    """List the source's saved versions, newest first (archiver#745).

    Ordered by when each version was first captured. **The first isn't always what
    the source serves now**: a page can change back to an older version, so read
    ``current``. ``public_urls`` is where each version was copied to.
    """
    source_id = ULID.from_str(info_source_id)
    if await session.get(InfoSource, source_id) is None:
        raise_envelope(404, "lookup", "InfoSource not found")
    rows = list(
        (
            await session.execute(
                select(SourceRevision)
                .where(SourceRevision.info_source_id == source_id)
                .order_by(
                    SourceRevision.captured_at.desc(), SourceRevision.source_revision_id.desc()
                )
                .offset(offset)
                .limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    has_more = len(rows) > limit
    rows = rows[:limit]
    ids = [r.source_revision_id for r in rows]
    # Over the whole source, not the page: the current version can be on another one.
    current = await latest_revision_for_source(session, source_id)
    files = await load_revision_files(session, ids)
    public_urls = await public_urls_by_revision(session, ids)
    return Page[SourceVersionOut](
        items=[
            source_version_to_out(
                r,
                current=current is not None and r.source_revision_id == current.source_revision_id,
                file=files.get(r.source_revision_id),
                public_urls=public_urls.get(r.source_revision_id, []),
            )
            for r in rows
        ],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.get("/{info_source_id}", response_model=InfoSourceOut, openapi_extra=requires("read"))
async def get_info_source(
    info_source_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> InfoSourceOut:
    """Fetch a single InfoSource by ID."""
    src = await session.get(InfoSource, ULID.from_str(info_source_id))
    if src is None:
        raise_envelope(404, "lookup", "InfoSource not found")
    return info_source_to_out(src)
