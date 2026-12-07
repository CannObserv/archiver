from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.info_source_out_capture_policy_type_0 import InfoSourceOutCapturePolicyType0
    from ..models.info_source_out_source_specs_item import InfoSourceOutSourceSpecsItem
    from ..models.info_source_out_wait_type_0 import InfoSourceOutWaitType0


T = TypeVar("T", bound="InfoSourceOut")


@_attrs_define
class InfoSourceOut:
    """Projection of an info_sources row.

    Attributes:
        created_at (datetime.datetime): UTC timestamp when the InfoSource was created.
        domain_name (None | str): Hostname derived from URL; references the domains table.
        info_source_id (str): ULID identifying this InfoSource.
        source_specs (list[InfoSourceOutSourceSpecsItem]): Ordered list of extraction specs.
        url (str): URL to fetch.
        capture_policy (InfoSourceOutCapturePolicyType0 | None | Unset): What a viewport capture of this source sends
            (viewport, full_page, wait) and whether each new revision triggers one (on_revision). null = no policy: an on-
            demand capture uses 1280x800, full page, no wait, and no revision triggers one (archiver#380). As stored: a
            CapturePolicy with every default filled.
        render (str | Unset): How this source's content.fetch is carried out (archiver#379): http, a plain request, or
            browser, which Replicator loads in its confined renderer and stores as the DOM at the load event. Use browser
            only for a source that serves HTML: Replicator closes a download or a non-HTML document not_fetchable. Announced
            on info.registry, http as null. preview-extraction and fetch-and-render fetch over HTTP only, so on a browser
            source they can show the empty shell the mode exists to avoid. Default: 'http'.
        wait (InfoSourceOutWaitType0 | None | Unset): What a browser fetch waits for after the load event before
            Replicator stores the DOM (archiver#615): networkidle; selector with a non-blank CSS selector; or delay with
            seconds, over 0 and at most 30. null = no condition: the DOM is stored at load. Only beside render browser. A
            condition unmet within Replicator's bound fails that check (wait_timeout) and stores nothing, so a slow page
            reads as a failed check, never a false revision. For a page that renders after load, a selector on an element
            that exists only once it has rendered is the precise choice.
    """

    created_at: datetime.datetime
    domain_name: None | str
    info_source_id: str
    source_specs: list[InfoSourceOutSourceSpecsItem]
    url: str
    capture_policy: InfoSourceOutCapturePolicyType0 | None | Unset = UNSET
    render: str | Unset = "http"
    wait: InfoSourceOutWaitType0 | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.info_source_out_capture_policy_type_0 import InfoSourceOutCapturePolicyType0
        from ..models.info_source_out_wait_type_0 import InfoSourceOutWaitType0

        created_at = self.created_at.isoformat()

        domain_name: None | str
        domain_name = self.domain_name

        info_source_id = self.info_source_id

        source_specs = []
        for source_specs_item_data in self.source_specs:
            source_specs_item = source_specs_item_data.to_dict()
            source_specs.append(source_specs_item)

        url = self.url

        capture_policy: dict[str, Any] | None | Unset
        if isinstance(self.capture_policy, Unset):
            capture_policy = UNSET
        elif isinstance(self.capture_policy, InfoSourceOutCapturePolicyType0):
            capture_policy = self.capture_policy.to_dict()
        else:
            capture_policy = self.capture_policy

        render = self.render

        wait: dict[str, Any] | None | Unset
        if isinstance(self.wait, Unset):
            wait = UNSET
        elif isinstance(self.wait, InfoSourceOutWaitType0):
            wait = self.wait.to_dict()
        else:
            wait = self.wait

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "domain_name": domain_name,
                "info_source_id": info_source_id,
                "source_specs": source_specs,
                "url": url,
            }
        )
        if capture_policy is not UNSET:
            field_dict["capture_policy"] = capture_policy
        if render is not UNSET:
            field_dict["render"] = render
        if wait is not UNSET:
            field_dict["wait"] = wait

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.info_source_out_capture_policy_type_0 import InfoSourceOutCapturePolicyType0
        from ..models.info_source_out_source_specs_item import InfoSourceOutSourceSpecsItem
        from ..models.info_source_out_wait_type_0 import InfoSourceOutWaitType0

        d = dict(src_dict)
        created_at = isoparse(d.pop("created_at"))

        def _parse_domain_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        domain_name = _parse_domain_name(d.pop("domain_name"))

        info_source_id = d.pop("info_source_id")

        source_specs = []
        _source_specs = d.pop("source_specs")
        for source_specs_item_data in _source_specs:
            source_specs_item = InfoSourceOutSourceSpecsItem.from_dict(source_specs_item_data)

            source_specs.append(source_specs_item)

        url = d.pop("url")

        def _parse_capture_policy(data: object) -> InfoSourceOutCapturePolicyType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                capture_policy_type_0 = InfoSourceOutCapturePolicyType0.from_dict(data)

                return capture_policy_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(InfoSourceOutCapturePolicyType0 | None | Unset, data)

        capture_policy = _parse_capture_policy(d.pop("capture_policy", UNSET))

        render = d.pop("render", UNSET)

        def _parse_wait(data: object) -> InfoSourceOutWaitType0 | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                wait_type_0 = InfoSourceOutWaitType0.from_dict(data)

                return wait_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(InfoSourceOutWaitType0 | None | Unset, data)

        wait = _parse_wait(d.pop("wait", UNSET))

        info_source_out = cls(
            created_at=created_at,
            domain_name=domain_name,
            info_source_id=info_source_id,
            source_specs=source_specs,
            url=url,
            capture_policy=capture_policy,
            render=render,
            wait=wait,
        )

        info_source_out.additional_properties = d
        return info_source_out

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
