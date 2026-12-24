from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar

from attrs import define as _attrs_define

if TYPE_CHECKING:
    from ..models.info_item_watch_spec_put_document import InfoItemWatchSpecPutDocument


T = TypeVar("T", bound="InfoItemWatchSpecPut")


@_attrs_define
class InfoItemWatchSpecPut:
    """Request body for PUT /info-items/{id}/watch-spec.

    Replaces the whole document — this is not a merge. Omitting ``interval`` is
    how "inherit" is expressed (the host's default cadence, else Watcher's own),
    so a merge would make that state unreachable once an interval had been set.

    Carries cadence only. Whether the item is watched has its own route (``PUT /watch-active``)
    precisely so this body keeps one absence rule instead of two.

        Attributes:
            document (InfoItemWatchSpecPutDocument): A WatchSpec v1 document, validated server-side before it is stored.
    """

    document: InfoItemWatchSpecPutDocument

    def to_dict(self) -> dict[str, Any]:
        document = self.document.to_dict()

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "document": document,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.info_item_watch_spec_put_document import InfoItemWatchSpecPutDocument

        d = dict(src_dict)
        document = InfoItemWatchSpecPutDocument.from_dict(d.pop("document"))

        info_item_watch_spec_put = cls(
            document=document,
        )

        return info_item_watch_spec_put
