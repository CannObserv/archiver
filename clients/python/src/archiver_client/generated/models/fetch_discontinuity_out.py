from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

T = TypeVar("T", bound="FetchDiscontinuityOut")


@_attrs_define
class FetchDiscontinuityOut:
    """One acknowledged change to how a source is fetched (archiver#567).

    A render flip or a user-agent change moves the bytes stored for the same URL,
    so the first revision after it may differ because of the change, not the page.

        Attributes:
            after_value (None | str): The value after. For user_agent, null is Watcher's default; for wait, null is no
                condition and a condition is compact JSON with sorted keys.
            before_value (None | str): The value before. For user_agent, null is Watcher's default; for wait, null is no
                condition and a condition is compact JSON with sorted keys.
            changed_at (datetime.datetime): When the change was saved (UTC): the save transaction's start. A fetch issued
                before it used the old settings.
            changed_by (None | str): ULID of the app user who saved it (a key's owner on the API); null if unknown.
            changed_by_key (None | str): ULID of the API key that saved it; null for a dashboard save.
            domain_name (None | str): The host whose Domain save moved this source; null for a source save.
            fetch_discontinuity_id (str): ULID of this record.
            field (str): What moved: render (the render mode), wait (the browser wait condition, archiver#615) or user_agent
                (the resolved user-agent, archiver#376). An open string: a caller tolerates a value it doesn't know.
            info_source_id (str): ULID of the InfoSource whose fetch changed.
            surface (str): How it was saved: api, dashboard, or backfill (a row written by hand from the log). An open
                string: a caller tolerates a value it doesn't know.
    """

    after_value: None | str
    before_value: None | str
    changed_at: datetime.datetime
    changed_by: None | str
    changed_by_key: None | str
    domain_name: None | str
    fetch_discontinuity_id: str
    field: str
    info_source_id: str
    surface: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        after_value: None | str
        after_value = self.after_value

        before_value: None | str
        before_value = self.before_value

        changed_at = self.changed_at.isoformat()

        changed_by: None | str
        changed_by = self.changed_by

        changed_by_key: None | str
        changed_by_key = self.changed_by_key

        domain_name: None | str
        domain_name = self.domain_name

        fetch_discontinuity_id = self.fetch_discontinuity_id

        field = self.field

        info_source_id = self.info_source_id

        surface = self.surface

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "after_value": after_value,
                "before_value": before_value,
                "changed_at": changed_at,
                "changed_by": changed_by,
                "changed_by_key": changed_by_key,
                "domain_name": domain_name,
                "fetch_discontinuity_id": fetch_discontinuity_id,
                "field": field,
                "info_source_id": info_source_id,
                "surface": surface,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_after_value(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        after_value = _parse_after_value(d.pop("after_value"))

        def _parse_before_value(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        before_value = _parse_before_value(d.pop("before_value"))

        changed_at = isoparse(d.pop("changed_at"))

        def _parse_changed_by(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        changed_by = _parse_changed_by(d.pop("changed_by"))

        def _parse_changed_by_key(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        changed_by_key = _parse_changed_by_key(d.pop("changed_by_key"))

        def _parse_domain_name(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        domain_name = _parse_domain_name(d.pop("domain_name"))

        fetch_discontinuity_id = d.pop("fetch_discontinuity_id")

        field = d.pop("field")

        info_source_id = d.pop("info_source_id")

        surface = d.pop("surface")

        fetch_discontinuity_out = cls(
            after_value=after_value,
            before_value=before_value,
            changed_at=changed_at,
            changed_by=changed_by,
            changed_by_key=changed_by_key,
            domain_name=domain_name,
            fetch_discontinuity_id=fetch_discontinuity_id,
            field=field,
            info_source_id=info_source_id,
            surface=surface,
        )

        fetch_discontinuity_out.additional_properties = d
        return fetch_discontinuity_out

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
