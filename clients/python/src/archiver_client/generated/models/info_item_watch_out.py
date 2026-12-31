from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

T = TypeVar("T", bound="InfoItemWatchOut")


@_attrs_define
class InfoItemWatchOut:
    """How an item's watching goes (archiver#745): Status, and what it is read from.

    What Watcher last reported, as Archiver stored it. Reading it asks Watcher nothing.

        Attributes:
            applied_active (bool | None): Whether Watcher is checking it on a schedule. Null before its first report.
                Differs from `watch_active` while a change is on its way.
            applied_interval (None | str): The interval Watcher last said it is using, its own default included: with
                `interval` null this still names one, e.g. `1d`. When both are set, they differ while a change is on its way, or
                if Watcher couldn't use the one asked for. Null before its first report, or if it couldn't report one.
            health (None | str): What Watcher says about its last check. An open vocabulary: only `ok` means healthy. Null
                or `unknown` means no check has finished. On an item that isn't being checked it is from its last fetch, which
                can be old: read `status` first.
            health_reason (None | str): Why the last check failed, e.g. `http_status`, if Watcher said. An open vocabulary:
                show it, don't branch on every value.
            health_status_code (int | None): The HTTP status the site answered with, when `health_reason` is `http_status`.
            interval (None | str): The interval Archiver asks for, e.g. `1d`, wherever it was set. Null: none is set, and
                Watcher uses its own default.
            interval_source (None | str): Where `interval` was set: `profile` (the item's temporal profile), `item` (its
                `watch_spec`) or `domain` (its host's default). Null when `interval` is.
            last_attempt_at (datetime.datetime | None): When Watcher last tried to check it (UTC), whether or not that
                worked.
            last_changed_at (datetime.datetime | None): When the newest version of its current source was first captured
                (UTC). A page that changes back to an earlier version doesn't move it. Null before the first.
            last_full_fetch_at (datetime.datetime | None): When the site last sent the content itself (UTC).
            last_observed_at (datetime.datetime | None): When a check last succeeded (UTC), including one the site answered
                with "not modified".
            reported_at (datetime.datetime | None): When Watcher sent the report these come from (UTC). Null before the
                first.
            status (str): One word, the dashboard's own. Being checked: `ok`; `unhealthy` (see `health`); `no_status`,
                Watcher has never reported on it; `unchecked`, Watcher has it and no check has finished. Not being checked:
                `not_watched`; `retrieval_failed`, not watched and its last retrieval failed; `not_watching`, nothing to fetch;
                `host_paused`; `host_archived`; `archived`. A later release may add one.
    """

    applied_active: bool | None
    applied_interval: None | str
    health: None | str
    health_reason: None | str
    health_status_code: int | None
    interval: None | str
    interval_source: None | str
    last_attempt_at: datetime.datetime | None
    last_changed_at: datetime.datetime | None
    last_full_fetch_at: datetime.datetime | None
    last_observed_at: datetime.datetime | None
    reported_at: datetime.datetime | None
    status: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        applied_active: bool | None
        applied_active = self.applied_active

        applied_interval: None | str
        applied_interval = self.applied_interval

        health: None | str
        health = self.health

        health_reason: None | str
        health_reason = self.health_reason

        health_status_code: int | None
        health_status_code = self.health_status_code

        interval: None | str
        interval = self.interval

        interval_source: None | str
        interval_source = self.interval_source

        last_attempt_at: None | str
        if isinstance(self.last_attempt_at, datetime.datetime):
            last_attempt_at = self.last_attempt_at.isoformat()
        else:
            last_attempt_at = self.last_attempt_at

        last_changed_at: None | str
        if isinstance(self.last_changed_at, datetime.datetime):
            last_changed_at = self.last_changed_at.isoformat()
        else:
            last_changed_at = self.last_changed_at

        last_full_fetch_at: None | str
        if isinstance(self.last_full_fetch_at, datetime.datetime):
            last_full_fetch_at = self.last_full_fetch_at.isoformat()
        else:
            last_full_fetch_at = self.last_full_fetch_at

        last_observed_at: None | str
        if isinstance(self.last_observed_at, datetime.datetime):
            last_observed_at = self.last_observed_at.isoformat()
        else:
            last_observed_at = self.last_observed_at

        reported_at: None | str
        if isinstance(self.reported_at, datetime.datetime):
            reported_at = self.reported_at.isoformat()
        else:
            reported_at = self.reported_at

        status = self.status

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "applied_active": applied_active,
                "applied_interval": applied_interval,
                "health": health,
                "health_reason": health_reason,
                "health_status_code": health_status_code,
                "interval": interval,
                "interval_source": interval_source,
                "last_attempt_at": last_attempt_at,
                "last_changed_at": last_changed_at,
                "last_full_fetch_at": last_full_fetch_at,
                "last_observed_at": last_observed_at,
                "reported_at": reported_at,
                "status": status,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_applied_active(data: object) -> bool | None:
            if data is None:
                return data
            return cast(bool | None, data)

        applied_active = _parse_applied_active(d.pop("applied_active"))

        def _parse_applied_interval(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        applied_interval = _parse_applied_interval(d.pop("applied_interval"))

        def _parse_health(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        health = _parse_health(d.pop("health"))

        def _parse_health_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        health_reason = _parse_health_reason(d.pop("health_reason"))

        def _parse_health_status_code(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        health_status_code = _parse_health_status_code(d.pop("health_status_code"))

        def _parse_interval(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        interval = _parse_interval(d.pop("interval"))

        def _parse_interval_source(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        interval_source = _parse_interval_source(d.pop("interval_source"))

        def _parse_last_attempt_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_attempt_at_type_0 = isoparse(data)

                return last_attempt_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_attempt_at = _parse_last_attempt_at(d.pop("last_attempt_at"))

        def _parse_last_changed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_changed_at_type_0 = isoparse(data)

                return last_changed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_changed_at = _parse_last_changed_at(d.pop("last_changed_at"))

        def _parse_last_full_fetch_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_full_fetch_at_type_0 = isoparse(data)

                return last_full_fetch_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_full_fetch_at = _parse_last_full_fetch_at(d.pop("last_full_fetch_at"))

        def _parse_last_observed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                last_observed_at_type_0 = isoparse(data)

                return last_observed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        last_observed_at = _parse_last_observed_at(d.pop("last_observed_at"))

        def _parse_reported_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                reported_at_type_0 = isoparse(data)

                return reported_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        reported_at = _parse_reported_at(d.pop("reported_at"))

        status = d.pop("status")

        info_item_watch_out = cls(
            applied_active=applied_active,
            applied_interval=applied_interval,
            health=health,
            health_reason=health_reason,
            health_status_code=health_status_code,
            interval=interval,
            interval_source=interval_source,
            last_attempt_at=last_attempt_at,
            last_changed_at=last_changed_at,
            last_full_fetch_at=last_full_fetch_at,
            last_observed_at=last_observed_at,
            reported_at=reported_at,
            status=status,
        )

        info_item_watch_out.additional_properties = d
        return info_item_watch_out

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
