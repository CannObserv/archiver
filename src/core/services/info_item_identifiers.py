"""Information Item identifiers: the one place they are checked and written (archiver#661).

Every writer goes through here: ``POST /info-items`` (``identifiers``) and
``POST``/``DELETE /info-items/{id}/identifiers``. The refusals keep Power Map's
names (``docs/IDENTIFIERS.md`` there), so a client that speaks one speaks both:

- ``unknown_identifier_type``: no type has the slug.
- ``identifier_value_invalid``: the value fails the type's ``value_pattern``.
- ``identifier_taken``: a one-item type's value is held by another item.
- ``identifier_conflict``: a one-value type, and the item already holds a
  different value of it. Checked before ``identifier_taken``, as Power Map does.
- ``identifier_locked``: removing a value of an immutable type.

The database enforces both "one-…" rules itself (``src/core/models/identifier.py``).
The checks here exist to answer with the holder rather than a bare 500, and a
writer that passes them but loses a race to the index gets the same answer:
the insert runs in a savepoint, and its ``IntegrityError`` is re-checked.

Nothing here announces: identifiers ride no bus stream.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import ColumnElement, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import IdentifierType, InfoItem, InfoItemIdentifier

CODE_UNKNOWN_TYPE = "unknown_identifier_type"
CODE_VALUE_INVALID = "identifier_value_invalid"
CODE_TAKEN = "identifier_taken"
CODE_CONFLICT = "identifier_conflict"
CODE_LOCKED = "identifier_locked"


class IdentifierError(Exception):
    """A refused identifier write. ``index`` places it in a create's list."""

    code: str = ""

    def __init__(self, message: str, *, slug: str, index: int | None = None) -> None:
        super().__init__(message)
        self.slug = slug
        self.index = index


class UnknownIdentifierTypeError(IdentifierError):
    """No identifier type has the slug."""

    code = CODE_UNKNOWN_TYPE


class IdentifierValueInvalidError(IdentifierError):
    """The value fails its type's ``value_pattern``."""

    code = CODE_VALUE_INVALID

    def __init__(self, *, slug: str, pattern: str, index: int | None = None) -> None:
        super().__init__(f"value does not match {slug}'s pattern {pattern}", slug=slug, index=index)
        self.pattern = pattern


class IdentifierTakenError(IdentifierError):
    """A one-item type's value is held by another item."""

    code = CODE_TAKEN

    def __init__(self, *, slug: str, holder: ULID, index: int | None = None) -> None:
        super().__init__(f"{slug} value is held by {holder}", slug=slug, index=index)
        self.holder = holder


class IdentifierConflictError(IdentifierError):
    """A one-value type, and the item already holds (or lists) another value."""

    code = CODE_CONFLICT

    def __init__(self, *, slug: str, existing_value: str, index: int | None = None) -> None:
        super().__init__(f"the item already holds a {slug} value", slug=slug, index=index)
        self.existing_value = existing_value


class IdentifierLockedError(IdentifierError):
    """A value of an immutable type cannot be removed."""

    code = CODE_LOCKED


class InfoItemNotFoundError(Exception):
    """No InfoItem has the id."""


class IdentifierNotFoundError(Exception):
    """The item holds no identifier with the id."""


@dataclass(frozen=True)
class IdentifierRow:
    """An identifier with its type's slug, as the API answers with it."""

    identifier: InfoItemIdentifier
    type_slug: str


@dataclass(frozen=True)
class ResolvedIdentifier:
    """A requested (type, value), checked and ready to attach."""

    type: IdentifierType
    value: str
    index: int


async def list_types(
    session: AsyncSession, *, limit: int, offset: int
) -> tuple[list[IdentifierType], bool]:
    """One page of the catalog by slug, and whether more follow."""
    rows = list(
        (
            await session.execute(
                select(IdentifierType).order_by(IdentifierType.slug).offset(offset).limit(limit + 1)
            )
        )
        .scalars()
        .all()
    )
    return rows[:limit], len(rows) > limit


async def all_types(session: AsyncSession) -> list[IdentifierType]:
    """The whole catalog by slug: a handful of rows, for a form's choices (archiver#664)."""
    return list(
        (await session.execute(select(IdentifierType).order_by(IdentifierType.slug))).scalars()
    )


class SlugTakenError(Exception):
    """An identifier type already has the slug."""


class PatternInvalidError(Exception):
    """A ``value_pattern`` that does not compile."""


