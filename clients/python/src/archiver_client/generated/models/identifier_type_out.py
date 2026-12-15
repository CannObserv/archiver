from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="IdentifierTypeOut")


@_attrs_define
class IdentifierTypeOut:
    """One identifier type in the catalog.

    Attributes:
        display_name (str):
        entity_type (str): What the type identifies: `info_item`, today the only one.
        full_name (str):
        id (str): ULID of the type.
        immutable (bool): A value, once set, is never removed.
        one_item_per_value (bool): A value is held by at most one item.
        one_value_per_item (bool): An item holds at most one value of the type.
        slug (str): The type's name on the wire: `identifier_type`, `type_slug`.
        value_pattern (None | str): The regex every value matches in full, or null for any value.
    """

    display_name: str
    entity_type: str
    full_name: str
    id: str
    immutable: bool
    one_item_per_value: bool
    one_value_per_item: bool
    slug: str
    value_pattern: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        display_name = self.display_name

        entity_type = self.entity_type

        full_name = self.full_name

        id = self.id

        immutable = self.immutable

        one_item_per_value = self.one_item_per_value

        one_value_per_item = self.one_value_per_item

        slug = self.slug

        value_pattern: None | str
        value_pattern = self.value_pattern

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "display_name": display_name,
                "entity_type": entity_type,
                "full_name": full_name,
                "id": id,
                "immutable": immutable,
                "one_item_per_value": one_item_per_value,
                "one_value_per_item": one_value_per_item,
                "slug": slug,
                "value_pattern": value_pattern,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        display_name = d.pop("display_name")

        entity_type = d.pop("entity_type")

        full_name = d.pop("full_name")

        id = d.pop("id")

        immutable = d.pop("immutable")

        one_item_per_value = d.pop("one_item_per_value")

        one_value_per_item = d.pop("one_value_per_item")

        slug = d.pop("slug")

        def _parse_value_pattern(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        value_pattern = _parse_value_pattern(d.pop("value_pattern"))

        identifier_type_out = cls(
            display_name=display_name,
            entity_type=entity_type,
            full_name=full_name,
            id=id,
            immutable=immutable,
            one_item_per_value=one_item_per_value,
            one_value_per_item=one_value_per_item,
            slug=slug,
            value_pattern=value_pattern,
        )

        identifier_type_out.additional_properties = d
        return identifier_type_out

    @property
    def additional_keys(self) -> list[str]:
        return list(self.additional_properties.keys())

    def __getitem__(self, key: str) -> Any:
        return self.additional_properties[key]

    def __setitem__(self, key: str, value: Any) -> None:
        self.additional_properties[key] = value

    def __delitem__(self, key: str) -> None:
        del self.additional_properties[key]

    def __contains__(self, key: str) -> bool:
        return key in self.additional_properties
