from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.media_output_out_status_type_0 import MediaOutputOutStatusType0
from ..types import UNSET, Unset

T = TypeVar("T", bound="MediaOutputOut")


@_attrs_define
class MediaOutputOut:
    """One requested output; every field but ``output`` is null until a fact reports it.

    Attributes:
        content_fingerprint (None | str): sha256 of the stored bytes.
        detail (None | str):
        media_type (None | str):
        method (None | str): How it was made, e.g. `copied`, `encoded`.
        output (str):
        public_url (None | str):
        reason (None | str):
        size_bytes (int | None):
        source_sha256 (None | str): sha256 of the fetched file it came from.
        status (MediaOutputOutStatusType0 | None): As Replicator reported it, or null while no fact has.
        uri (None | str): Where the bytes are stored.
        kept_uri (None | str | Unset): The output's copy in Replicator's permanent store
            (`gs://<bucket>/blobs/<sha256>.bin`), as reported, or null when none was kept. Independent of `status`: a
            `failed` output whose destination copy failed may still have one.
    """

    content_fingerprint: None | str
    detail: None | str
    media_type: None | str
    method: None | str
    output: str
    public_url: None | str
    reason: None | str
    size_bytes: int | None
    source_sha256: None | str
    status: MediaOutputOutStatusType0 | None
    uri: None | str
    kept_uri: None | str | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        content_fingerprint: None | str
        content_fingerprint = self.content_fingerprint

        detail: None | str
        detail = self.detail

        media_type: None | str
        media_type = self.media_type

        method: None | str
        method = self.method

        output = self.output

        public_url: None | str
        public_url = self.public_url

        reason: None | str
        reason = self.reason

        size_bytes: int | None
        size_bytes = self.size_bytes

        source_sha256: None | str
        source_sha256 = self.source_sha256

        status: None | str
        if isinstance(self.status, MediaOutputOutStatusType0):
            status = self.status.value
        else:
            status = self.status

        uri: None | str
        uri = self.uri

        kept_uri: None | str | Unset
        if isinstance(self.kept_uri, Unset):
            kept_uri = UNSET
        else:
            kept_uri = self.kept_uri

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "content_fingerprint": content_fingerprint,
                "detail": detail,
                "media_type": media_type,
                "method": method,
                "output": output,
                "public_url": public_url,
                "reason": reason,
                "size_bytes": size_bytes,
                "source_sha256": source_sha256,
                "status": status,
                "uri": uri,
            }
        )
        if kept_uri is not UNSET:
            field_dict["kept_uri"] = kept_uri

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)

        def _parse_content_fingerprint(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        content_fingerprint = _parse_content_fingerprint(d.pop("content_fingerprint"))

        def _parse_detail(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        detail = _parse_detail(d.pop("detail"))

        def _parse_media_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        media_type = _parse_media_type(d.pop("media_type"))

        def _parse_method(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        method = _parse_method(d.pop("method"))

        output = d.pop("output")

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

        def _parse_size_bytes(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        size_bytes = _parse_size_bytes(d.pop("size_bytes"))

        def _parse_source_sha256(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        source_sha256 = _parse_source_sha256(d.pop("source_sha256"))

        def _parse_status(data: object) -> MediaOutputOutStatusType0 | None:
            if data is None:
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                status_type_0 = MediaOutputOutStatusType0(data)

                return status_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(MediaOutputOutStatusType0 | None, data)

        status = _parse_status(d.pop("status"))

        def _parse_uri(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        uri = _parse_uri(d.pop("uri"))

        def _parse_kept_uri(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        kept_uri = _parse_kept_uri(d.pop("kept_uri", UNSET))

        media_output_out = cls(
            content_fingerprint=content_fingerprint,
            detail=detail,
            media_type=media_type,
            method=method,
            output=output,
            public_url=public_url,
            reason=reason,
            size_bytes=size_bytes,
            source_sha256=source_sha256,
            status=status,
            uri=uri,
            kept_uri=kept_uri,
        )

        media_output_out.additional_properties = d
        return media_output_out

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
