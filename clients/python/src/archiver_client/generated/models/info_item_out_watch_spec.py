from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="InfoItemOutWatchSpec")


@_attrs_define
class InfoItemOutWatchSpec:
    """Cadence policy for this item (WatchSpec v1): '{"schema_version": 1, "interval": "1d"}'. The item's own intent:
    `interval` is optional, and when absent the item inherits its host's default cadence, else Watcher's own.
    info.registry announces the resolved interval (archiver#364). Doesn't say whether the item is watched; see
    watch_active. Written via PUT /info-items/{id}/watch-spec.

    """

    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        info_item_out_watch_spec = cls()

        info_item_out_watch_spec.additional_properties = d
        return info_item_out_watch_spec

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
