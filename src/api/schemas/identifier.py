"""Pydantic IO schemas for identifier types and Information Item identifiers (archiver#661)."""

from datetime import datetime

from pydantic import BaseModel, Field

from src.core.models.identifier import SLUG_MAX, SLUG_PATTERN, VALUE_MAX


class IdentifierTypeCreate(BaseModel):
    """Request body for ``POST /identifier-types`` (admin)."""

    model_config = {"extra": "forbid"}
    slug: str = Field(
        min_length=1,
        max_length=SLUG_MAX,
        pattern=SLUG_PATTERN,
        description="Lowercase, starting with a letter: letters, digits and underscores.",
    )
    display_name: str = Field(min_length=1, max_length=100, description="Short label.")
    full_name: str = Field(min_length=1, max_length=200, description="What the value is.")
    one_item_per_value: bool = Field(
        default=False,
        description="A value is held by at most one item; a second holder is refused.",
    )
    one_value_per_item: bool = Field(
        default=False, description="An item holds at most one value of the type."
    )
    immutable: bool = Field(
        default=False,
        description="A value, once set, is never removed: only deleting its item frees it.",
    )
    value_pattern: str | None = Field(
        default=None,
        max_length=500,
        description="A Python regex every value must match in full, or null for any value.",
    )


class IdentifierTypeOut(BaseModel):
    """One identifier type in the catalog."""

    id: str = Field(description="ULID of the type.")
    slug: str = Field(description="The type's name on the wire: `identifier_type`, `type_slug`.")
    entity_type: str = Field(
        description="What the type identifies: `info_item`, today the only one."
    )
    display_name: str
    full_name: str
    one_item_per_value: bool = Field(description="A value is held by at most one item.")
    one_value_per_item: bool = Field(description="An item holds at most one value of the type.")
    immutable: bool = Field(description="A value, once set, is never removed.")
    value_pattern: str | None = Field(
        description="The regex every value matches in full, or null for any value."
    )


class InfoItemIdentifierIn(BaseModel):
    """One (type, value) to attach: in ``POST /info-items`` and ``…/identifiers``."""

    model_config = {"extra": "forbid"}
    type_slug: str = Field(min_length=1, max_length=SLUG_MAX, description="The type's slug.")
    value: str = Field(
        min_length=1,
        max_length=VALUE_MAX,
        pattern=r"\S",
        description="The identifier, verbatim: never trimmed or case-folded.",
    )


class InfoItemIdentifierOut(BaseModel):
    """One identifier an Information Item holds, as Power Map's ``OrgIdentifier``."""

    id: str = Field(description="ULID of this identifier row; DELETE takes it.")
    type_id: str = Field(description="ULID of the identifier type.")
    type_slug: str = Field(description="The identifier type's slug.")
    value: str
    created_at: datetime
