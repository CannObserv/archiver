from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..models.media_preservation_out_state import MediaPreservationOutState
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.media_output_out import MediaOutputOut
    from ..models.media_preservation_out_destination_type_0 import (
        MediaPreservationOutDestinationType0,
    )
    from ..models.media_preservation_out_fetched_type_0_item import (
        MediaPreservationOutFetchedType0Item,
    )
    from ..models.media_preservation_out_tools_type_0 import MediaPreservationOutToolsType0


T = TypeVar("T", bound="MediaPreservationOut")


@_attrs_define
class MediaPreservationOut:
    """A media preservation: the request, its latest command, and what came back.

    Attributes:
        attempt (int | None): The latest command's attempt number.
        closed_at (datetime.datetime | None):
        command_id (None | str): The latest command's id; null until sent.
        created_at (datetime.datetime):
        destination (MediaPreservationOutDestinationType0 | None): The destination as sent: provider, alias, one stem
            per kept output.
        detail (None | str):
        fetched (list[MediaPreservationOutFetchedType0Item] | None): The files fetched, as the fact reported.
        info_item_id (str):
        info_source_id (str):
        issued_at (datetime.datetime | None):
        kind (None | str):
        outputs (list[MediaOutputOut]): One entry per requested output, in order.
        preservation_id (str):
        reason (None | str): Why it failed or was abandoned.
        refresh (bool):
        state (MediaPreservationOutState): `queued` waits for a free slot (or for issuance to be on); `requested` is
            sent; the rest are closed.
        tools (MediaPreservationOutToolsType0 | None): Tool versions the stored fact reported.
        url (str): The source URL fetched, as it was at the request.
        kind_mismatch (None | str | Unset): How the stored outputs contradict `kind`, or null: `full` stored as the
            other kind's media type, or `audio_track` not applicable (`source_is_audio`) under `video`. `full` is already
            filed under `kind`'s stem; this flags it.
    """

    attempt: int | None
    closed_at: datetime.datetime | None
    command_id: None | str
    created_at: datetime.datetime
    destination: MediaPreservationOutDestinationType0 | None
    detail: None | str
    fetched: list[MediaPreservationOutFetchedType0Item] | None
    info_item_id: str
    info_source_id: str
    issued_at: datetime.datetime | None
    kind: None | str
    outputs: list[MediaOutputOut]
    preservation_id: str
    reason: None | str
    refresh: bool
    state: MediaPreservationOutState
    tools: MediaPreservationOutToolsType0 | None
    url: str
    kind_mismatch: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.media_preservation_out_destination_type_0 import (
            MediaPreservationOutDestinationType0,
        )
        from ..models.media_preservation_out_tools_type_0 import MediaPreservationOutToolsType0

        attempt: int | None
        attempt = self.attempt

        closed_at: None | str
        if isinstance(self.closed_at, datetime.datetime):
            closed_at = self.closed_at.isoformat()
        else:
            closed_at = self.closed_at

        command_id: None | str
        command_id = self.command_id

        created_at = self.created_at.isoformat()

        destination: dict[str, Any] | None
        if isinstance(self.destination, MediaPreservationOutDestinationType0):
            destination = self.destination.to_dict()
        else:
            destination = self.destination

        detail: None | str
        detail = self.detail

        fetched: list[dict[str, Any]] | None
        if isinstance(self.fetched, list):
            fetched = []
            for fetched_type_0_item_data in self.fetched:
                fetched_type_0_item = fetched_type_0_item_data.to_dict()
                fetched.append(fetched_type_0_item)

        else:
            fetched = self.fetched

        info_item_id = self.info_item_id

        info_source_id = self.info_source_id

        issued_at: None | str
        if isinstance(self.issued_at, datetime.datetime):
            issued_at = self.issued_at.isoformat()
        else:
            issued_at = self.issued_at

        kind: None | str
        kind = self.kind

        outputs = []
        for outputs_item_data in self.outputs:
            outputs_item = outputs_item_data.to_dict()
            outputs.append(outputs_item)

        preservation_id = self.preservation_id

        reason: None | str
        reason = self.reason

        refresh = self.refresh

        state = self.state.value

        tools: dict[str, Any] | None
        if isinstance(self.tools, MediaPreservationOutToolsType0):
            tools = self.tools.to_dict()
        else:
            tools = self.tools

        url = self.url

        kind_mismatch: None | str | Unset
        if isinstance(self.kind_mismatch, Unset):
            kind_mismatch = UNSET
        else:
            kind_mismatch = self.kind_mismatch

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "attempt": attempt,
                "closed_at": closed_at,
                "command_id": command_id,
                "created_at": created_at,
                "destination": destination,
                "detail": detail,
                "fetched": fetched,
                "info_item_id": info_item_id,
                "info_source_id": info_source_id,
                "issued_at": issued_at,
                "kind": kind,
                "outputs": outputs,
                "preservation_id": preservation_id,
                "reason": reason,
                "refresh": refresh,
                "state": state,
                "tools": tools,
                "url": url,
            }
        )
        if kind_mismatch is not UNSET:
            field_dict["kind_mismatch"] = kind_mismatch

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.media_output_out import MediaOutputOut
        from ..models.media_preservation_out_destination_type_0 import (
            MediaPreservationOutDestinationType0,
        )
        from ..models.media_preservation_out_fetched_type_0_item import (
            MediaPreservationOutFetchedType0Item,
        )
        from ..models.media_preservation_out_tools_type_0 import MediaPreservationOutToolsType0

        d = dict(src_dict)

        def _parse_attempt(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        attempt = _parse_attempt(d.pop("attempt"))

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

        def _parse_command_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        command_id = _parse_command_id(d.pop("command_id"))

        created_at = isoparse(d.pop("created_at"))

        def _parse_destination(data: object) -> MediaPreservationOutDestinationType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                destination_type_0 = MediaPreservationOutDestinationType0.from_dict(data)

                return destination_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(MediaPreservationOutDestinationType0 | None, data)

        destination = _parse_destination(d.pop("destination"))

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        def _parse_fetched(data: object) -> list[MediaPreservationOutFetchedType0Item] | None:
            if data is None:
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                fetched_type_0 = []
                _fetched_type_0 = data
                for fetched_type_0_item_data in _fetched_type_0:
                    fetched_type_0_item = MediaPreservationOutFetchedType0Item.from_dict(
                        fetched_type_0_item_data
                    )

                    fetched_type_0.append(fetched_type_0_item)

                return fetched_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[MediaPreservationOutFetchedType0Item] | None, data)

        fetched = _parse_fetched(d.pop("fetched"))

        info_item_id = d.pop("info_item_id")

        info_source_id = d.pop("info_source_id")

        def _parse_issued_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                issued_at_type_0 = isoparse(data)

                return issued_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        issued_at = _parse_issued_at(d.pop("issued_at"))

        def _parse_kind(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        kind = _parse_kind(d.pop("kind"))

        outputs = []
        _outputs = d.pop("outputs")
        for outputs_item_data in _outputs:
            outputs_item = MediaOutputOut.from_dict(outputs_item_data)

            outputs.append(outputs_item)

        preservation_id = d.pop("preservation_id")

        def _parse_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        reason = _parse_reason(d.pop("reason"))

        refresh = d.pop("refresh")

        state = MediaPreservationOutState(d.pop("state"))

        def _parse_tools(data: object) -> MediaPreservationOutToolsType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                tools_type_0 = MediaPreservationOutToolsType0.from_dict(data)

                return tools_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(MediaPreservationOutToolsType0 | None, data)

        tools = _parse_tools(d.pop("tools"))

        url = d.pop("url")

        def _parse_kind_mismatch(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kind_mismatch = _parse_kind_mismatch(d.pop("kind_mismatch", UNSET))

        media_preservation_out = cls(
            attempt=attempt,
            closed_at=closed_at,
            command_id=command_id,
            created_at=created_at,
            destination=destination,
            detail=detail,
            fetched=fetched,
            info_item_id=info_item_id,
            info_source_id=info_source_id,
            issued_at=issued_at,
            kind=kind,
            outputs=outputs,
            preservation_id=preservation_id,
            reason=reason,
            refresh=refresh,
            state=state,
            tools=tools,
            url=url,
            kind_mismatch=kind_mismatch,
        )

        media_preservation_out.additional_properties = d
        return media_preservation_out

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
