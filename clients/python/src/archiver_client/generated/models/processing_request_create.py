from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define

from ..models.processing_request_create_processor import ProcessingRequestCreateProcessor
from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.processing_request_create_spec_type_0 import ProcessingRequestCreateSpecType0


T = TypeVar("T", bound="ProcessingRequestCreate")


@_attrs_define
class ProcessingRequestCreate:
    """Request body for ``POST /processing-requests``.

    Attributes:
        inputs (list[str]): Digests, bare hex or `sha256:<hex>`, in order. `audio_features`: one, the
            `content_fingerprint` of a stored `analysis-audio/1` output. `align`: two, reference then target, each the
            `output.digest` of a stored `audio_features` request. Archiver derives every store URI; none is taken.
        processor (ProcessingRequestCreateProcessor): `audio_features`: the speech envelope of one analysis copy.
            `align`: per-Segment offsets between two envelopes. `extract` is Watcher's and is not offered.
        spec (None | ProcessingRequestCreateSpecType0 | Unset): The processor's spec (co-core `FeaturesSpec` /
            `AlignSpec`), integers only. Omitted fields take their defaults; it is sent, and stored, whole.
    """

    inputs: list[str]
    processor: ProcessingRequestCreateProcessor
    spec: None | ProcessingRequestCreateSpecType0 | Unset = UNSET

    def to_dict(self) -> dict[str, Any]:
        from ..models.processing_request_create_spec_type_0 import ProcessingRequestCreateSpecType0

        inputs = self.inputs

        processor = self.processor.value

        spec: dict[str, Any] | None | Unset
        if isinstance(self.spec, Unset):
            spec = UNSET
        elif isinstance(self.spec, ProcessingRequestCreateSpecType0):
            spec = self.spec.to_dict()
        else:
            spec = self.spec

        field_dict: dict[str, Any] = {}

        field_dict.update(
            {
                "inputs": inputs,
                "processor": processor,
            }
        )
        if spec is not UNSET:
            field_dict["spec"] = spec

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.processing_request_create_spec_type_0 import ProcessingRequestCreateSpecType0

        d = dict(src_dict)
        inputs = cast(list[str], d.pop("inputs"))

        processor = ProcessingRequestCreateProcessor(d.pop("processor"))

        def _parse_spec(data: object) -> None | ProcessingRequestCreateSpecType0 | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                spec_type_0 = ProcessingRequestCreateSpecType0.from_dict(data)

                return spec_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(None | ProcessingRequestCreateSpecType0 | Unset, data)

        spec = _parse_spec(d.pop("spec", UNSET))

        processing_request_create = cls(
            inputs=inputs,
            processor=processor,
            spec=spec,
        )

        return processing_request_create
