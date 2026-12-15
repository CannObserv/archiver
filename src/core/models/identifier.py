"""Identifier types and Information Item identifiers (archiver#661).

Power Map's identifier pattern (CannObserv/power-map#459), ported: a catalog of
identifier types, and any number of (type, value) pairs per Information Item.
``co_ulid``, the WordPress post's ``ulid``, is the first type; the migration
seeds it.

**The type's rules live in the database.** A type may say a value is held by at
most one item (``one_item_per_value``) and an item holds at most one value
(``one_value_per_item``). A partial unique index cannot read another table, so
each identifier row carries copies of both flags, pinned to its type's by the
composite FK ``fk_info_item_identifiers_type_flags``. The two partial unique
indexes then enforce them for every writer, a psql session included.

``immutable`` and ``value_pattern`` are checked by the service
(``src.core.services.info_item_identifiers``): a removal and a value's shape are
writes the database has no clean way to refuse here.

**Power Map's trigger is not needed.** Its ``trg_identifiers_entity`` exists
because one ``identifiers`` table names entities of several types. This table
names one, so ``info_item_id`` is a plain FK, ``ON DELETE CASCADE``: deleting an
item frees its ``co_ulid`` for a re-registration. ``entity_type`` stays on the
type, CHECK-held to ``info_item``, so a later entity (an Information Source,
say) is a new table and a widened CHECK, not a reshape.
"""

from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column
from ulid import ULID

from src.core.models.base import Base, TimestampMixin, ULIDType, generate_ulid

#: The one entity type identifiers attach to today.
ENTITY_INFO_ITEM = "info_item"

#: A slug: lowercase, starts with a letter, at most 64 characters.
SLUG_PATTERN = "^[a-z][a-z0-9_]*$"
SLUG_MAX = 64

#: Longest value any type admits.
VALUE_MAX = 1024


class IdentifierType(Base, TimestampMixin):
    """One identifier type: the vocabulary an item is identified by.

    Added only by ``POST /identifier-types`` (admin) or a migration; no route
    edits or deletes one, so a type in use keeps the rules its rows were
    written under. ``RESTRICT`` on the identifier FK backs that up.
    """

    __tablename__ = "identifier_types"

    id: Mapped[ULID] = mapped_column(ULIDType(), primary_key=True, default=generate_ulid)
    slug: Mapped[str] = mapped_column(String(SLUG_MAX), nullable=False, unique=True)
    entity_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default=ENTITY_INFO_ITEM, server_default=ENTITY_INFO_ITEM
    )
    display_name: Mapped[str] = mapped_column(String(100), nullable=False)
    full_name: Mapped[str] = mapped_column(String(200), nullable=False)
    one_item_per_value: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    one_value_per_item: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    immutable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    """Once set, a value of this type is never removed: only deleting its item frees it."""
    value_pattern: Mapped[str | None] = mapped_column(String(500), nullable=True)
    """A regex every value must match in full (``re.fullmatch``), or ``NULL`` for any."""

    __table_args__ = (
        CheckConstraint(f"slug ~ '{SLUG_PATTERN}'", name="ck_identifier_types_slug"),
        CheckConstraint(
            f"entity_type IN ('{ENTITY_INFO_ITEM}')", name="ck_identifier_types_entity_type"
        ),
        # The composite FK's target: (id, flags) is unique because id is.
        UniqueConstraint(
            "id",
            "one_item_per_value",
            "one_value_per_item",
            name="uq_identifier_types_id_flags",
        ),
        {"schema": "information"},
    )


class InfoItemIdentifier(Base):
    """One (type, value) an Information Item is identified by."""

    __tablename__ = "info_item_identifiers"

    id: Mapped[ULID] = mapped_column(ULIDType(), primary_key=True, default=generate_ulid)
    info_item_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.info_items.info_item_id", ondelete="CASCADE"),
        nullable=False,
    )
    type_id: Mapped[ULID] = mapped_column(ULIDType(), nullable=False)
    value: Mapped[str] = mapped_column(String(VALUE_MAX), nullable=False)
    one_item_per_value: Mapped[bool] = mapped_column(Boolean, nullable=False)
    """The type's flag, copied so the partial index can read it; the FK keeps it true."""
    one_value_per_item: Mapped[bool] = mapped_column(Boolean, nullable=False)
    """The type's flag, copied so the partial index can read it; the FK keeps it true."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("now()")
    )

    __table_args__ = (
        ForeignKeyConstraint(
            ["type_id", "one_item_per_value", "one_value_per_item"],
            [
                "information.identifier_types.id",
                "information.identifier_types.one_item_per_value",
                "information.identifier_types.one_value_per_item",
            ],
            name="fk_info_item_identifiers_type_flags",
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "info_item_id",
            "type_id",
            "value",
            name="uq_info_item_identifiers_item_type_value",
        ),
        Index(
            "uq_info_item_identifiers_one_item_per_value",
            "type_id",
            "value",
            unique=True,
            postgresql_where=text("one_item_per_value"),
        ),
        Index(
            "uq_info_item_identifiers_one_value_per_item",
            "info_item_id",
            "type_id",
            unique=True,
            postgresql_where=text("one_value_per_item"),
        ),
        # The lookup: every holder of (type, value), on types that repeat too.
        Index("ix_info_item_identifiers_type_value", "type_id", "value"),
        CheckConstraint("value <> ''", name="ck_info_item_identifiers_value_nonempty"),
        {"schema": "information"},
    )
