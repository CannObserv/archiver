from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..models.processing_request_out_output_inline_reason_type_0 import (
    ProcessingRequestOutOutputInlineReasonType0,
)
from ..models.processing_request_out_state import ProcessingRequestOutState

if TYPE_CHECKING:
    from ..models.process_input_out import ProcessInputOut
    from ..models.processing_output_out import ProcessingOutputOut
    from ..models.processing_request_out_spec import ProcessingRequestOutSpec


T = TypeVar("T", bound="ProcessingRequestOut")


@_attrs_define
class ProcessingRequestOut:
    """A processing request: what was asked, its latest command, and what came back.

    Attributes:
        attempt (int | None): The latest command's attempt number.
        closed_at (datetime.datetime | None):
        command_id (None | str): The latest command's id; null until sent.
        created_at (datetime.datetime):
        detail (None | str):
        info_source_id (str): The source the work concerns, derived from the inputs.
        inputs (list[ProcessInputOut]):
        issued_at (datetime.datetime | None):
        media_type (None | str):
        output (None | ProcessingOutputOut): Null until stored.
        output_inline (Any | None): A stored JSON output (an alignment) of at most 1 MiB, read and hash-checked: null
            otherwise, with `output_inline_reason` saying why.
        output_inline_reason (None | ProcessingRequestOutOutputInlineReasonType0): Why a stored, non-empty output isn't
            inline: `not_json` (an envelope), `too_large`, `reader_not_configured`, `unavailable` (the read failed). Null
            when inlined or when there is no output.
        processor (str):
        reason (None | str): Why it failed or was abandoned.
        request_id (str):
        spec (ProcessingRequestOutSpec): The spec as sent, whole.
        spec_fingerprint (str): co-core's fingerprint of `spec`, at the request.
        state (ProcessingRequestOutState): `queued` waits for a free slot (or for issuance to be on); `requested` is
            sent; the rest are closed. `stored` includes an empty outcome.
    """

    attempt: int | None
    closed_at: datetime.datetime | None
    command_id: None | str
    created_at: datetime.datetime
    detail: None | str
    info_source_id: str
    inputs: list[ProcessInputOut]
    issued_at: datetime.datetime | None
    media_type: None | str
    output: None | ProcessingOutputOut
    output_inline: Any | None
    output_inline_reason: None | ProcessingRequestOutOutputInlineReasonType0
    processor: str
    reason: None | str
    request_id: str
    spec: ProcessingRequestOutSpec
    spec_fingerprint: str
    state: ProcessingRequestOutState
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.processing_output_out import ProcessingOutputOut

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

        detail: None | str
        detail = self.detail

        info_source_id = self.info_source_id

        inputs = []
        for inputs_item_data in self.inputs:
            inputs_item = inputs_item_data.to_dict()
            inputs.append(inputs_item)

        issued_at: None | str
        if isinstance(self.issued_at, datetime.datetime):
            issued_at = self.issued_at.isoformat()
        else:
            issued_at = self.issued_at

        media_type: None | str
        media_type = self.media_type

        output: dict[str, Any] | None
        if isinstance(self.output, ProcessingOutputOut):
            output = self.output.to_dict()
        else:
            output = self.output

        output_inline: Any | None
        output_inline = self.output_inline

        output_inline_reason: None | str
        if isinstance(self.output_inline_reason, ProcessingRequestOutOutputInlineReasonType0):
            output_inline_reason = self.output_inline_reason.value
        else:
            output_inline_reason = self.output_inline_reason

        processor = self.processor

        reason: None | str
        reason = self.reason

        request_id = self.request_id

        spec = self.spec.to_dict()

        spec_fingerprint = self.spec_fingerprint

        state = self.state.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "attempt": attempt,
                "closed_at": closed_at,
                "command_id": command_id,
                "created_at": created_at,
                "detail": detail,
                "info_source_id": info_source_id,
                "inputs": inputs,
                "issued_at": issued_at,
                "media_type": media_type,
                "output": output,
                "output_inline": output_inline,
                "output_inline_reason": output_inline_reason,
                "processor": processor,
                "reason": reason,
                "request_id": request_id,
                "spec": spec,
                "spec_fingerprint": spec_fingerprint,
                "state": state,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.process_input_out import ProcessInputOut
        from ..models.processing_output_out import ProcessingOutputOut
        from ..models.processing_request_out_spec import ProcessingRequestOutSpec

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

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        info_source_id = d.pop("info_source_id")

        inputs = []
        _inputs = d.pop("inputs")
        for inputs_item_data in _inputs:
            inputs_item = ProcessInputOut.from_dict(inputs_item_data)

            inputs.append(inputs_item)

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

        def _parse_media_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        media_type = _parse_media_type(d.pop("media_type"))

        def _parse_output(data: object) -> None | ProcessingOutputOut:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                output_type_0 = ProcessingOutputOut.from_dict(data)

                return output_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProcessingOutputOut, data)

        output = _parse_output(d.pop("output"))

        def _parse_output_inline(data: object) -> Any | None:
            if data is None:
                return data
            return cast(Any | None, data)

        output_inline = _parse_output_inline(d.pop("output_inline"))

        def _parse_output_inline_reason(
            data: object,
        ) -> None | ProcessingRequestOutOutputInlineReasonType0:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                output_inline_reason_type_0 = ProcessingRequestOutOutputInlineReasonType0(data)

                return output_inline_reason_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProcessingRequestOutOutputInlineReasonType0, data)

        output_inline_reason = _parse_output_inline_reason(d.pop("output_inline_reason"))

        processor = d.pop("processor")

        def _parse_reason(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        reason = _parse_reason(d.pop("reason"))

        request_id = d.pop("request_id")

        spec = ProcessingRequestOutSpec.from_dict(d.pop("spec"))

        spec_fingerprint = d.pop("spec_fingerprint")

        state = ProcessingRequestOutState(d.pop("state"))

        processing_request_out = cls(
            attempt=attempt,
            closed_at=closed_at,
            command_id=command_id,
            created_at=created_at,
            detail=detail,
            info_source_id=info_source_id,
            inputs=inputs,
            issued_at=issued_at,
            media_type=media_type,
            output=output,
            output_inline=output_inline,
            output_inline_reason=output_inline_reason,
            processor=processor,
            reason=reason,
            request_id=request_id,
            spec=spec,
            spec_fingerprint=spec_fingerprint,
            state=state,
        )

        processing_request_out.additional_properties = d
        return processing_request_out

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
