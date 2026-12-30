"""InfoItem CRUD + sub-resource assignment endpoints."""

from datetime import UTC, datetime
from typing import Literal, NoReturn

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import Select, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import ApiPrincipal, get_api_principal, get_db_session, get_power_map
from src.api.errors import FieldError, raise_422, raise_envelope
from src.api.schemas.identifier import InfoItemIdentifierIn, InfoItemIdentifierOut
from src.api.schemas.info_item import (
    InfoItemCreate,
    InfoItemOrgPut,
    InfoItemOut,
    InfoItemPrimarySourcePut,
    InfoItemRepFieldsPut,
    InfoItemRepSpecCreate,
    InfoItemRepSpecOut,
    InfoItemRepSpecPublicUrlPatch,
    InfoItemSourceCreate,
    InfoItemSourceOut,
    InfoItemTagsPut,
    InfoItemWatchActivePut,
    InfoItemWatchSpecPut,
)
from src.api.schemas.pagination import Page
from src.api.schemas.replication import InfoItemRepSpecAssignedOut, ReplicateNowOut
from src.api.schemas.types import ULIDStr
from src.api.scopes import requires
from src.api.serializers import (
    info_item_identifier_to_out,
    info_item_rep_spec_to_out,
    info_item_source_to_out,
    info_item_to_out,
    replication_command_to_out,
)
from src.core.logging import get_logger
from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    PmOrganization,
    RepSpec,
)
from src.core.power_map import OrgSnapshot, PowerMapClient, PowerMapUnavailableError
from src.core.power_map.snapshots import (
    OrgUnnamedError,
    apply_org_snapshot,
    load_orgs,
    org_values,
)
from src.core.public_base_url import public_base_url
from src.core.rep_fields_schema.validator import (
    ValidationError,
    linked_org_key_errors,
    validate_rep_fields,
)
from src.core.replication.providers import ProviderUnwritableError
from src.core.services import info_item_identifiers, info_item_lifecycle, info_item_tags
from src.core.services.fetch_discontinuity import Actor
from src.core.services.info_item_identifiers import (
    IdentifierConflictError,
    IdentifierError,
    IdentifierLockedError,
    IdentifierNotFoundError,
    IdentifierTakenError,
    UnknownIdentifierTypeError,
)
from src.core.services.item_status import (
    STATUS_KEYS,
    ItemWatch,
    load_watches,
    source_url_clause,
    status_expr,
    watch_active_clause,
    watch_of,
    watch_select,
)
from src.core.services.registry_announcement import (
    announce_info_item,
    announce_info_item_revoked,
    announce_policy_change,
)
from src.core.services.replication_issuance import (
    ManualIssuanceError,
    issue_for_assignment,
    manual_issuance_refusal,
)
from src.core.services.replication_status import command_view
from src.core.tools.assign_rep_spec import (
    DuplicateAssignmentError,
    RepFieldsIncompleteError,
    RepFieldsUnrenderableError,
    RepSpecInvalidError,
    RepSpecNotFoundError,
    assign_rep_spec,
    check_document_assignable,
    lock_rep_specs,
)
from src.core.tools.assign_rep_spec import (
    InfoItemNotFoundError as AssignInfoItemNotFoundError,
)
from src.core.tools.bind_info_source import (
    ActiveBindingAlreadyExistsError,
    bind_info_source,
)
from src.core.tools.bind_info_source import (
    InfoItemNotFoundError as BindIIS_InfoItemNotFoundError,
)
from src.core.tools.bind_info_source import (
    InfoSourceNotFoundError as BindIIS_InfoSourceNotFoundError,
)
from src.core.tools.create_info_source import (
    CreateInfoSourceError,
    InvalidSourceSpecError,
    InvalidUrlError,
    MixedAlgorithmFamilyError,
    create_info_source,
)
from src.core.tools.deactivate_info_item_source_binding import (
    BindingNotFoundError,
    deactivate_info_item_source_binding,
)
from src.core.tools.link_org import (
    OrgNotFoundError,
    PowerMapNotConfiguredError,
    fetch_linkable_org,
    link_org,
)
from src.core.tools.rep_fields_gate import check_bag_against_spec
from src.core.tools.set_rep_fields import (
    CODE_INCOMPLETE,
    CODE_INVALID,
    CODE_MOVES_DESTINATION,
    CODE_UNRENDERABLE,
    RepFieldsInvalidError,
    RepFieldsMoveError,
    RepFieldsRefusedError,
    set_rep_fields,
)
from src.core.tools.swap_primary_source import (
    InfoItemNotFoundError as SwapInfoItemNotFoundError,
)
from src.core.tools.swap_primary_source import (
    InfoSourceNotFoundError as SwapInfoSourceNotFoundError,
)
from src.core.tools.swap_primary_source import swap_primary_source
from src.core.watch_spec_schema.validator import validate_watch_spec

router = APIRouter(prefix="/info-items", tags=["info-items"])

logger = get_logger(__name__)

LINKED_ORG_KEYS_MESSAGE = "rep_fields carries keys the linked Power Map org supplies"


