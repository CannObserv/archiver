from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.info_source_render_patch_render import InfoSourceRenderPatchRender
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.capture_wait_policy import CaptureWaitPolicy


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
        acknowledge_discontinuity (bool | Unset): Required to change the mode or the wait. Rendered bytes differ from
            HTTP bytes for the same URL, and a wait changes which DOM is stored, so the first revision after a change reads
            as a content change. Without it a change is a 409 render_discontinuity whose data names the items re-announced,
            the wait before and after, and, for a change to browser, a non-HTML latest revision. Saving the current mode and
            wait is a 200 that changes and announces nothing. Default: False.
        wait (CaptureWaitPolicy | None | Unset): What a browser fetch waits for after the load event before Replicator
            stores the DOM (archiver#615): networkidle; selector with a non-blank CSS selector; or delay with seconds, over
            0 and at most 30. null = no condition: the DOM is stored at load. Only beside render browser. A condition unmet
            within Replicator's bound fails that check (wait_timeout) and stores nothing, so a slow page reads as a failed
            check, never a false revision. For a page that renders after load, a selector on an element that exists only
            once it has rendered is the precise choice. Omit it to keep the stored condition; send null to clear it. A
            change to http clears it, and a condition beside http is a 422 wait_needs_browser. A change is a fingerprint
            discontinuity like a mode change.
    """

    render: InfoSourceRenderPatchRender
    acknowledge_discontinuity: bool | Unset = False
    wait: CaptureWaitPolicy | None | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.capture_wait_policy import CaptureWaitPolicy

        render = self.render.value

        acknowledge_discontinuity = self.acknowledge_discontinuity

        wait: dict[str, Any] | None | Unset
        if isinstance(self.wait, Unset):
            wait = UNSET
        elif isinstance(self.wait, CaptureWaitPolicy):
            wait = self.wait.to_dict()
        else:
            wait = self.wait

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "render": render,
            }
        )
        if acknowledge_discontinuity is not UNSET:
            field_dict["acknowledge_discontinuity"] = acknowledge_discontinuity
        if wait is not UNSET:
            field_dict["wait"] = wait

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.capture_wait_policy import CaptureWaitPolicy

        d = dict(src_dict)
        render = InfoSourceRenderPatchRender(d.pop("render"))

        acknowledge_discontinuity = d.pop("acknowledge_discontinuity", UNSET)

        def _parse_wait(data: object) -> CaptureWaitPolicy | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                wait_type_0 = CaptureWaitPolicy.from_dict(data)

                return wait_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(CaptureWaitPolicy | None | Unset, data)

        wait = _parse_wait(d.pop("wait", UNSET))

        info_source_render_patch = cls(
            render=render,
            acknowledge_discontinuity=acknowledge_discontinuity,
            wait=wait,
        )

        return info_source_render_patch
