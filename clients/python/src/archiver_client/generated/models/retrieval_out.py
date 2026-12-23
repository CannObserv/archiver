from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..models.retrieval_out_state import RetrievalOutState

if TYPE_CHECKING:
    from ..models.kept_file_out import KeptFileOut


T = TypeVar("T", bound="RetrievalOut")


@_attrs_define
class RetrievalOut:
    """One fetch of an item's active source, and what became of it.

    Attributes:
        closed_at (datetime.datetime | None): UTC timestamp when it was kept, failed, abandoned or superseded.
        command_id (None | str): The latest check command sent for it. Null until sent, and when a scheduled check
            answered first.
        created_at (datetime.datetime): UTC timestamp of the request.
        detail (None | str): More about `reason`, in words, if there is more.
        file (KeptFileOut | None): The raw file it kept. Null until `kept`.
        http_status (int | None): The status the origin answered with, when a failed fetch had one.
        info_item_id (str): ULID of the InfoItem it is for.
        info_source_id (str): ULID of the source that was active when it was asked for.
        issued_at (datetime.datetime | None): UTC timestamp when it was last sent.
        next_attempt_at (datetime.datetime | None): A refused one is not sent again before this UTC timestamp.
        reason (None | str): Why it failed or was abandoned. On a `queued` one, why Watcher last refused it. An open
            vocabulary: show it, don't branch on every value.
        retrieval_id (str): ULID of this retrieval.
        retrieved_at (datetime.datetime | None): UTC timestamp when its revision was recorded.
        source_revision_id (None | str): The revision that answered it: `GET /source-revisions/{id}` reads it.
        state (RetrievalOutState): `queued` waits to be sent; `requested` is sent; `retrieved` has its revision, and its
            bytes are on their way to the permanent store; `kept` is done. `failed` says why in `reason`; `abandoned` got no
            answer in time; `superseded` means the item left the source first.
    """

    closed_at: datetime.datetime | None
    command_id: None | str
    created_at: datetime.datetime
    detail: None | str
    file: KeptFileOut | None
    http_status: int | None
    info_item_id: str
    info_source_id: str
    issued_at: datetime.datetime | None
    next_attempt_at: datetime.datetime | None
    reason: None | str
    retrieval_id: str
    retrieved_at: datetime.datetime | None
    source_revision_id: None | str
    state: RetrievalOutState
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.kept_file_out import KeptFileOut

        closed_at: None | str
        if isinstance(self.closed_at, datetime.datetime):
            closed_at = self.closed_at.isoformat()
        else:
            closed_at = self.closed_at

        command_id: None | str
        command_id = self.command_id

        created_at = self.created_at.isoformat()

        detail: None | str
        detail = self.detail

        file: dict[str, Any] | None
        if isinstance(self.file, KeptFileOut):
            file = self.file.to_dict()
        else:
            file = self.file

        http_status: int | None
        http_status = self.http_status

        info_item_id = self.info_item_id

        info_source_id = self.info_source_id

        issued_at: None | str
        if isinstance(self.issued_at, datetime.datetime):
            issued_at = self.issued_at.isoformat()
        else:
            issued_at = self.issued_at

        next_attempt_at: None | str
        if isinstance(self.next_attempt_at, datetime.datetime):
            next_attempt_at = self.next_attempt_at.isoformat()
        else:
            next_attempt_at = self.next_attempt_at

        reason: None | str
        reason = self.reason

        retrieval_id = self.retrieval_id

        retrieved_at: None | str
        if isinstance(self.retrieved_at, datetime.datetime):
            retrieved_at = self.retrieved_at.isoformat()
        else:
            retrieved_at = self.retrieved_at

        source_revision_id: None | str
        source_revision_id = self.source_revision_id

        state = self.state.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "closed_at": closed_at,
                "command_id": command_id,
                "created_at": created_at,
                "detail": detail,
                "file": file,
                "http_status": http_status,
                "info_item_id": info_item_id,
                "info_source_id": info_source_id,
                "issued_at": issued_at,
                "next_attempt_at": next_attempt_at,
                "reason": reason,
                "retrieval_id": retrieval_id,
                "retrieved_at": retrieved_at,
                "source_revision_id": source_revision_id,
                "state": state,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.kept_file_out import KeptFileOut

        d = dict(src_dict)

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

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        def _parse_file(data: object) -> KeptFileOut | None:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                file_type_0 = KeptFileOut.from_dict(data)

                return file_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(KeptFileOut | None, data)

        file = _parse_file(d.pop("file"))

        def _parse_http_status(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        http_status = _parse_http_status(d.pop("http_status"))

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

        def _parse_next_attempt_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                next_attempt_at_type_0 = isoparse(data)

                return next_attempt_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        next_attempt_at = _parse_next_attempt_at(d.pop("next_attempt_at"))

        def _parse_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        reason = _parse_reason(d.pop("reason"))

        retrieval_id = d.pop("retrieval_id")

        def _parse_retrieved_at(data: object) -> datetime.datetime | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                retrieved_at_type_0 = isoparse(data)

                return retrieved_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None, data)

        retrieved_at = _parse_retrieved_at(d.pop("retrieved_at"))

        def _parse_source_revision_id(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        source_revision_id = _parse_source_revision_id(d.pop("source_revision_id"))

        state = RetrievalOutState(d.pop("state"))

        retrieval_out = cls(
            closed_at=closed_at,
            command_id=command_id,
            created_at=created_at,
            detail=detail,
            file=file,
            http_status=http_status,
            info_item_id=info_item_id,
            info_source_id=info_source_id,
            issued_at=issued_at,
            next_attempt_at=next_attempt_at,
            reason=reason,
            retrieval_id=retrieval_id,
            retrieved_at=retrieved_at,
            source_revision_id=source_revision_id,
            state=state,
        )

        retrieval_out.additional_properties = d
        return retrieval_out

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