@router.post("", response_model=InfoItemOut, status_code=201, openapi_extra=requires("create"))
async def create_info_item(
    body: InfoItemCreate,
    session: AsyncSession = Depends(get_db_session),
    power_map: PowerMapClient | None = Depends(get_power_map),
) -> InfoItemOut:
    """Create an InfoItem.

    Optionally accepts ``initial_url`` + ``initial_source_specs`` (atomically creates
    a primary InfoSource binding) and ``initial_rep_spec_assignments`` (creates
    effective-dated RepSpec assignments). All writes are a single transaction; any
    validation or lookup failure rolls back the whole thing.

    With ``initial_url``, emits ``info_item_primary_changed`` on the change bus
    (``old_info_source_id`` is ``null``: a first assignment).

    ``pm_org_id`` links a Power Map org at create (archiver#304), fetched before
    anything is written: Power Map unreachable is a 503 and creates nothing.

    A listed RepSpec whose document fails validation is a 422
    (``code="rep_spec_invalid"``, paths under ``/document``, ``data.rep_spec_id``):
    assigning would freeze it (archiver#334). One whose provider Replicator
    cannot write is a 422 ``provider_unwritable`` at
    ``/initial_rep_spec_assignments/<i>/rep_spec_id`` (archiver#153).

    ``identifiers`` are checked before anything is written (archiver#661): an
    unknown slug (``unknown_identifier_type``), a value off its type's pattern
    (``identifier_value_invalid``) or two values of a one-value type
    (``identifier_conflict``) is a 422 at ``/identifiers/<i>/…``; a value
    another item holds is a 409 ``identifier_taken`` with
    ``data.holder_info_item_id``. ``watch_active`` is written before the
    announcement, so ``false`` reaches Watcher on the item's first frame.
    """
    # --- 0. The bag's shape, assignments or not (archiver#302), and with an
    # org, none of the keys it supplies (archiver#304) ---
    ok, shape_errors = validate_rep_fields(body.rep_fields)
    if not ok:
        raise_422(
            "rep_fields failed schema validation",
            errors=_rep_fields_errors(shape_errors, code=CODE_INVALID),
        )
    if body.pm_org_id is not None and (owned := linked_org_key_errors(body.rep_fields)):
        raise_422(LINKED_ORG_KEYS_MESSAGE, errors=_rep_fields_errors(owned, code=CODE_INVALID))

    # --- 0a. Identifiers, checked before any write (archiver#661) ---
    try:
        resolved_identifiers = await info_item_identifiers.resolve_for_create(
            session, [(i.type_slug, i.value) for i in body.identifiers]
        )
    except IdentifierError as e:
        _raise_identifier_refusal(e)

    # --- 0b. The org, before any lock or write: an HTTP round trip ---
    fetched_org = None
    if body.pm_org_id is not None:
        fetched_org = await _fetch_org_or_raise(power_map, body.pm_org_id)

    # The snapshot goes in before the gate reads it, inside this transaction,
    # and before the RepSpec locks below.
    org_row: PmOrganization | None = None
    if fetched_org is not None:
        try:
            org_row = await apply_org_snapshot(session, fetched_org, now=datetime.now(UTC))
        except OrgUnnamedError as e:
            _raise_org_unnamed(e)
    org_values_for_create = org_values(org_row)

    # --- 1. Look up RepSpecs + validate rep_fields against required_fields ---
    # Locked FOR UPDATE: step 4 below inserts InfoItemRepSpec rows directly
    # rather than going through assign_rep_spec, so without the lock a
    # concurrent update_rep_spec could rewrite a document between this read and
    # our commit — landing an edit on a spec that is being assigned right now
    # (archiver#83 CR). lock_rep_specs sorts IDs to avoid deadlocking against
    # another create naming the same specs in a different order.
    locked_rep_specs = await lock_rep_specs(
        session, [a.rep_spec_id for a in body.initial_rep_spec_assignments]
    )

    rep_spec_rows: list[RepSpec] = []
    for index, assignment in enumerate(body.initial_rep_spec_assignments):
        rep_spec = locked_rep_specs.get(str(assignment.rep_spec_id))
        if rep_spec is None:
            raise_envelope(
                404,
                "lookup",
                f"RepSpec {assignment.rep_spec_id!r} not found",
            )
        # Before the duplicate and bag checks, as assign_rep_spec orders them:
        # no bag can fix a bad document (archiver#334).
        try:
            check_document_assignable(rep_spec)
        except ProviderUnwritableError as e:
            _raise_provider_unwritable(e, path=f"/initial_rep_spec_assignments/{index}/rep_spec_id")
        except RepSpecInvalidError as e:
            _raise_rep_spec_invalid(e)
        # Two active rows for one spec collide on one destination; refused here
        # rather than left to uq_iirs_item_spec_active as a 500 (archiver#301).
        if rep_spec in rep_spec_rows:
            raise_422(
                f"RepSpec {assignment.rep_spec_id!r} is listed more than once",
                kind="domain",
                errors=[
                    FieldError(
                        path=f"/initial_rep_spec_assignments/{index}/rep_spec_id",
                        message="duplicate of an earlier entry",
                        code="duplicate_assignment",
                    )
                ],
                data={"rep_spec_id": str(assignment.rep_spec_id)},
            )
        rep_spec_rows.append(rep_spec)

        # Presence, then renderability: this path inserts InfoItemRepSpec rows
        # directly rather than calling assign_rep_spec, so it asks the same gate
        # (archiver#168 CR #5, #302). Refusing now keeps the fix synchronous:
        # the document freezes on assignment (#83).
        check = check_bag_against_spec(
            body.rep_fields, rep_spec.document or {}, org=org_values_for_create
        )
        if check.missing:
            raise_422(
                f"rep_fields does not satisfy RepSpec {assignment.rep_spec_id!r}",
                kind="domain",
                errors=[
                    FieldError(
                        path=e.get("path", ""),
                        message=e.get("message", "missing"),
                        code=CODE_INCOMPLETE,
                    )
                    for e in check.missing
                ],
                data={"rep_spec_id": str(assignment.rep_spec_id)},
            )
        if check.unrenderable is not None:
            raise_422(
                f"rep_fields cannot render RepSpec {assignment.rep_spec_id!r} path_template",
                kind="domain",
                errors=[
                    FieldError(
                        path="/rep_fields", message=check.unrenderable, code=CODE_UNRENDERABLE
                    )
                ],
                data={"rep_spec_id": str(assignment.rep_spec_id)},
            )

    # --- 2. Create InfoSource (if requested) BEFORE inserting the InfoItem ---
    info_source: InfoSource | None = None
    if body.initial_url is not None:
        specs = body.initial_source_specs or []
        try:
            info_source = await create_info_source(
                session, url=body.initial_url, source_specs=specs
            )
        except InvalidUrlError as e:
            raise_422("invalid url", kind="domain", source_exc=e)
        except InvalidSourceSpecError as e:
            raise_422("invalid source_spec", kind="schema", errors=e.errors, source_exc=e)
        except MixedAlgorithmFamilyError as e:
            raise_422("mixed algorithm families in source_specs", kind="domain", source_exc=e)
        except CreateInfoSourceError as e:
            raise_422(str(e), kind="domain", source_exc=e)

    # --- 3. Insert InfoItem + binding ---
    item = InfoItem(
        name=body.name,
        description=body.description,
        owner=body.owner,
        rep_fields=body.rep_fields,
        pm_org_id=org_row.pm_org_id if org_row is not None else None,
        # Before the announcement below, so an unwatched item's first frame says
        # active=false: Watcher reads a create's null as active (archiver#661).
        watch_active=body.watch_active,
    )
    session.add(item)
    await session.flush()  # populate item.info_item_id

    try:
        new_identifiers = await info_item_identifiers.attach_for_create(
            session, item.info_item_id, resolved_identifiers
        )
    except IdentifierError as e:
        _raise_identifier_refusal(e)

    new_sources: list[tuple[InfoItemSource, str]] = []
    if info_source is not None:
        # Both rows were flushed above, so the tool's refusals cannot fire here.
        binding = await bind_info_source(
            session,
            info_item_id=item.info_item_id,
            info_source_id=info_source.info_source_id,
        )
        new_sources.append((binding, info_source.url))

    # --- 4. Insert InfoItemRepSpec rows ---
    new_rep_specs: list[InfoItemRepSpec] = []
    for assignment, rep_spec in zip(body.initial_rep_spec_assignments, rep_spec_rows):
        activated_at = assignment.activated_at or datetime.now(UTC)
        airs = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=rep_spec.rep_spec_id,
            activated_at=activated_at,
        )
        session.add(airs)
        new_rep_specs.append(airs)

    await session.flush()
    # In the same transaction as the create: a bound item announces live; a
    # bare one is skipped by the service (never announced, nothing to revoke).
    await announce_info_item(session, item.info_item_id)
    await session.commit()
    await session.refresh(item)

    return info_item_to_out(
        item,
        sources=new_sources,
        rep_specs=new_rep_specs,
        base_url=public_base_url(),
        org=org_row,
        identifiers=new_identifiers,
        watch=await _watch_of(session, item),
    )


