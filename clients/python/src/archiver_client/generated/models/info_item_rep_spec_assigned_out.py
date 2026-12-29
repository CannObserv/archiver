from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.replicate_now_out import ReplicateNowOut


T = TypeVar("T", bound="InfoItemRepSpecAssignedOut")


@_attrs_define
class InfoItemRepSpecAssignedOut:
    """A new RepSpec assignment, and what became of ``replicate_now``.

    Attributes:
        activated_at (datetime.datetime):
        deactivated_at (datetime.datetime | None):
        id (str):
        public_url (None | str):
        rep_spec_id (str):
        replicate_now (None | ReplicateNowOut | Unset): Null when `replicate_now` wasn't asked for: nothing was copied.
    """

    activated_at: datetime.datetime
    deactivated_at: datetime.datetime | None
    id: str
    public_url: None | str
    rep_spec_id: str
    replicate_now: None | ReplicateNowOut | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.replicate_now_out import ReplicateNowOut

        activated_at = self.activated_at.isoformat()

        deactivated_at: None | str
        if isinstance(self.deactivated_at, datetime.datetime):
            deactivated_at = self.deactivated_at.isoformat()
        else:
            deactivated_at = self.deactivated_at

        id = self.id

        public_url: None | str
        public_url = self.public_url

        rep_spec_id = self.rep_spec_id

        replicate_now: dict[str, Any] | None | Unset
        if isinstance(self.replicate_now, Unset):
            replicate_now = UNSET
        elif isinstance(self.replicate_now, ReplicateNowOut):
            replicate_now = self.replicate_now.to_dict()
        else:
            replicate_now = self.replicate_now

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "activated_at": activated_at,
                "deactivated_at": deactivated_at,
                "id": id,
                "public_url": public_url,
                "rep_spec_id": rep_spec_id,
            }
        )
        if replicate_now is not UNSET:
            field_dict["replicate_now"] = replicate_now

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.replicate_now_out import ReplicateNowOut

        d = dict(src_dict)
        activated_at = isoparse(d.pop("activated_at"))

        def _parse_deactivated_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                deactivated_at_type_0 = isoparse(data)

                return deactivated_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        deactivated_at = _parse_deactivated_at(d.pop("deactivated_at"))

        id = d.pop("id")

        def _parse_public_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        public_url = _parse_public_url(d.pop("public_url"))

        rep_spec_id = d.pop("rep_spec_id")

        def _parse_replicate_now(data: object) -> None | ReplicateNowOut | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                replicate_now_type_0 = ReplicateNowOut.from_dict(data)

                return replicate_now_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ReplicateNowOut | Unset, data)

        replicate_now = _parse_replicate_now(d.pop("replicate_now", UNSET))

        info_item_rep_spec_assigned_out = cls(
            activated_at=activated_at,
            deactivated_at=deactivated_at,
            id=id,
            public_url=public_url,
            rep_spec_id=rep_spec_id,
            replicate_now=replicate_now,
        )

        info_item_rep_spec_assigned_out.additional_properties = d
        return info_item_rep_spec_assigned_out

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
