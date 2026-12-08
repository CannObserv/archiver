from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypeVar

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..models.selector_candidate_out_algorithm import SelectorCandidateOutAlgorithm

T = TypeVar("T", bound="SelectorCandidateOut")


@_attrs_define
class SelectorCandidateOut:
    """One ranked selector candidate.

    Attributes:
        algorithm (SelectorCandidateOutAlgorithm): The `extraction.algorithm` to pair `selector` with. The body's media
            type decides it: `css` for HTML, `xpath` for XML (RSS and Atom included), `jsonpath` for JSON, `full_page` for
            PDF, CSV and XLSX.
        sample_text (str): The matched text, as the extractor chunks it (truncated to 200 chars; for `full_page`, 200
            chars around the match).
        selector (str): The SourceSpec's `extraction.selector`: a CSS selector, an XPath or an RFC 9535 normalized
            JSONPath; empty for `full_page`, which takes none.
        stability_score (float): Heuristic score in [0, 1]: higher == more stable. Ranks the candidates of one body,
            which share one algorithm; not comparable across algorithms. css: id/class structure, text-length proximity, a
            penalty for hash-looking class names. xpath: a stable `id` attribute, proximity. jsonpath: a penalty per array
            index (`[*]` has none), proximity. full_page: always 1.0.
    """

    algorithm: SelectorCandidateOutAlgorithm
    sample_text: str
    selector: str
    stability_score: float
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        algorithm = self.algorithm.value

        sample_text = self.sample_text

        selector = self.selector

        stability_score = self.stability_score

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "algorithm": algorithm,
                "sample_text": sample_text,
                "selector": selector,
                "stability_score": stability_score,
            }
        )

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        d = dict(src_dict)
        algorithm = SelectorCandidateOutAlgorithm(d.pop("algorithm"))

        sample_text = d.pop("sample_text")

        selector = d.pop("selector")

        stability_score = d.pop("stability_score")

        selector_candidate_out = cls(
            algorithm=algorithm,
            sample_text=sample_text,
            selector=selector,
            stability_score=stability_score,
        )

        selector_candidate_out.additional_properties = d
        return selector_candidate_out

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
