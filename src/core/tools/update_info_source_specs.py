"""update_info_source_specs — replace source_specs on an existing InfoSource."""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import InfoSource
from src.core.services.registry_announcement import source_is_announceable
from src.core.services.retrievals import queue_for_source
from src.core.source_spec_schema.families import families_of, raw_bytes_order_errors
from src.core.source_spec_schema.validator import ValidationError, validate_source_spec


class UpdateInfoSourceSpecsError(Exception):
    """Base class for update_info_source_specs failures."""


class InfoSourceNotFoundError(UpdateInfoSourceSpecsError):
    """The given info_source_id does not reference an InfoSource."""


class InvalidSourceSpecError(UpdateInfoSourceSpecsError):
    """A spec in the replacement list failed schema validation, or raw_bytes is misplaced."""

    def __init__(self, errors: list[ValidationError]) -> None:
        self.errors = errors
        super().__init__(f"invalid source_spec: {errors}")


class MixedAlgorithmFamilyError(UpdateInfoSourceSpecsError):
    """The replacement source_specs list contains algorithms from different families."""


async def update_info_source_specs(
    db: AsyncSession,
    *,
    info_source_id: ULID,
    source_specs: list[dict],
) -> InfoSource:
    """Replace the source_specs list on an InfoSource. URL is immutable.

    Validates each spec and the list's raw_bytes and family rules. Caller commits.
    ``[]`` sets the "not extracted" state (archiver#696); the caller's announce
    then revokes any item the source backed live. The reverse, ``[]`` becoming real
    specs, makes the source fetchable for the first time, so each item it backs
    gets a retrieval queued (archiver#714); any other edit queues nothing.
    """
    src = await db.get(InfoSource, info_source_id)
    if src is None:
        raise InfoSourceNotFoundError(str(info_source_id))

    all_errors: list[ValidationError] = []
    for i, spec in enumerate(source_specs):
        ok, errs = validate_source_spec(spec)
        if not ok:
            for err in errs:
                all_errors.append(
                    {"path": f"/source_specs/{i}{err['path']}", "message": err["message"]}
                )
    if not all_errors:
        all_errors = [
            {"path": f"/source_specs{err['path']}", "message": err["message"]}
            for err in raw_bytes_order_errors(source_specs)
        ]
    if all_errors:
        raise InvalidSourceSpecError(all_errors)

    families = families_of(spec["extraction"]["algorithm"] for spec in source_specs)
    if len(families) > 1:
        raise MixedAlgorithmFamilyError(
            f"source_specs mix content-kind families: {sorted(families)!r}"
        )

    was_fetchable = source_is_announceable(src)
    src.source_specs = list(source_specs)
    await db.flush()
    if not was_fetchable and source_is_announceable(src):
        await queue_for_source(db, info_source_id)
    return src