@router.get("", response_model=Page[InfoItemOut], openapi_extra=requires("read"))
async def list_info_items(
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=2**63 - 1),
    archived: bool | None = Query(
        default=None,
        description=(
            "When true, return only archived items; when false, only unarchived. "
            "Omitted returns both (archiver#361)."
        ),
    ),
    identifier_type: str | None = Query(
        default=None,
        min_length=1,
        description=(
            "With identifier_value: only items holding that identifier (archiver#661), "
            "a slug from GET /identifier-types. An unknown slug is a 422."
        ),
    ),
    identifier_value: str | None = Query(
        default=None,
        min_length=1,
        description=(
            "With identifier_type: the value, matched exactly (no trimming or case-folding)."
        ),
    ),
    url: str | None = Query(
        default=None,
        min_length=1,
        description=(
            "Only items whose current source has this address (archiver#745), as given or in "
            "the form Archiver stores: lowercase host, no fragment, single slashes. One with "
            "no scheme or host is a 422."
        ),
    ),
    domain_name: str | None = Query(
        default=None,
        min_length=1,
        description=(
            "Only items whose current source is on this host (archiver#745), in any case. "
            "The exact host: `www.` is a different one."
        ),
    ),
    watch_active: bool | None = Query(
        default=None,
        description=(
            "When false, only items switched off; when true, all the others (archiver#745), "
            "including one whose `watch_active` is null, which Watcher checks. It is what was "
            "asked for: an archived item, or one on a suspended host, keeps its own. Use "
            "`status` for how it is going."
        ),
    ),
    status: Literal[STATUS_KEYS] | None = Query(
        default=None,
        description="Only items whose `watch.status` is this (archiver#745).",
    ),
    session: AsyncSession = Depends(get_db_session),
) -> Page[InfoItemOut]:
    """List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    ``url`` and ``domain_name`` read each item's active source, and every filter
    combines with the others: the pages on one site that are failing are
    ``?domain_name=…&status=unhealthy`` (archiver#745).
    """
    stmt = watch_select()
    if (identifier_type is None) != (identifier_value is None):
        missing = "identifier_value" if identifier_value is None else "identifier_type"
        raise_422(
            "identifier_type and identifier_value go together",
            errors=[FieldError(path=f"/{missing}", message="required with the other")],
        )
    if identifier_type is not None and identifier_value is not None:
        try:
            id_type = await info_item_identifiers.type_by_slug(session, identifier_type)
        except UnknownIdentifierTypeError as e:
            raise_422(
                str(e),
                errors=[FieldError(path="/identifier_type", message=str(e), code=e.code)],
                source_exc=e,
            )
        stmt = stmt.where(info_item_identifiers.held_by_clause(id_type, identifier_value))
    if archived is True:
        stmt = stmt.where(InfoItem.archived_at.is_not(None))
    elif archived is False:
        stmt = stmt.where(InfoItem.archived_at.is_(None))
    if url is not None:
        try:
            stmt = stmt.where(source_url_clause(url))
        except ValueError as e:
            raise_422(
                "invalid url",
                errors=[FieldError(path="/url", message=str(e), code="invalid_url")],
                source_exc=e,
            )
    if domain_name is not None:
        stmt = stmt.where(InfoSource.domain_name == domain_name.lower())
    if watch_active is not None:
        stmt = stmt.where(watch_active_clause(watch_active))
    if status is not None:
        stmt = stmt.where(status_expr() == status)
    stmt = stmt.order_by(InfoItem.created_at, InfoItem.info_item_id).offset(offset).limit(limit + 1)
    listed = list((await session.execute(stmt)).all())
    has_more = len(listed) > limit
    listed = listed[:limit]
    rows = [row.InfoItem for row in listed]

    item_ids = [r.info_item_id for r in rows]

    sources_by_item: dict = {}
    for s, source_url in await session.execute(
        _bindings_with_url().where(
            InfoItemSource.info_item_id.in_(item_ids),
            InfoItemSource.deactivated_at.is_(None),
        )
    ):
        sources_by_item.setdefault(s.info_item_id, []).append((s, source_url))

    rep_specs_rows = (
        (
            await session.execute(
                select(InfoItemRepSpec).where(
                    InfoItemRepSpec.info_item_id.in_(item_ids),
                    InfoItemRepSpec.deactivated_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    rep_specs_by_item: dict = {}
    for r in rep_specs_rows:
        rep_specs_by_item.setdefault(r.info_item_id, []).append(r)

    orgs = await load_orgs(session, rows)
    identifiers = await info_item_identifiers.identifiers_for(session, item_ids)

    return Page[InfoItemOut](
        items=[
            info_item_to_out(
                item,
                sources=sources_by_item.get(item.info_item_id, []),
                rep_specs=rep_specs_by_item.get(item.info_item_id, []),
                base_url=public_base_url(),
                org=orgs.get(item.pm_org_id) if item.pm_org_id else None,
                identifiers=identifiers.get(item.info_item_id, []),
                watch=watch_of(row),
            )
            for row, item in zip(listed, rows)
        ],
        has_more=has_more,
        limit=limit,
        offset=offset,
    )


@router.get("/{info_item_id}", response_model=InfoItemOut, openapi_extra=requires("read"))
async def get_info_item(
    info_item_id: ULIDStr,
    include_deactivated: bool = Query(
        default=False,
        description=(
            "When true, include deactivated bindings (previous primaries and other "
            "deactivated sources) in info_item_sources. When false (default), only "
            "active bindings are returned."
        ),
    ),
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Fetch a single InfoItem by ID, including sources and active rep_spec assignments.

    Pass ``include_deactivated=true`` to also include previous primaries and other
    deactivated source bindings in ``info_item_sources``, one per tenure, oldest first.
    """
    result = await session.execute(watch_select().where(InfoItem.info_item_id == info_item_id))
    row = result.one_or_none()
    if row is None:
        raise_envelope(404, "lookup", "InfoItem not found")
    item = row.InfoItem
    # Oldest tenure first: ``id`` is minted at creation (archiver#392).
    sources_q = (
        _bindings_with_url()
        .where(InfoItemSource.info_item_id == item.info_item_id)
        .order_by(InfoItemSource.id)
    )
    if not include_deactivated:
        sources_q = sources_q.where(InfoItemSource.deactivated_at.is_(None))
    sources = (await session.execute(sources_q)).tuples().all()
    rep_specs = list(
        (
            await session.execute(
                select(InfoItemRepSpec).where(
                    InfoItemRepSpec.info_item_id == item.info_item_id,
                    InfoItemRepSpec.deactivated_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    return info_item_to_out(
        item,
        sources=sources,
        rep_specs=rep_specs,
        base_url=public_base_url(),
        org=await _org_row(session, item),
        identifiers=await _identifiers_of(session, item),
        watch=watch_of(row),
    )


# ---------------------------------------------------------------------------
# Sub-resource assignment endpoints
# ---------------------------------------------------------------------------


@router.post(
    "/{info_item_id}/info-sources",
    response_model=InfoItemSourceOut,
    status_code=201,
    openapi_extra=requires("create"),
)
async def add_info_source(
    info_item_id: ULIDStr,
    body: InfoItemSourceCreate,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemSourceOut:
    """Bind an existing InfoSource to an InfoItem that has no active primary.

    At most one active binding per InfoItem. If one already exists, returns 409 with
    ``data.existing_info_source_id``. To replace a primary, use
    ``PUT /info-items/{id}/primary-source``: DELETE then POST is **not** a swap.
    It is two announcements, revoked then live, and the consumer destroys and
    recreates its row in between.

    Emits ``info_item_primary_changed`` on the change bus
    (``old_info_source_id`` is ``null`` on first assignment).
    """
    try:
        item_ulid = ULID.from_str(info_item_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "info_item_id is not a valid ULID",
            errors=[
                FieldError(path="/info_item_id", message="not a valid ULID", code="invalid_ulid")
            ],
            source_exc=e,
        )

    try:
        source_ulid = ULID.from_str(body.info_source_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "info_source_id is not a valid ULID",
            errors=[
                FieldError(path="/info_source_id", message="not a valid ULID", code="invalid_ulid")
            ],
            source_exc=e,
        )

    try:
        binding = await bind_info_source(
            session,
            info_item_id=item_ulid,
            info_source_id=source_ulid,
        )
    except BindIIS_InfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except BindIIS_InfoSourceNotFoundError as e:
        raise_envelope(404, "lookup", "InfoSource not found", source_exc=e)
    except ActiveBindingAlreadyExistsError as e:
        raise_envelope(
            409,
            "conflict",
            "an active binding already exists for this InfoItem; "
            "deactivate it first via "
            "DELETE /api/v1/info-items/{info_item_id}/info-sources/{info_source_id}, "
            "then re-POST",
            data={"existing_info_source_id": str(e.existing_info_source_id)},
            source_exc=e,
        )

    await announce_info_item(session, item_ulid)
    await session.commit()

    return await _binding_out(session, binding)


@router.delete(
    "/{info_item_id}/info-sources/{info_source_id}",
    status_code=200,
    response_model=InfoItemSourceOut,
    openapi_extra=requires("create"),
)
async def deactivate_info_source_binding(
    info_item_id: ULIDStr,
    info_source_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemSourceOut:
    """Deactivate an InfoItemSource binding (sets ``deactivated_at``).

    Retires the primary and leaves the item with none: it announces revoked.
    To replace a primary, use ``PUT /info-items/{id}/primary-source``; this
    followed by a POST is two flows, not a swap.
    Returns the deactivated binding row. 404 when no active binding exists.
    """
    try:
        item_ulid = ULID.from_str(info_item_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "info_item_id is not a valid ULID",
            errors=[
                FieldError(path="/info_item_id", message="not a valid ULID", code="invalid_ulid")
            ],
            source_exc=e,
        )

    try:
        source_ulid = ULID.from_str(info_source_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "info_source_id is not a valid ULID",
            errors=[
                FieldError(path="/info_source_id", message="not a valid ULID", code="invalid_ulid")
            ],
            source_exc=e,
        )

    try:
        binding = await deactivate_info_item_source_binding(
            session, info_item_id=item_ulid, info_source_id=source_ulid
        )
    except BindingNotFoundError as e:
        raise_envelope(404, "lookup", "Active binding not found", source_exc=e)

    # Announces revoked: the item now has no active primary, and silence would
    # leave the consumer fetching the retired URL until the next mutation.
    await announce_info_item(session, item_ulid)
    await session.commit()
    return await _binding_out(session, binding)


@router.put(
    "/{info_item_id}/primary-source",
    response_model=InfoItemSourceOut,
    responses={201: {"model": InfoItemSourceOut, "description": "First assignment"}},
    openapi_extra=requires("create"),
)
async def put_primary_source(
    info_item_id: ULIDStr,
    body: InfoItemPrimarySourcePut,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemSourceOut:
    """Replace an InfoItem's primary InfoSource in one transaction (archiver#45).

    Deactivates the current primary, binds the new one, emits
    ``info_item_primary_changed`` and announces **once**, with the final state.
    This is the swap; ``DELETE …/info-sources/{id}`` then ``POST …/info-sources``
    is not one, because it announces revoked and then live.

    A source that was an earlier primary of this item starts a new tenure: a
    new binding row with its own ``id``; the earlier tenure keeps its
    ``created_at`` and ``deactivated_at`` (archiver#392).

    - **201**: the item had no active primary.
    - **200**: the primary was replaced, or was already this source (nothing
      written, nothing announced).
    - **404**: no such InfoItem or InfoSource.
    """
    try:
        result = await swap_primary_source(
            session,
            info_item_id=ULID.from_str(info_item_id),
            info_source_id=ULID.from_str(body.info_source_id),
        )
    except SwapInfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except SwapInfoSourceNotFoundError as e:
        raise_envelope(404, "lookup", "InfoSource not found", source_exc=e)

    if result.changed:
        await session.commit()
    if result.previous_info_source_id is None:
        response.status_code = 201
    return await _binding_out(session, result.binding)


@router.post(
    "/{info_item_id}/rep-spec-assignments",
    response_model=InfoItemRepSpecAssignedOut,
    status_code=201,
    openapi_extra=requires("create"),
)
async def add_rep_spec_assignment(
    info_item_id: ULIDStr,
    body: InfoItemRepSpecCreate,
    principal: ApiPrincipal = Depends(get_api_principal),
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemRepSpecAssignedOut:
    """Assign a RepSpec to an InfoItem with effective dating.

    Validates that the InfoItem exists, the RepSpec exists, its document
    passes RepSpec validation, it is not already actively assigned to the item,
    and the InfoItem's rep_fields satisfies the RepSpec's required_fields and
    renders its path_template. Returns 201 on success.

    **Assigning alone copies nothing until the next version.** ``replicate_now`` also
    copies the current one (archiver#748), a permanent public write. The assignment
    stands whatever becomes of that copy, so this is still a 201: the response's
    ``replicate_now`` says ``requested`` or ``refused``, and why.

    Error responses:
    - 404: InfoItem or RepSpec not found
    - 409: the RepSpec is already actively assigned to this InfoItem
      (``data.existing_assignment_id``)
    - 422: Replicator has no writer for the RepSpec's provider
      (``code="provider_unwritable"``, path ``/rep_spec_id``; archiver#153);
      the RepSpec's document fails validation (``code="rep_spec_invalid"``,
      one error per problem, paths under ``/document``; assignment would freeze
      it), rep_fields incomplete (``code="rep_fields_incomplete"``, one error per
      missing field) or unrenderable (``code="rep_fields_unrenderable"``, path
      ``/rep_fields``)
    """
    try:
        item_ulid = ULID.from_str(info_item_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "info_item_id is not a valid ULID",
            errors=[
                FieldError(
                    path="/info_item_id",
                    message="not a valid ULID",
                    code="invalid_ulid",
                )
            ],
            source_exc=e,
        )

    try:
        spec_ulid = ULID.from_str(body.rep_spec_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "rep_spec_id is not a valid ULID",
            errors=[
                FieldError(
                    path="/rep_spec_id",
                    message="not a valid ULID",
                    code="invalid_ulid",
                )
            ],
            source_exc=e,
        )

    try:
        assignment = await assign_rep_spec(
            session,
            info_item_id=item_ulid,
            rep_spec_id=spec_ulid,
            activated_at=body.activated_at,
        )
    except AssignInfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except RepSpecNotFoundError as e:
        raise_envelope(404, "lookup", "RepSpec not found", source_exc=e)
    except ProviderUnwritableError as e:
        _raise_provider_unwritable(e, path="/rep_spec_id")
    except RepSpecInvalidError as e:
        _raise_rep_spec_invalid(e)
    except RepFieldsIncompleteError as e:
        raise_422(
            "rep_fields incomplete",
            kind="domain",
            errors=[
                FieldError(
                    path=m.get("path", ""),
                    message=m.get("message", "missing"),
                    code="rep_fields_incomplete",
                )
                for m in e.missing
            ],
            source_exc=e,
        )
    except RepFieldsUnrenderableError as e:
        raise_422(
            "rep_fields cannot render this RepSpec's path_template",
            kind="domain",
            errors=[
                FieldError(path="/rep_fields", message=e.reason, code="rep_fields_unrenderable")
            ],
            data={"rep_spec_id": str(spec_ulid)},
            source_exc=e,
        )
    except DuplicateAssignmentError as e:
        raise_envelope(
            409,
            "conflict",
            "this RepSpec is already actively assigned to this InfoItem; "
            "deactivate that assignment first via "
            "DELETE /api/v1/info-items/{info_item_id}/rep-spec-assignments/{assignment_id}",
            data={"existing_assignment_id": str(e.existing_assignment_id)},
            source_exc=e,
        )

    copy = await _replicate_now(session, assignment, principal) if body.replicate_now else None
    await session.commit()
    return InfoItemRepSpecAssignedOut(
        **info_item_rep_spec_to_out(assignment).model_dump(), replicate_now=copy
    )


async def _replicate_now(
    session: AsyncSession, assignment: InfoItemRepSpec, principal: ApiPrincipal
) -> ReplicateNowOut:
    """Copy the current version for a new assignment, in the assign's transaction.

    No existing command can answer: the assignment is this transaction's own.
    """
    try:
        outcome = await issue_for_assignment(
            session, assignment, actor=Actor.api(principal.user_id, principal.key_id)
        )
    except ManualIssuanceError as e:
        code, message = manual_issuance_refusal(e)
        return ReplicateNowOut(outcome="refused", code=code, message=message, command=None)
    code, message = outcome.refusal or (None, None)
    await session.flush()
    view = await command_view(session, assignment.id, command_id=outcome.command.command_id)
    return ReplicateNowOut(
        outcome="requested" if outcome.refusal is None else "refused",
        code=code,
        message=message,
        command=replication_command_to_out(view),
    )


@router.delete(
    "/{info_item_id}/rep-spec-assignments/{assignment_id}",
    status_code=204,
    openapi_extra=requires("create"),
)
async def deactivate_rep_spec_assignment(
    info_item_id: ULIDStr,
    assignment_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Deactivate a RepSpec assignment by setting ``deactivated_at = now()``.

    Returns 204 on success. Returns 404 if the assignment doesn't exist or
    does not belong to the given InfoItem.
    """
    try:
        assign_ulid = ULID.from_str(assignment_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "assignment_id is not a valid ULID",
            errors=[
                FieldError(
                    path="/assignment_id",
                    message="not a valid ULID",
                    code="invalid_ulid",
                )
            ],
            source_exc=e,
        )

    assignment = await session.get(InfoItemRepSpec, assign_ulid)
    if assignment is None or str(assignment.info_item_id) != info_item_id:
        raise_envelope(404, "lookup", "Assignment not found")

    assignment.deactivated_at = datetime.now(UTC)
    await session.flush()
    await session.commit()


@router.patch(
    "/{info_item_id}/rep-spec-assignments/{assignment_id}",
    response_model=InfoItemRepSpecOut,
    openapi_extra=requires("create"),
)
async def patch_rep_spec_assignment_public_url(
    info_item_id: ULIDStr,
    assignment_id: ULIDStr,
    body: InfoItemRepSpecPublicUrlPatch,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemRepSpecOut:
    """Write a provider-native public URL back to a RepSpec assignment.

    The manual write-back, for an operator or an external ``archiver-client``
    caller. No cohort service calls it (#513): a replication's ``public_url``
    is written by Archiver itself from ``content.artifacts`` (archiver#170).
    Works on both active and deactivated rows (history preservation). Returns
    404 if the assignment doesn't exist or doesn't belong to the given InfoItem.
    """
    try:
        assign_ulid = ULID.from_str(assignment_id)
    except ValueError as e:
        raise_envelope(
            422,
            "domain",
            "assignment_id is not a valid ULID",
            errors=[
                FieldError(
                    path="/assignment_id",
                    message="not a valid ULID",
                    code="invalid_ulid",
                )
            ],
            source_exc=e,
        )

    assignment = await session.get(InfoItemRepSpec, assign_ulid)
    if assignment is None or str(assignment.info_item_id) != info_item_id:
        raise_envelope(404, "lookup", "rep_spec_assignment not found for this info_item")

    assignment.public_url = body.public_url
    await session.flush()
    await session.commit()
    await session.refresh(assignment)
    return info_item_rep_spec_to_out(assignment)


async def _item_out_with_active_relations(session: AsyncSession, item: InfoItem) -> InfoItemOut:
    """Serialise an InfoItem with its active bindings and assignments.

    Shared by every route that answers with a whole InfoItem after mutating one
    field, so the three response bodies cannot drift apart.
    """
    sources = (
        (
            await session.execute(
                _bindings_with_url().where(
                    InfoItemSource.info_item_id == item.info_item_id,
                    InfoItemSource.deactivated_at.is_(None),
                )
            )
        )
        .tuples()
        .all()
    )
    rep_specs = list(
        (
            await session.execute(
                select(InfoItemRepSpec).where(
                    InfoItemRepSpec.info_item_id == item.info_item_id,
                    InfoItemRepSpec.deactivated_at.is_(None),
                )
            )
        )
        .scalars()
        .all()
    )
    return info_item_to_out(
        item,
        sources=sources,
        rep_specs=rep_specs,
        base_url=public_base_url(),
        org=await _org_row(session, item),
        identifiers=await _identifiers_of(session, item),
        watch=await _watch_of(session, item),
    )


def _bindings_with_url() -> Select[tuple[InfoItemSource, str]]:
    """Each binding with its InfoSource's address, as ``info_item_to_out`` takes them."""
    return select(InfoItemSource, InfoSource.url).join(
        InfoSource, InfoSource.info_source_id == InfoItemSource.info_source_id
    )


async def _binding_out(session: AsyncSession, binding: InfoItemSource) -> InfoItemSourceOut:
    """One binding, for a route that answers with only that."""
    source = await session.get_one(InfoSource, binding.info_source_id)
    return info_item_source_to_out(binding, source.url)


async def _watch_of(session: AsyncSession, item: InfoItem) -> ItemWatch:
    """The item's Status and what it is read from (archiver#745), as stored now."""
    return (await load_watches(session, [item.info_item_id]))[item.info_item_id]


async def _org_row(session: AsyncSession, item: InfoItem) -> PmOrganization | None:
    """The item's ``pm_organizations`` row, or ``None`` when unlinked."""
    if item.pm_org_id is None:
        return None
    return await session.get(PmOrganization, item.pm_org_id)


async def _identifiers_of(
    session: AsyncSession, item: InfoItem
) -> list[info_item_identifiers.IdentifierRow]:
    """The item's identifiers, by slug then value (archiver#661)."""
    found = await info_item_identifiers.identifiers_for(session, [item.info_item_id])
    return found.get(item.info_item_id, [])


def _raise_identifier_refusal(e: IdentifierError) -> NoReturn:
    """Answer an identifier refusal with Power Map's code (archiver#661).

    A refusal the request itself carries (an unknown slug, a value off the
    pattern, two values of a one-value type in one create) is a 422; one that
    depends on what is stored (another holder, a held value, an immutable
    type) is a 409. ``e.index`` places a create's entry at ``/identifiers/<i>``.
    """
    base = "" if e.index is None else f"/identifiers/{e.index}"
    if isinstance(e, UnknownIdentifierTypeError):
        path, status = f"{base}/type_slug", 422
    elif isinstance(e, info_item_identifiers.IdentifierValueInvalidError):
        path, status = f"{base}/value", 422
    elif isinstance(e, IdentifierConflictError) and e.index is not None:
        path, status = base, 422
    elif isinstance(e, IdentifierLockedError):
        path, status = "/identifier_id", 409
    else:
        path, status = base or "/value", 409
    data: dict[str, str] = {"type_slug": e.slug}
    if isinstance(e, IdentifierTakenError):
        data["holder_info_item_id"] = str(e.holder)
    if isinstance(e, IdentifierConflictError):
        data["existing_value"] = e.existing_value
    raise_envelope(
        status,
        "schema" if status == 422 else "conflict",
        str(e),
        errors=[FieldError(path=path, message=str(e), code=e.code)],
        data=data,
        source_exc=e,
    )


async def _resolve_or_404(session: AsyncSession, info_item_id: str) -> InfoItem:
    result = await session.execute(select(InfoItem).where(InfoItem.info_item_id == info_item_id))
    item = result.scalar_one_or_none()
    if item is None:
        raise_envelope(404, "lookup", "InfoItem not found")
    return item


@router.post(
    "/{info_item_id}/identifiers",
    response_model=InfoItemIdentifierOut,
    status_code=201,
    responses={200: {"model": InfoItemIdentifierOut, "description": "Already held"}},
    openapi_extra=requires("create"),
)
async def add_identifier(
    info_item_id: ULIDStr,
    body: InfoItemIdentifierIn,
    response: Response,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemIdentifierOut:
    """Attach one identifier to an InfoItem (archiver#661).

    - **201**: attached.
    - **200**: the item already holds this exact (type, value); nothing is
      written, so a re-run is harmless.
    - **404**: no such InfoItem.
    - **409** ``identifier_taken``: a one-item type's value another item holds
      (``data.holder_info_item_id``). ``identifier_conflict``: a one-value type,
      and the item holds a different value (``data.existing_value``).
    - **422** ``unknown_identifier_type`` (path ``/type_slug``) or
      ``identifier_value_invalid`` (path ``/value``).

    Announces nothing: identifiers ride no bus stream.
    """
    try:
        row, created = await info_item_identifiers.add_identifier(
            session, ULID.from_str(info_item_id), body.type_slug, body.value
        )
    except info_item_identifiers.InfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except IdentifierError as e:
        _raise_identifier_refusal(e)
    if created:
        await session.commit()
    else:
        response.status_code = 200
    return info_item_identifier_to_out(row)


@router.delete(
    "/{info_item_id}/identifiers/{identifier_id}",
    status_code=204,
    openapi_extra=requires("create"),
)
async def remove_identifier(
    info_item_id: ULIDStr,
    identifier_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Remove one of an InfoItem's identifiers (archiver#661).

    - **204**: removed.
    - **404**: no such InfoItem, or it holds no identifier with this id.
    - **409** ``identifier_locked``: the type is immutable (``co_ulid`` is):
      a value, once set, is never removed. Deleting the item frees it.
    """
    try:
        await info_item_identifiers.remove_identifier(
            session, ULID.from_str(info_item_id), ULID.from_str(identifier_id)
        )
    except info_item_identifiers.InfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except IdentifierNotFoundError as e:
        raise_envelope(404, "lookup", "Identifier not found on this InfoItem", source_exc=e)
    except IdentifierLockedError as e:
        _raise_identifier_refusal(e)
    await session.commit()


@router.delete("/{info_item_id}", status_code=204, openapi_extra=requires("admin"))
async def delete_info_item(
    info_item_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> None:
    """Delete an InfoItem. The registry's only exit for one (archiver#141).

    Exists so that leaving the registry has a **transactional home**.
    ``revoked: true`` is the announced form of "gone from the registry", and it
    must be written to ``changes_outbox`` in the same transaction as the deletion.
    Raw SQL cannot do that: a psql ``DELETE`` skips the tombstone, and every
    consumer keeps the key forever. The periodic full republish does **not**
    repair it — ``revoked`` is an explicit tombstone precisely because
    absence-from-a-full-set is not the delete signal here.

    The alternative considered was declaring InfoItems undeletable and saying so
    in ``docs/SCHEMA.md``. Rejected: it does not stop anyone reaching for psql,
    and the failure it leaves behind is silent and permanent.

    **Cascade scope.** The item's bindings, rep-spec assignments and identifiers
    go with it - all three FKs are ``ondelete="CASCADE"``, so a deleted item's
    ``co_ulid`` is free for a re-registration (archiver#661). The InfoSource and
    its SourceRevisions do not: an InfoSource can be the active primary for several InfoItems, and
    ``source_revisions`` keys on ``info_source_id``, so its ``RESTRICT`` never
    sees an item delete.

    404 on an already-deleted item rather than a silent 204 — an operator who
    deletes the wrong ULID twice should learn the second call did nothing.

    **The tombstone is consumed.** Watcher deletes the WatchedItem on
    ``revoked: true`` and records the generation, so a stale live announcement
    cannot resurrect it (watcher ``docs/REGISTRY.md``). Nothing is left to remove
    in Watcher by hand, and its own DELETE 409s on a reconciled item anyway
    (archiver#372).
    """
    item = await _resolve_or_404(session, info_item_id)
    # Tombstone BEFORE the delete: the generation bump needs the row, and the
    # RevokedInfoItem record is what the snapshot republishes once it is gone.
    await announce_info_item_revoked(session, item)
    await session.delete(item)
    await session.commit()


@router.put(
    "/{info_item_id}/watch-spec",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def put_watch_spec(
    info_item_id: ULIDStr,
    body: InfoItemWatchSpecPut,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Replace an InfoItem's cadence policy.

    A whole-document PUT rather than a general InfoItem PATCH: the document is
    validated as a unit, and omitting ``interval`` is the only way to express
    "inherit" — the host's default cadence, else Watcher's own (archiver#364) —
    and a merge would make that state unreachable once an interval had been set.
    The stored document is the item's own intent; ``info.registry`` announces
    the resolved interval.

    Cadence only. Whether the item is watched is ``PUT /watch-active``, which keeps
    this body to one absence rule and keeps that switch from becoming a
    read-modify-write of a document the operator did not mean to touch.

    The stored document is left untouched when validation fails — including for
    a pre-rework client that still nests ``active``, which the schema rejects
    rather than silently dropping.

    On an item that cannot announce live (no active binding, or a spec-less
    source) the document is stored and **nothing is announced** (archiver#167):
    policy cannot change announceability, so the key's announced state is
    unchanged, and the first live announcement after a bind carries it.
    """
    item = await _resolve_or_404(session, info_item_id)

    ok, errors = validate_watch_spec(body.document)
    if not ok:
        raise_422(
            "watch_spec failed schema validation",
            errors=[FieldError(path=e["path"], message=e["message"]) for e in errors],
        )

    item.watch_spec = body.document
    await session.flush()
    await announce_policy_change(session, item.info_item_id)
    await session.commit()
    await session.refresh(item)
    return await _item_out_with_active_relations(session, item)


@router.put(
    "/{info_item_id}/watch-active",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def put_watch_active(
    info_item_id: ULIDStr,
    body: InfoItemWatchActivePut,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Watch an InfoItem, or stop watching it.

    Its own route rather than a field on the WatchSpec body: ``active`` is not
    policy (a document shared across items could not carry it per item), and a
    single boolean keeps the switch from requiring a round-trip through the
    cadence document.

    Idempotent. ``active`` is required — the column's NULL means "the registry
    has no opinion yet", which only the absence of any write can express.

    Announces like ``PUT /watch-spec``: stored always, announced only while the
    item can announce live (archiver#167).
    """
    item = await _resolve_or_404(session, info_item_id)

    item.watch_active = body.active
    await session.flush()
    await announce_policy_change(session, item.info_item_id)
    await session.commit()
    await session.refresh(item)
    return await _item_out_with_active_relations(session, item)


@router.put(
    "/{info_item_id}/tags",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def put_tags(
    info_item_id: ULIDStr,
    body: InfoItemTagsPut,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Replace an InfoItem's tags (archiver#362).

    The whole set, so ``[]`` clears it and two writers race to last-writer-wins,
    by design; the dashboard's add and remove lock instead. A tag breaking the
    rule (``info_item_tags.normalize_tags``) is a 422 naming each by its path,
    and nothing is stored. Allowed on an archived item: archive is watch-only.
    Announces nothing - tags never go on the bus.
    """
    try:
        item = await info_item_tags.set_tags(session, ULID.from_str(info_item_id), body.tags)
    except info_item_tags.TagError as e:
        raise_422(
            "tags failed validation",
            errors=[
                FieldError(
                    path="/tags" if p.index is None else f"/tags/{p.index}", message=p.message
                )
                for p in e.problems
            ],
            source_exc=e,
        )
    except info_item_tags.InfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    await session.commit()
    await session.refresh(item)
    return await _item_out_with_active_relations(session, item)


@router.post(
    "/{info_item_id}/archive",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def archive_info_item(
    info_item_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Archive an InfoItem's watch (archiver#361); it announces ``active=false``.

    Watch-only: the item stays listed and editable, and keeps its own
    ``watch_active``, which restore returns it to. Idempotent - an archived item
    keeps its first ``archived_at`` and announces nothing. Announced only while
    the item can announce live (archiver#167). Delete does not require it.
    """
    return await _lifecycle(session, info_item_id, archive=True)


@router.post(
    "/{info_item_id}/restore",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def restore_info_item(
    info_item_id: ULIDStr,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Clear an InfoItem's archive (archiver#361); it announces its own ``watch_active``.

    An unwatched item stays unwatched; a watched one resumes, unless its host is
    suspended. Restoring an item that is not archived does nothing.
    """
    return await _lifecycle(session, info_item_id, archive=False)


async def _lifecycle(session: AsyncSession, info_item_id: str, *, archive: bool) -> InfoItemOut:
    """Archive or restore through the one service, then answer with the item."""
    action = (
        info_item_lifecycle.archive_info_item if archive else info_item_lifecycle.restore_info_item
    )
    item = await action(session, ULID.from_str(info_item_id))
    if item is None:
        raise_envelope(404, "lookup", "InfoItem not found")
    await session.commit()
    await session.refresh(item)
    return await _item_out_with_active_relations(session, item)


@router.put(
    "/{info_item_id}/rep-fields",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def put_rep_fields(
    info_item_id: ULIDStr,
    body: InfoItemRepFieldsPut,
    session: AsyncSession = Depends(get_db_session),
) -> InfoItemOut:
    """Replace an InfoItem's rep_fields bag (archiver#302).

    The only route that changes a bag after create. A whole-bag PUT like
    ``/watch-spec``: the bag is judged as a unit against every active
    assignment, which a merge would make a read-modify-write of state the
    caller never saw.

    Refusals leave the stored bag untouched:

    - **422** ``rep_fields_invalid``: not Rep Fields v1.
    - **422** ``rep_fields_incomplete`` / ``rep_fields_unrenderable``: the bag
      would break an active assignment. ``data.refusals`` names every one.
    - **409** ``rep_fields_moves_destination``: valid, but an active
      assignment would render somewhere else from now on. ``data.moves``
      carries each path before and after; resend with
      ``allow_destination_change: true`` to store it anyway.

    Nothing is announced: ``rep_fields`` rides no bus stream.
    """
    try:
        item = await set_rep_fields(
            session,
            info_item_id=ULID.from_str(info_item_id),
            rep_fields=body.rep_fields,
            allow_destination_change=body.allow_destination_change,
        )
    except AssignInfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except RepFieldsInvalidError as e:
        raise_422(
            LINKED_ORG_KEYS_MESSAGE if e.linked_org else "rep_fields failed schema validation",
            errors=_rep_fields_errors(e.errors, code=CODE_INVALID),
            source_exc=e,
        )
    except RepFieldsRefusedError as e:
        _raise_refused(e)
    except RepFieldsMoveError as e:
        _raise_moves(e)

    await session.commit()
    await session.refresh(item)
    return await _item_out_with_active_relations(session, item)


@router.put(
    "/{info_item_id}/org",
    response_model=InfoItemOut,
    openapi_extra=requires("create"),
)
async def put_org(
    info_item_id: ULIDStr,
    body: InfoItemOrgPut,
    session: AsyncSession = Depends(get_db_session),
    power_map: PowerMapClient | None = Depends(get_power_map),
) -> InfoItemOut:
    """Link an InfoItem to a Power Map org, or unlink it with ``null`` (archiver#304).

    Linking fetches the org from Power Map now and snapshots it locally; the
    effective bag's ``org.title``/``org.acronym`` come from that snapshot, so
    any stored copies are dropped. Unlinking writes the org's values back into
    the bag, so no path moves. A merged id links the org it was merged into.

    - **503**: Power Map not configured or unreachable; nothing is linked.
      ``data.reason`` says which; a 429 upstream carries ``Retry-After``.
    - **422** ``pm_org_not_found`` / ``pm_org_unnamed``: Power Map has no such
      org, or it has no canonical name to supply ``org.title``.
    - **422** ``rep_fields_incomplete`` / ``rep_fields_unrenderable``: the new
      effective bag would break an active assignment; ``data.refusals``.
    - **409** ``rep_fields_moves_destination``: an active assignment would
      render somewhere else; ``data.moves`` has each path before and after.
      Resend with ``allow_destination_change: true`` to store it anyway.

    Nothing is announced: org identity rides no bus stream.
    """
    item_ulid = ULID.from_str(info_item_id)
    # End the read before Power Map (#521). Holding `existing` keeps the item in
    # the session's identity map, which references weakly, so link_org's own
    # existence check answers without SQL and nothing reopens a transaction
    # until it locks the row after the wait. Pinned by
    # tests/api/test_transaction_scope.py.
    existing = await session.get(InfoItem, item_ulid)
    await session.commit()
    if existing is None:
        raise_envelope(404, "lookup", "InfoItem not found")
    try:
        item = await link_org(
            session,
            info_item_id=item_ulid,
            pm_org_id=body.pm_org_id,
            power_map=power_map,
            allow_destination_change=body.allow_destination_change,
        )
    except AssignInfoItemNotFoundError as e:
        raise_envelope(404, "lookup", "InfoItem not found", source_exc=e)
    except (PowerMapNotConfiguredError, PowerMapUnavailableError, OrgNotFoundError) as e:
        _raise_fetch_error(e)
    except OrgUnnamedError as e:
        _raise_org_unnamed(e)
    except RepFieldsRefusedError as e:
        _raise_refused(e)
    except RepFieldsMoveError as e:
        _raise_moves(e)

    await session.commit()
    await session.refresh(item)
    return await _item_out_with_active_relations(session, item)


async def _fetch_org_or_raise(power_map: PowerMapClient | None, pm_org_id: str) -> OrgSnapshot:
    """``fetch_linkable_org`` with its refusals as envelopes."""
    try:
        return await fetch_linkable_org(power_map, pm_org_id)
    except (PowerMapNotConfiguredError, PowerMapUnavailableError, OrgNotFoundError) as e:
        _raise_fetch_error(e)


def _raise_fetch_error(
    e: PowerMapNotConfiguredError | PowerMapUnavailableError | OrgNotFoundError,
) -> NoReturn:
    if isinstance(e, OrgNotFoundError):
        raise_422(
            f"Power Map has no org {e.pm_org_id!r}",
            kind="domain",
            errors=[
                FieldError(
                    path="/pm_org_id", message="not found in Power Map", code="pm_org_not_found"
                )
            ],
            source_exc=e,
        )
    if isinstance(e, PowerMapNotConfiguredError):
        raise_envelope(
            503,
            "server",
            "Power Map not configured: ARCHIVER_POWER_MAP_API_KEY is unset",
            data={"reason": "not configured"},
            source_exc=e,
        )
    headers = (
        {"Retry-After": str(max(1, round(e.retry_after)))} if e.retry_after is not None else None
    )
    raise_envelope(
        503,
        "server",
        f"Power Map unavailable: {e.reason}",
        data={"reason": e.reason, "retry_after": e.retry_after},
        headers=headers,
        source_exc=e,
    )


def _raise_org_unnamed(e: OrgUnnamedError) -> NoReturn:
    raise_422(
        f"Power Map org {e.pm_org_id!r} has no canonical name to supply org.title",
        kind="domain",
        errors=[
            FieldError(
                path="/pm_org_id", message="org has no canonical name", code="pm_org_unnamed"
            )
        ],
        source_exc=e,
    )


def _raise_provider_unwritable(e: ProviderUnwritableError, *, path: str) -> NoReturn:
    """422 ``provider_unwritable``: Replicator has no writer for the RepSpec's provider (#153)."""
    raise_422(
        f"RepSpec provider {e.provider!r} cannot be assigned",
        kind="domain",
        errors=[FieldError(path=path, message=e.reason, code="provider_unwritable")],
        source_exc=e,
    )


def _raise_rep_spec_invalid(e: RepSpecInvalidError) -> NoReturn:
    """422 ``rep_spec_invalid``: assigning would freeze a document no save accepts (archiver#334).

    Paths are the validator's, under ``/document``: the fault is the RepSpec's,
    not the request's or the bag's.
    """
    raise_422(
        f"RepSpec {e.rep_spec_id!r} document fails validation; assigning would freeze it",
        kind="domain",
        errors=[
            FieldError(
                path="/document" + err["path"].rstrip("/"),
                message=err["message"],
                code="rep_spec_invalid",
            )
            for err in e.errors
        ],
        data={"rep_spec_id": e.rep_spec_id},
        source_exc=e,
    )


def _raise_refused(e: RepFieldsRefusedError) -> NoReturn:
    """422: the effective bag would break active assignments, every one named."""
    names = ", ".join(f"'{r.rep_spec_name}'" for r in e.refusals)
    what = (
        "the active assignment of RepSpec"
        if len(e.refusals) == 1
        else "the active assignments of RepSpecs"
    )
    raise_422(
        f"rep_fields would break {what} {names}",
        kind="domain",
        errors=[
            FieldError(
                path=f"/rep_fields{err['path']}",
                message=f"RepSpec '{r.rep_spec_name}' ({r.rep_spec_id!s}): {err['message']}",
                code=r.code,
            )
            for r in e.refusals
            for err in r.errors
        ],
        data={
            "refusals": [
                {
                    "assignment_id": str(r.assignment_id),
                    "rep_spec_id": str(r.rep_spec_id),
                    "rep_spec_name": r.rep_spec_name,
                    "code": r.code,
                    "errors": _rep_fields_errors(r.errors, code=r.code),
                }
                for r in e.refusals
            ]
        },
        source_exc=e,
    )


def _raise_moves(e: RepFieldsMoveError) -> NoReturn:
    """409: the one move-confirmation contract, shared by the bag save and the org link."""
    raise_envelope(
        409,
        "conflict",
        "rep_fields would move where active assignments render; "
        "resend with allow_destination_change to store it",
        errors=[
            FieldError(
                path="/rep_fields",
                message=(
                    f"RepSpec '{m.rep_spec_name}' ({m.rep_spec_id!s}): {m.before} -> {m.after}"
                ),
                code=CODE_MOVES_DESTINATION,
            )
            for m in e.moves
        ],
        data={
            "moves": [
                {
                    "assignment_id": str(m.assignment_id),
                    "rep_spec_id": str(m.rep_spec_id),
                    "rep_spec_name": m.rep_spec_name,
                    "before": m.before,
                    "after": m.after,
                }
                for m in e.moves
            ]
        },
        source_exc=e,
    )


def _rep_fields_errors(errors: list[ValidationError], *, code: str) -> list[FieldError]:
    """Bag-relative validation errors as request-body ``FieldError``s under ``/rep_fields``."""
    return [
        FieldError(path=f"/rep_fields{e['path']}", message=e["message"], code=code) for e in errors
    ]