async def add_type(
    session: AsyncSession,
    *,
    slug: str,
    display_name: str,
    full_name: str,
    one_item_per_value: bool,
    one_value_per_item: bool,
    immutable: bool,
    value_pattern: str | None,
) -> IdentifierType:
    """Add a type to the catalog. Caller commits.

    Raises :class:`PatternInvalidError` for a pattern ``re`` refuses, and
    :class:`SlugTakenError` for a slug in use, a concurrent add included.
    """
    if value_pattern is not None:
        try:
            re.compile(value_pattern)
        except re.error as e:
            raise PatternInvalidError(str(e)) from e
    t = IdentifierType(
        slug=slug,
        display_name=display_name,
        full_name=full_name,
        one_item_per_value=one_item_per_value,
        one_value_per_item=one_value_per_item,
        immutable=immutable,
        value_pattern=value_pattern,
    )
    try:
        async with session.begin_nested():
            session.add(t)
            await session.flush()
    except IntegrityError as e:
        raise SlugTakenError(slug) from e
    return t


async def type_by_slug(session: AsyncSession, slug: str) -> IdentifierType:
    """The type named ``slug``, or :class:`UnknownIdentifierTypeError`."""
    found = (
        await session.execute(select(IdentifierType).where(IdentifierType.slug == slug))
    ).scalar_one_or_none()
    if found is None:
        raise UnknownIdentifierTypeError(f"unknown identifier type {slug!r}", slug=slug)
    return found


def check_value(t: IdentifierType, value: str, *, index: int | None = None) -> None:
    """Refuse a value outside the type's ``value_pattern`` (a full match)."""
    if t.value_pattern is not None and re.fullmatch(t.value_pattern, value) is None:
        raise IdentifierValueInvalidError(slug=t.slug, pattern=t.value_pattern, index=index)


async def _holder(session: AsyncSession, t: IdentifierType, value: str) -> ULID | None:
    """The item holding a one-item type's ``value``, if any."""
    return (
        await session.execute(
            select(InfoItemIdentifier.info_item_id).where(
                InfoItemIdentifier.type_id == t.id, InfoItemIdentifier.value == value
            )
        )
    ).scalar_one_or_none()


async def resolve_for_create(
    session: AsyncSession, requested: Sequence[tuple[str, str]]
) -> list[ResolvedIdentifier]:
    """Check a create's ``identifiers`` before anything is written.

    Exact duplicate pairs collapse to the first. Raises the first refusal, its
    ``index`` the entry's position in ``requested``.
    """
    resolved: list[ResolvedIdentifier] = []
    seen: set[tuple[str, str]] = set()
    types: dict[str, IdentifierType] = {}
    for index, (slug, value) in enumerate(requested):
        if slug not in types:
            try:
                types[slug] = await type_by_slug(session, slug)
            except UnknownIdentifierTypeError as e:
                e.index = index
                raise
        t = types[slug]
        check_value(t, value, index=index)
        if (slug, value) in seen:
            continue
        seen.add((slug, value))
        if t.one_value_per_item:
            earlier = next((r for r in resolved if r.type.id == t.id), None)
            if earlier is not None:
                raise IdentifierConflictError(slug=slug, existing_value=earlier.value, index=index)
        if t.one_item_per_value and (holder := await _holder(session, t, value)) is not None:
            raise IdentifierTakenError(slug=slug, holder=holder, index=index)
        resolved.append(ResolvedIdentifier(type=t, value=value, index=index))
    return resolved


def _row(item_id: ULID, t: IdentifierType, value: str) -> InfoItemIdentifier:
    return InfoItemIdentifier(
        info_item_id=item_id,
        type_id=t.id,
        value=value,
        one_item_per_value=t.one_item_per_value,
        one_value_per_item=t.one_value_per_item,
    )


async def _insert(
    session: AsyncSession, item_id: ULID, t: IdentifierType, value: str, *, index: int | None
) -> InfoItemIdentifier:
    """Insert in a savepoint; a race lost to an index answers as the check would."""
    row = _row(item_id, t, value)
    try:
        async with session.begin_nested():
            session.add(row)
            await session.flush()
    except IntegrityError as e:
        if t.one_value_per_item and (held := await _held_value(session, item_id, t)) is not None:
            raise IdentifierConflictError(slug=t.slug, existing_value=held, index=index) from e
        if t.one_item_per_value and (holder := await _holder(session, t, value)) is not None:
            raise IdentifierTakenError(slug=t.slug, holder=holder, index=index) from e
        raise
    return row


