from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.replicate_now_out_outcome import ReplicateNowOutOutcome

if TYPE_CHECKING:
    from ..models.replication_command_out import ReplicationCommandOut


T = TypeVar("T", bound="ReplicateNowOut")


@_attrs_define
class ReplicateNowOut:
    """What ``replicate_now`` came to. The assignment stands either way.

    Attributes:
        code (None | str): Why it was refused: the codes `POST …/replicate` answers a 422 with.
        command (None | ReplicationCommandOut): The command issued, or the `skipped` row that records the refusal. Null
            when there was no version to consider.
        message (None | str): The refusal in words.
        outcome (ReplicateNowOutOutcome): `requested` issued `command`; `refused` copied nothing, and `code` says why.
    """

    code: None | str
    command: None | ReplicationCommandOut
    message: None | str
    outcome: ReplicateNowOutOutcome
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.replication_command_out import ReplicationCommandOut

        code: None | str
        code = self.code

        command: dict[str, Any] | None
        if isinstance(self.command, ReplicationCommandOut):
            command = self.command.to_dict()
        else:
            command = self.command

        message: None | str
        message = self.message

        outcome = self.outcome.value

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "code": code,
                "command": command,
                "message": message,
                "outcome": outcome,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.replication_command_out import ReplicationCommandOut

        d = dict(src_dict)

        def _parse_code(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        code = _parse_code(d.pop("code"))

        def _parse_command(data: object) -> None | ReplicationCommandOut:
            if data is None:
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                command_type_0 = ReplicationCommandOut.from_dict(data)

                return command_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ReplicationCommandOut, data)

        command = _parse_command(d.pop("command"))

        def _parse_message(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        message = _parse_message(d.pop("message"))

        outcome = ReplicateNowOutOutcome(d.pop("outcome"))

        replicate_now_out = cls(
            code=code,
            command=command,
            message=message,
            outcome=outcome,
        )

        replicate_now_out.additional_properties = d
        return replicate_now_out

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
