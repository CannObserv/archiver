from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..models.replication_command_out_state import ReplicationCommandOutState

T = TypeVar("T", bound="ReplicationCommandOut")


@_attrs_define
class ReplicationCommandOut:
    """One command to copy one version to one assignment's destination.

    Attributes:
        captured_at (datetime.datetime): UTC timestamp when that version was first captured, not when it was copied.
        closed_at (datetime.datetime | None): UTC timestamp when it was stored, failed, abandoned or skipped.
        command_id (str): Id of this command.
        destination (None | str): Path in the destination store. Null when it was skipped before one rendered.
        detail (None | str): More about `reason`, in words, if there is more.
        issued_at (datetime.datetime): UTC timestamp of the request.
        public_url (None | str): Where this copy landed. Null until `complete`.
        reason (None | str): Why it failed, was abandoned or skipped, or is being retried. An open vocabulary: show it,
            don't branch on every value.
        source_revision_id (str): The version it copies: `GET /source-revisions/{id}` reads it.
        state (ReplicationCommandOutState): `requested` is on its way; with a `reason`, an attempt failed and it is
            being retried. `complete` is stored at `public_url`. `failed` says why in `reason`; `abandoned` got no answer in
            time; `skipped` was refused before anything was sent.
    """

    captured_at: datetime.datetime
    closed_at: datetime.datetime | None
    command_id: str
    destination: None | str
    detail: None | str
    issued_at: datetime.datetime
    public_url: None | str
    reason: None | str
    source_revision_id: str
    state: ReplicationCommandOutState
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        captured_at = self.captured_at.isoformat()

        closed_at: None | str
        if isinstance(self.closed_at, datetime.datetime):
            closed_at = self.closed_at.isoformat()
        else:
            closed_at = self.closed_at

        command_id = self.command_id

        destination: None | str
        destination = self.destination

        detail: None | str
        detail = self.detail

        issued_at = self.issued_at.isoformat()

        public_url: None | str
        public_url = self.public_url

        reason: None | str
        reason = self.reason

        source_revision_id = self.source_revision_id

        state = self.state.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "captured_at": captured_at,
                "closed_at": closed_at,
                "command_id": command_id,
                "destination": destination,
                "detail": detail,
                "issued_at": issued_at,
                "public_url": public_url,
                "reason": reason,
                "source_revision_id": source_revision_id,
                "state": state,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        captured_at = isoparse(d.pop("captured_at"))

        def _parse_closed_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                closed_at_type_0 = isoparse(data)

                return closed_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        closed_at = _parse_closed_at(d.pop("closed_at"))

        command_id = d.pop("command_id")

        def _parse_destination(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        destination = _parse_destination(d.pop("destination"))

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        issued_at = isoparse(d.pop("issued_at"))

        def _parse_public_url(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        public_url = _parse_public_url(d.pop("public_url"))

        def _parse_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        reason = _parse_reason(d.pop("reason"))

        source_revision_id = d.pop("source_revision_id")

        state = ReplicationCommandOutState(d.pop("state"))

        replication_command_out = cls(
            captured_at=captured_at,
            closed_at=closed_at,
            command_id=command_id,
            destination=destination,
            detail=detail,
            issued_at=issued_at,
            public_url=public_url,
            reason=reason,
            source_revision_id=source_revision_id,
            state=state,
        )

        replication_command_out.additional_properties = d
        return replication_command_out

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