async def attach_for_create(
    session: AsyncSession, item_id: ULID, resolved: Sequence[ResolvedIdentifier]
) -> list[IdentifierRow]:
    """Insert a new item's checked identifiers. Caller commits."""
    out = []
    for r in resolved:
        row = await _insert(session, item_id, r.type, r.value, index=r.index)
        out.append(IdentifierRow(identifier=row, type_slug=r.type.slug))
    return sorted(out, key=_sort_key)


async def _held_value(session: AsyncSession, item_id: ULID, t: IdentifierType) -> str | None:
    """The value of type ``t`` the item already holds, if any."""
    return (
        await session.execute(
            select(InfoItemIdentifier.value)
            .where(InfoItemIdentifier.info_item_id == item_id, InfoItemIdentifier.type_id == t.id)
            .order_by(InfoItemIdentifier.id)
            .limit(1)
        )
    ).scalar_one_or_none()


async def _lock_item(session: AsyncSession, item_id: ULID) -> None:
    """Lock the item row, so two writes to one item take turns. 404s a missing one."""
    found = (
        await session.execute(
            select(InfoItem.info_item_id).where(InfoItem.info_item_id == item_id).with_for_update()
        )
    ).scalar_one_or_none()
    if found is None:
        raise InfoItemNotFoundError(str(item_id))


async def add_identifier(
    session: AsyncSession, item_id: ULID, slug: str, value: str
) -> tuple[IdentifierRow, bool]:
    """Attach (slug, value) to an item. Caller commits.

    Returns the row and whether it is new: a pair the item already holds is
    answered with that row and nothing is written, so a re-run is harmless.
    """
    await _lock_item(session, item_id)
    t = await type_by_slug(session, slug)
    check_value(t, value)
    existing = (
        await session.execute(
            select(InfoItemIdentifier).where(
                InfoItemIdentifier.info_item_id == item_id,
                InfoItemIdentifier.type_id == t.id,
                InfoItemIdentifier.value == value,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        return IdentifierRow(identifier=existing, type_slug=t.slug), False
    if t.one_value_per_item and (held := await _held_value(session, item_id, t)) is not None:
        raise IdentifierConflictError(slug=slug, existing_value=held)
    if t.one_item_per_value and (holder := await _holder(session, t, value)) is not None:
        raise IdentifierTakenError(slug=slug, holder=holder)
    row = await _insert(session, item_id, t, value, index=None)
    return IdentifierRow(identifier=row, type_slug=t.slug), True


async def remove_identifier(session: AsyncSession, item_id: ULID, identifier_id: ULID) -> None:
    """Remove one of the item's identifiers, unless its type is immutable. Caller commits."""
    await _lock_item(session, item_id)
    found = (
        await session.execute(
            select(InfoItemIdentifier, IdentifierType)
            .join(IdentifierType, IdentifierType.id == InfoItemIdentifier.type_id)
            .where(
                InfoItemIdentifier.id == identifier_id,
                InfoItemIdentifier.info_item_id == item_id,
            )
        )
    ).one_or_none()
    if found is None:
        raise IdentifierNotFoundError(str(identifier_id))
    row, t = found
    if t.immutable:
        raise IdentifierLockedError(
            f"{t.slug} is immutable: a value is never removed once set; "
            "deleting the item is the only way to free it",
            slug=t.slug,
        )
    await session.delete(row)
    await session.flush()


def _sort_key(r: IdentifierRow) -> tuple[str, str, str]:
    return (r.type_slug, r.identifier.value, str(r.identifier.id))


async def identifiers_for(
    session: AsyncSession, item_ids: Sequence[ULID]
) -> dict[ULID, list[IdentifierRow]]:
    """Every listed item's identifiers in one query, by slug then value."""
    if not item_ids:
        return {}
    rows = (
        await session.execute(
            select(InfoItemIdentifier, IdentifierType.slug)
            .join(IdentifierType, IdentifierType.id == InfoItemIdentifier.type_id)
            .where(InfoItemIdentifier.info_item_id.in_(item_ids))
            .order_by(IdentifierType.slug, InfoItemIdentifier.value, InfoItemIdentifier.id)
        )
    ).all()
    out: dict[ULID, list[IdentifierRow]] = {}
    for ident, slug in rows:
        out.setdefault(ident.info_item_id, []).append(
            IdentifierRow(identifier=ident, type_slug=slug)
        )
    return out


def held_by_clause(t: IdentifierType, value: str) -> ColumnElement[bool]:
    """``InfoItem`` rows holding (``t``, ``value``): the lookup's filter."""
    return InfoItem.info_item_id.in_(
        select(InfoItemIdentifier.info_item_id).where(
            InfoItemIdentifier.type_id == t.id, InfoItemIdentifier.value == value
        )
    )
