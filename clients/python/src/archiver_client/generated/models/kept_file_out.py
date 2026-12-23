from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

T = TypeVar("T", bound="KeptFileOut")


@_attrs_define
class KeptFileOut:
    """The raw file behind a revision, in the permanent store.

    Attributes:
        content_fingerprint (str): sha256 of the raw file, bare hex with no `sha256:` prefix. Not the revision's own
            `content_fingerprint`, which is of the extracted text.
        media_type (None | str): MIME type the origin served it as, if recorded.
        media_type_mismatch (None | str): How the served type contradicts the source URL's extension, naming both, e.g.
            a `.pdf` URL that answered `text/html`. A flag only: the file is kept either way. Null when they agree, or when
            either one names no kind of file.
        size_bytes (int | None): Size of the raw file, as the permanent store reported it, if recorded.
        uri (str): Where the permanent copy is: `gs://<bucket>/blobs/<sha256>.bin`.
    """

    content_fingerprint: str
    media_type: None | str
    media_type_mismatch: None | str
    size_bytes: int | None
    uri: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        content_fingerprint = self.content_fingerprint

        media_type: None | str
        media_type = self.media_type

        media_type_mismatch: None | str
        media_type_mismatch = self.media_type_mismatch

        size_bytes: int | None
        size_bytes = self.size_bytes

        uri = self.uri

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "content_fingerprint": content_fingerprint,
                "media_type": media_type,
                "media_type_mismatch": media_type_mismatch,
                "size_bytes": size_bytes,
                "uri": uri,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        content_fingerprint = d.pop("content_fingerprint")

        def _parse_media_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        media_type = _parse_media_type(d.pop("media_type"))

        def _parse_media_type_mismatch(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        media_type_mismatch = _parse_media_type_mismatch(d.pop("media_type_mismatch"))

        def _parse_size_bytes(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        size_bytes = _parse_size_bytes(d.pop("size_bytes"))

        uri = d.pop("uri")

        kept_file_out = cls(
            content_fingerprint=content_fingerprint,
            media_type=media_type,
            media_type_mismatch=media_type_mismatch,
            size_bytes=size_bytes,
            uri=uri,
        )

        kept_file_out.additional_properties = d
        return kept_file_out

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
