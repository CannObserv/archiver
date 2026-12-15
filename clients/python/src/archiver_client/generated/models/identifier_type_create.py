from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="IdentifierTypeCreate")


@_attrs_define
class IdentifierTypeCreate:
    """Request body for ``POST /identifier-types`` (admin).

    Attributes:
        display_name (str): Short label.
        full_name (str): What the value is.
        slug (str): Lowercase, starting with a letter: letters, digits and underscores.
        immutable (bool | Unset): A value, once set, is never removed: only deleting its item frees it. Default: False.
        one_item_per_value (bool | Unset): A value is held by at most one item; a second holder is refused. Default:
            False.
        one_value_per_item (bool | Unset): An item holds at most one value of the type. Default: False.
        value_pattern (None | str | Unset): A Python regex every value must match in full, or null for any value.
    """

    display_name: str
    full_name: str
    slug: str
    immutable: bool | Unset = False
    one_item_per_value: bool | Unset = False
    one_value_per_item: bool | Unset = False
    value_pattern: None | str | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        full_name = self.full_name

        slug = self.slug

        immutable = self.immutable

        one_item_per_value = self.one_item_per_value

        one_value_per_item = self.one_value_per_item

        value_pattern: None | str | Unset
        if isinstance(self.value_pattern, Unset):
            value_pattern = UNSET
        else:
            value_pattern = self.value_pattern

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "display_name": display_name,
                "full_name": full_name,
                "slug": slug,
            }
        )
        if immutable is not UNSET:
            field_dict["immutable"] = immutable
        if one_item_per_value is not UNSET:
            field_dict["one_item_per_value"] = one_item_per_value
        if one_value_per_item is not UNSET:
            field_dict["one_value_per_item"] = one_value_per_item
        if value_pattern is not UNSET:
            field_dict["value_pattern"] = value_pattern

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        display_name = d.pop("display_name")

        full_name = d.pop("full_name")

        slug = d.pop("slug")

        immutable = d.pop("immutable", UNSET)

        one_item_per_value = d.pop("one_item_per_value", UNSET)

        one_value_per_item = d.pop("one_value_per_item", UNSET)

        def _parse_value_pattern(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        value_pattern = _parse_value_pattern(d.pop("value_pattern", UNSET))

        identifier_type_create = cls(
            display_name=display_name,
            full_name=full_name,
            slug=slug,
            immutable=immutable,
            one_item_per_value=one_item_per_value,
            one_value_per_item=one_value_per_item,
            value_pattern=value_pattern,
        )

        return identifier_type_create
