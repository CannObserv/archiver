from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="ProcessingOutputOut")


@_attrs_define
class ProcessingOutputOut:
    """What the deciding ``processing_complete`` fact reported.

    Attributes:
        digest (None | str): `sha256:<hex>`; null when empty.
        empty (bool): A result with nothing stored, not a failure.
        media_type (str):
        processor_version (None | str): Reported, never part of the cache key.
        size_bytes (int):
        spec_fingerprint (None | str): Processor's fingerprint of the spec run.
        spec_schema_version (int | None):
        uri (None | str): Where Processor stored it; null when empty.
    """

    digest: None | str
    empty: bool
    media_type: str
    processor_version: None | str
    size_bytes: int
    spec_fingerprint: None | str
    spec_schema_version: int | None
    uri: None | str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        digest: None | str
        digest = self.digest

        empty = self.empty

        media_type = self.media_type

        processor_version: None | str
        processor_version = self.processor_version

        size_bytes = self.size_bytes

        spec_fingerprint: None | str
        spec_fingerprint = self.spec_fingerprint

        spec_schema_version: int | None
        spec_schema_version = self.spec_schema_version

        uri: None | str
        uri = self.uri

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "digest": digest,
                "empty": empty,
                "media_type": media_type,
                "processor_version": processor_version,
                "size_bytes": size_bytes,
                "spec_fingerprint": spec_fingerprint,
                "spec_schema_version": spec_schema_version,
                "uri": uri,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_digest(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        digest = _parse_digest(d.pop("digest"))

        empty = d.pop("empty")

        media_type = d.pop("media_type")

        def _parse_processor_version(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        processor_version = _parse_processor_version(d.pop("processor_version"))

        size_bytes = d.pop("size_bytes")

        def _parse_spec_fingerprint(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        spec_fingerprint = _parse_spec_fingerprint(d.pop("spec_fingerprint"))

        def _parse_spec_schema_version(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        spec_schema_version = _parse_spec_schema_version(d.pop("spec_schema_version"))

        def _parse_uri(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        uri = _parse_uri(d.pop("uri"))

        processing_output_out = cls(
            digest=digest,
            empty=empty,
            media_type=media_type,
            processor_version=processor_version,
            size_bytes=size_bytes,
            spec_fingerprint=spec_fingerprint,
            spec_schema_version=spec_schema_version,
            uri=uri,
        )

        processing_output_out.additional_properties = d
        return processing_output_out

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
