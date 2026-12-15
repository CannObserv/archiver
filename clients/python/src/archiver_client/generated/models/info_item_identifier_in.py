from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

T = TypeVar("T", bound="InfoItemIdentifierIn")


@_attrs_define
class InfoItemIdentifierIn:
    """One (type, value) to attach: in ``POST /info-items`` and ``…/identifiers``.

    Attributes:
        type_slug (str): The type's slug.
        value (str): The identifier, verbatim: never trimmed or case-folded.
    """

    type_slug: str
    value: str

    def to_dict(self) -> dict[str, Any]:
        type_slug = self.type_slug

        value = self.value

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "type_slug": type_slug,
                "value": value,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        type_slug = d.pop("type_slug")

        value = d.pop("value")

        info_item_identifier_in = cls(
            type_slug=type_slug,
            value=value,
        )

        return info_item_identifier_in
