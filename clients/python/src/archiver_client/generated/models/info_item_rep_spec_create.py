from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..types import UNSET, Unset

T = TypeVar("T", bound="InfoItemRepSpecCreate")


@_attrs_define
class InfoItemRepSpecCreate:
    """Request body for POST /info-items/{id}/rep-spec-assignments.

    Attributes:
        rep_spec_id (str): ULID of an existing RepSpec.
        activated_at (datetime.datetime | None | Unset): Effective date; defaults to now() when omitted.
        replicate_now (bool | Unset): Also copy the item's current version now (archiver#748). Without it, only the next
            version is copied. A refused copy leaves the assignment standing: read `replicate_now` in the response. Default:
            False.
    """

    rep_spec_id: str
    activated_at: datetime.datetime | None | Unset = UNSET
    replicate_now: bool | Unset = False
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        rep_spec_id = self.rep_spec_id

        activated_at: None | str | Unset
        if isinstance(self.activated_at, Unset):
            activated_at = UNSET
        elif isinstance(self.activated_at, datetime.datetime):
            activated_at = self.activated_at.isoformat()
        else:
            activated_at = self.activated_at

        replicate_now = self.replicate_now

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "rep_spec_id": rep_spec_id,
            }
        )
        if activated_at is not UNSET:
            field_dict["activated_at"] = activated_at
        if replicate_now is not UNSET:
            field_dict["replicate_now"] = replicate_now

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        rep_spec_id = d.pop("rep_spec_id")

        def _parse_activated_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                activated_at_type_0 = isoparse(data)

                return activated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        activated_at = _parse_activated_at(d.pop("activated_at", UNSET))

        replicate_now = d.pop("replicate_now", UNSET)

        info_item_rep_spec_create = cls(
            rep_spec_id=rep_spec_id,
            activated_at=activated_at,
            replicate_now=replicate_now,
        )

        info_item_rep_spec_create.additional_properties = d
        return info_item_rep_spec_create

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
