from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define

from ..models.info_source_render_patch_render import InfoSourceRenderPatchRender
from ..types import UNSET, Unset

T = TypeVar("T", bound="InfoSourceRenderPatch")


@_attrs_define
class InfoSourceRenderPatch:
    """Request body for PATCH /info-sources/{id}/render.

    Attributes:
        render (InfoSourceRenderPatchRender): How this source's content.fetch is carried out (archiver#379): http, a
            plain request, or browser, which Replicator loads in its confined renderer and stores as the DOM at the load
            event. Use browser only for a source that serves HTML: Replicator closes a download or a non-HTML document
            not_fetchable. Announced on info.registry, http as null. preview-extraction and fetch-and-render fetch over HTTP
            only, so on a browser source they can show the empty shell the mode exists to avoid.
        acknowledge_discontinuity (bool | Unset): Required to change the mode. Rendered bytes differ from HTTP bytes for
            the same URL, so the first revision after a change reads as a content change. Without it a change is a 409
            render_discontinuity whose data names the items re-announced and, for a change to browser, a non-HTML latest
            revision. Saving the current mode is a 200 that changes and announces nothing. Default: False.
    """

    render: InfoSourceRenderPatchRender
    acknowledge_discontinuity: bool | Unset = False

    def to_dict(self) -> dict[str, Any]:
        render = self.render.value

        acknowledge_discontinuity = self.acknowledge_discontinuity

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "render": render,
            }
        )
        if acknowledge_discontinuity is not UNSET:
            field_dict["acknowledge_discontinuity"] = acknowledge_discontinuity

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        render = InfoSourceRenderPatchRender(d.pop("render"))

        acknowledge_discontinuity = d.pop("acknowledge_discontinuity", UNSET)

        info_source_render_patch = cls(
            render=render,
            acknowledge_discontinuity=acknowledge_discontinuity,
        )

        return info_source_render_patch
