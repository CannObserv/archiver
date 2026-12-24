"""create_info_source — author a new InfoSource.

Shared helper used by ``POST /info-sources`` and the atomic ``POST /info-items`` flow.
Centralizes URL canonicalization, spec validation, and content-kind family enforcement.
"""

from __future__ import annotations

from sqlalchemy.ext.asyncio import AsyncSession

from src.core.models import InfoSource
from src.core.source_spec_schema.families import families_of, raw_bytes_order_errors
from src.core.source_spec_schema.validator import ValidationError, validate_source_spec
from src.core.tools.get_or_create_domain import get_or_create_domain
from src.core.url_canonicalization import canonicalize_url, source_hostname


class CreateInfoSourceError(Exception):
    """Base class for create_info_source failures."""


class InvalidUrlError(CreateInfoSourceError):
    """The submitted URL failed canonicalization (no scheme or host)."""


class InvalidSourceSpecError(CreateInfoSourceError):
    """A spec in source_specs failed schema validation, or raw_bytes is misplaced."""

    def __init__(self, errors: list[ValidationError]) -> None:
        self.errors = errors
        super().__init__(f"invalid source_spec: {errors}")


class MixedAlgorithmFamilyError(CreateInfoSourceError):
    """The source_specs list contains algorithms from different content-kind families.

    All specs must use the same family (see ``source_spec_schema/families.py``)
    because they are evaluated against the same fetched bytes.
    """


async def create_info_source(
    db: AsyncSession,
    *,
    url: str,
    source_specs: list[dict],
) -> InfoSource:
    """Persist a new InfoSource and return the row.

    Canonicalizes the URL, validates each spec and the list's raw_bytes and family rules,
    then inserts. Caller commits. An empty ``source_specs`` is the stated "not
    extracted" state (archiver#696): a URL-only media item. Such a source is never
    announceable (``registry_announcement.source_is_announceable``), so Watcher
    never fetches it as a page.
    """
    # 1. Canonicalize URL
    try:
        canonical_url = canonicalize_url(url)
    except ValueError as e:
        raise InvalidUrlError(str(e)) from e

    # 2. Validate each spec element ([] is "not extracted", archiver#696), then
    # where raw_bytes sits in the list (archiver#714)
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

    # 3. Enforce same content-kind family across all specs
    families = families_of(spec["extraction"]["algorithm"] for spec in source_specs)
    if len(families) > 1:
        raise MixedAlgorithmFamilyError(
            f"source_specs mix content-kind families: {sorted(families)!r}. "
            "All specs must use the same family."
        )

    hostname = source_hostname(canonical_url)
    domain_name: str | None = None
    if hostname:
        domain = await get_or_create_domain(db, hostname)
        domain_name = domain.name

    src = InfoSource(url=canonical_url, source_specs=list(source_specs), domain_name=domain_name)
    db.add(src)
    await db.flush()
    return src
