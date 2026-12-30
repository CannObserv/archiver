from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

if TYPE_CHECKING:
    from ..models.kept_file_out import KeptFileOut


T = TypeVar("T", bound="SourceVersionOut")


@_attrs_define
class SourceVersionOut:
    """One saved version of a source, in its list (archiver#745).

    ``GET /source-revisions/{id}`` reads the rest. The temporary cache address is not
    here: nothing outside the host can open it.

        Attributes:
            captured_at (datetime.datetime): When this version was first captured (UTC). A later return to it is not shown.
            content_fingerprint (str): `sha256:<64 hex chars>` of what the source's specs extract: the text, or under
                `raw_bytes` the file itself.
            content_media_type (None | str): MIME type of what the specs extract, if recorded.
            content_size_bytes (int | None): Size in bytes of what the specs extract, if recorded.
            current (bool): Whether this is what the source served when it was last fetched. True of one version, and not
                always the newest: a page can change back to an older one.
            file (KeptFileOut | None): The raw file, once it is in the permanent store. Null until then.
            info_source_id (str): ULID of the InfoSource it was captured from.
            public_urls (list[str]): Every public address this version was copied to, first copied first; [] when it never
                was. Includes copies made under an assignment that is now deactivated.
            source_media_type (None | str): MIME type the site served, e.g. `application/pdf`, if recorded.
            source_revision_id (str): ULID identifying this version.
    """

    captured_at: datetime.datetime
    content_fingerprint: str
    content_media_type: None | str
    content_size_bytes: int | None
    current: bool
    file: KeptFileOut | None
    info_source_id: str
    public_urls: list[str]
    source_media_type: None | str
    source_revision_id: str
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.kept_file_out import KeptFileOut

        captured_at = self.captured_at.isoformat()

        content_fingerprint = self.content_fingerprint

        content_media_type: None | str
        content_media_type = self.content_media_type

        content_size_bytes: int | None
        content_size_bytes = self.content_size_bytes

        current = self.current

        file: dict[str, Any] | None
        if isinstance(self.file, KeptFileOut):
            file = self.file.to_dict()
        else:
            file = self.file

        info_source_id = self.info_source_id

        public_urls = self.public_urls

        source_media_type: None | str
        source_media_type = self.source_media_type

        source_revision_id = self.source_revision_id

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "captured_at": captured_at,
                "content_fingerprint": content_fingerprint,
                "content_media_type": content_media_type,
                "content_size_bytes": content_size_bytes,
                "current": current,
                "file": file,
                "info_source_id": info_source_id,
                "public_urls": public_urls,
                "source_media_type": source_media_type,
                "source_revision_id": source_revision_id,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.kept_file_out import KeptFileOut

        d = dict(src_dict)
        captured_at = isoparse(d.pop("captured_at"))

        content_fingerprint = d.pop("content_fingerprint")

        def _parse_content_media_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        content_media_type = _parse_content_media_type(d.pop("content_media_type"))

        def _parse_content_size_bytes(data: object) -> int | None:
            if data is None:
                return data
            return cast(int | None, data)

        content_size_bytes = _parse_content_size_bytes(d.pop("content_size_bytes"))

        current = d.pop("current")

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

        info_source_id = d.pop("info_source_id")

        public_urls = cast(list[str], d.pop("public_urls"))

        def _parse_source_media_type(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        source_media_type = _parse_source_media_type(d.pop("source_media_type"))

        source_revision_id = d.pop("source_revision_id")

        source_version_out = cls(
            captured_at=captured_at,
            content_fingerprint=content_fingerprint,
            content_media_type=content_media_type,
            content_size_bytes=content_size_bytes,
            current=current,
            file=file,
            info_source_id=info_source_id,
            public_urls=public_urls,
            source_media_type=source_media_type,
            source_revision_id=source_revision_id,
        )

        source_version_out.additional_properties = d
        return source_version_out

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
