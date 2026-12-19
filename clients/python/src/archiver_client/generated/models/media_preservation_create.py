from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.media_preservation_create_kind_type_0 import MediaPreservationCreateKindType0
from ..models.media_preservation_create_outputs_item import MediaPreservationCreateOutputsItem
from ..types import UNSET, Unset

T = TypeVar("T", bound="MediaPreservationCreate")


@_attrs_define
class MediaPreservationCreate:
    """Request body for ``POST /info-items/{id}/media-preservations``.

    Attributes:
        outputs (list[MediaPreservationCreateOutputsItem]): What to produce, each at most once. `full`, `audio_track`
            and `audio_rendition` are kept at the item's media assignment; `analysis-audio/1` is a working copy Processor
            reads, never filed.
        info_source_id (None | str | Unset): Which of the item's sources to fetch. Omitted: the active binding's. Named:
            any source the item has ever bound.
        kind (MediaPreservationCreateKindType0 | None | Unset): The item's media kind: required with `full`, whose stem
            it names.
        refresh (bool | Unset): Fetch again even when a stored preservation already answers. An open one is still
            returned: it is fetching anyway. Default: False.
    """

    outputs: list[MediaPreservationCreateOutputsItem]
    info_source_id: None | str | Unset = UNSET
    kind: MediaPreservationCreateKindType0 | None | Unset = UNSET
    refresh: bool | Unset = False

    def to_dict(self) -> dict[str, Any]:
        outputs = []
        for outputs_item_data in self.outputs:
            outputs_item = outputs_item_data.value
            outputs.append(outputs_item)

        info_source_id: None | str | Unset
        if isinstance(self.info_source_id, Unset):
            info_source_id = UNSET
        else:
            info_source_id = self.info_source_id

        kind: None | str | Unset
        if isinstance(self.kind, Unset):
            kind = UNSET
        elif isinstance(self.kind, MediaPreservationCreateKindType0):
            kind = self.kind.value
        else:
            kind = self.kind

        refresh = self.refresh

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "outputs": outputs,
            }
        )
        if info_source_id is not UNSET:
            field_dict["info_source_id"] = info_source_id
        if kind is not UNSET:
            field_dict["kind"] = kind
        if refresh is not UNSET:
            field_dict["refresh"] = refresh

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        outputs = []
        _outputs = d.pop("outputs")
        for outputs_item_data in _outputs:
            outputs_item = MediaPreservationCreateOutputsItem(outputs_item_data)

            outputs.append(outputs_item)

        def _parse_info_source_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        info_source_id = _parse_info_source_id(d.pop("info_source_id", UNSET))

        def _parse_kind(data: object) -> MediaPreservationCreateKindType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                kind_type_0 = MediaPreservationCreateKindType0(data)

                return kind_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(MediaPreservationCreateKindType0 | None | Unset, data)

        kind = _parse_kind(d.pop("kind", UNSET))

        refresh = d.pop("refresh", UNSET)

        media_preservation_create = cls(
            outputs=outputs,
            info_source_id=info_source_id,
            kind=kind,
            refresh=refresh,
        )

        return media_preservation_create
