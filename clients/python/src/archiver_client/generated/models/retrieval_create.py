from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

from ..types import UNSET, Unset

T = TypeVar("T", bound="RetrievalCreate")


@_attrs_define
class RetrievalCreate:
    """Optional request body for ``POST /info-items/{id}/retrievals``.

    Attributes:
        refresh (bool | Unset): Fetch again even when the source is already kept. An open retrieval is still returned:
            it is fetching anyway. Default: False.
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

        retrieval_create = cls(
            refresh=refresh,
        )

        return retrieval_create
