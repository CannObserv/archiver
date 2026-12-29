from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="ReplicateRequest")


@_attrs_define
class ReplicateRequest:
    """Optional request body for ``POST …/rep-spec-assignments/{id}/replicate``.

    Attributes:
        refresh (bool | Unset): Send the copy again even when this version is already stored. It puts back a missing
            file and never replaces one: matching bytes change nothing, and different bytes end in `failed` with
            `destination_conflict`, the stored copy untouched. An open command is still returned: it is making the copy
            anyway. Default: False.
    """

    refresh: bool | Unset = False

    def to_dict(self) -> dict[str, Any]:
        refresh = self.refresh

        field_dict: dict[str, Any] = {}

        field_dict.update({})
        if refresh is not UNSET:
            field_dict["refresh"] = refresh

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        refresh = d.pop("refresh", UNSET)

        replicate_request = cls(
            refresh=refresh,
        )

        return replicate_request
