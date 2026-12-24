from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.info_item_create_initial_source_specs_type_0_item import (
        InfoItemCreateInitialSourceSpecsType0Item,
    )
    from ..models.info_item_create_rep_fields import InfoItemCreateRepFields
    from ..models.info_item_identifier_in import InfoItemIdentifierIn
    from ..models.rep_spec_assignment_create import RepSpecAssignmentCreate


T = TypeVar("T", bound="InfoItemCreate")


@_attrs_define
class InfoItemCreate:
    """
    Attributes:
        name (str):
        description (None | str | Unset):
        identifiers (list[InfoItemIdentifierIn] | Unset): Identifiers to attach at create (archiver#661), each a type
            slug from GET /identifier-types and a value. An exact duplicate pair is dropped. An unknown slug or a value off
            the type's pattern is a 422; a value a one-item type's other holder has is a 409 identifier_taken naming it. Any
            refusal creates nothing.
        initial_rep_spec_assignments (list[RepSpecAssignmentCreate] | Unset): Optional list of RepSpec assignments to
            atomically create alongside the new InfoItem. Each rep_spec_id must reference an existing RepSpec. rep_fields
            are validated against each RepSpec's required_fields.
        initial_source_specs (list[InfoItemCreateInitialSourceSpecsType0Item] | None | Unset): Extraction specs for the
            initial InfoSource. Required when initial_url is set. Each element is a SourceSpec v1 document (schema_version,
            extraction, fingerprint). For a document (PDF, Word file, image) use [full_page, raw_bytes]: one with no
            readable text is kept only by raw_bytes (archiver#714). [] means not extracted (archiver#696): a URL-only item
            such as a media recording. Its source is bound but never announced, so Watcher never fetches it as a page;
            adding a spec later announces it. Omitting the field with initial_url is a 422: the choice is stated, never
            implied.
        initial_url (None | str | Unset): Optional URL to atomically create an InfoSource binding for this item.
        owner (None | str | Unset):
        pm_org_id (None | str | Unset): Optional Power Map org to link at create, fetched from Power Map. While linked,
            rep_fields may not carry org.title or org.acronym: the org supplies them.
        rep_fields (InfoItemCreateRepFields | Unset):
        watch_active (bool | None | Unset): Whether the item is watched, from its first info.registry frame
            (archiver#661). false creates it registered but not watched: Watcher never schedules it, though its source can
            still be retrieved (archiver#714); omitted or null keeps "no opinion yet", which Watcher reads as active on a
            new item. Later changes go through PUT /info-items/{id}/watch-active.
    """

    name: str
    description: None | str | Unset = UNSET
    identifiers: list[InfoItemIdentifierIn] | Unset = UNSET
    initial_rep_spec_assignments: list[RepSpecAssignmentCreate] | Unset = UNSET
    initial_source_specs: list[InfoItemCreateInitialSourceSpecsType0Item] | None | Unset = UNSET
    initial_url: None | str | Unset = UNSET
    owner: None | str | Unset = UNSET
    pm_org_id: None | str | Unset = UNSET
    rep_fields: InfoItemCreateRepFields | Unset = UNSET
    watch_active: bool | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        name = self.name

        description: None | str | Unset
        if isinstance(self.description, Unset):
            description = UNSET
        else:
            description = self.description

        identifiers: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.identifiers, Unset):
            identifiers = []
            for identifiers_item_data in self.identifiers:
                identifiers_item = identifiers_item_data.to_dict()
                identifiers.append(identifiers_item)

        initial_rep_spec_assignments: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.initial_rep_spec_assignments, Unset):
            initial_rep_spec_assignments = []
            for initial_rep_spec_assignments_item_data in self.initial_rep_spec_assignments:
                initial_rep_spec_assignments_item = initial_rep_spec_assignments_item_data.to_dict()
                initial_rep_spec_assignments.append(initial_rep_spec_assignments_item)

        initial_source_specs: list[dict[str, Any]] | None | Unset
        if isinstance(self.initial_source_specs, Unset):
            initial_source_specs = UNSET
        elif isinstance(self.initial_source_specs, list):
            initial_source_specs = []
            for initial_source_specs_type_0_item_data in self.initial_source_specs:
                initial_source_specs_type_0_item = initial_source_specs_type_0_item_data.to_dict()
                initial_source_specs.append(initial_source_specs_type_0_item)

        else:
            initial_source_specs = self.initial_source_specs

        initial_url: None | str | Unset
        if isinstance(self.initial_url, Unset):
            initial_url = UNSET
        else:
            initial_url = self.initial_url

        owner: None | str | Unset
        if isinstance(self.owner, Unset):
            owner = UNSET
        else:
            owner = self.owner

        pm_org_id: None | str | Unset
        if isinstance(self.pm_org_id, Unset):
            pm_org_id = UNSET
        else:
            pm_org_id = self.pm_org_id

        rep_fields: dict[str, Any] | Unset = UNSET
        if not isinstance(self.rep_fields, Unset):
            rep_fields = self.rep_fields.to_dict()

        watch_active: bool | None | Unset
        if isinstance(self.watch_active, Unset):
            watch_active = UNSET
        else:
            watch_active = self.watch_active

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "name": name,
            }
        )
        if description is not UNSET:
            field_dict["description"] = description
        if identifiers is not UNSET:
            field_dict["identifiers"] = identifiers
        if initial_rep_spec_assignments is not UNSET:
            field_dict["initial_rep_spec_assignments"] = initial_rep_spec_assignments
        if initial_source_specs is not UNSET:
            field_dict["initial_source_specs"] = initial_source_specs
        if initial_url is not UNSET:
            field_dict["initial_url"] = initial_url
        if owner is not UNSET:
            field_dict["owner"] = owner
        if pm_org_id is not UNSET:
            field_dict["pm_org_id"] = pm_org_id
        if rep_fields is not UNSET:
            field_dict["rep_fields"] = rep_fields
        if watch_active is not UNSET:
            field_dict["watch_active"] = watch_active

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.info_item_create_initial_source_specs_type_0_item import (
            InfoItemCreateInitialSourceSpecsType0Item,
        )
        from ..models.info_item_create_rep_fields import InfoItemCreateRepFields
        from ..models.info_item_identifier_in import InfoItemIdentifierIn
        from ..models.rep_spec_assignment_create import RepSpecAssignmentCreate

        d = dict(src_dict)
        name = d.pop("name")

        def _parse_description(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        description = _parse_description(d.pop("description", UNSET))

        _identifiers = d.pop("identifiers", UNSET)
        identifiers: list[InfoItemIdentifierIn] | Unset = UNSET
        if _identifiers is not UNSET:
            identifiers = []
            for identifiers_item_data in _identifiers:
                identifiers_item = InfoItemIdentifierIn.from_dict(identifiers_item_data)

                identifiers.append(identifiers_item)

        _initial_rep_spec_assignments = d.pop("initial_rep_spec_assignments", UNSET)
        initial_rep_spec_assignments: list[RepSpecAssignmentCreate] | Unset = UNSET
        if _initial_rep_spec_assignments is not UNSET:
            initial_rep_spec_assignments = []
            for initial_rep_spec_assignments_item_data in _initial_rep_spec_assignments:
                initial_rep_spec_assignments_item = RepSpecAssignmentCreate.from_dict(
                    initial_rep_spec_assignments_item_data
                )

                initial_rep_spec_assignments.append(initial_rep_spec_assignments_item)

        def _parse_initial_source_specs(
            data: object,
        ) -> list[InfoItemCreateInitialSourceSpecsType0Item] | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, list):
                    raise TypeError()
                initial_source_specs_type_0 = []
                _initial_source_specs_type_0 = data
                for initial_source_specs_type_0_item_data in _initial_source_specs_type_0:
                    initial_source_specs_type_0_item = (
                        InfoItemCreateInitialSourceSpecsType0Item.from_dict(
                            initial_source_specs_type_0_item_data
                        )
                    )

                    initial_source_specs_type_0.append(initial_source_specs_type_0_item)

                return initial_source_specs_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(list[InfoItemCreateInitialSourceSpecsType0Item] | None | Unset, data)

        initial_source_specs = _parse_initial_source_specs(d.pop("initial_source_specs", UNSET))

        def _parse_initial_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        initial_url = _parse_initial_url(d.pop("initial_url", UNSET))

        def _parse_owner(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        owner = _parse_owner(d.pop("owner", UNSET))

        def _parse_pm_org_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        pm_org_id = _parse_pm_org_id(d.pop("pm_org_id", UNSET))

        _rep_fields = d.pop("rep_fields", UNSET)
        rep_fields: InfoItemCreateRepFields | Unset
        if isinstance(_rep_fields, Unset):
            rep_fields = UNSET
        else:
            rep_fields = InfoItemCreateRepFields.from_dict(_rep_fields)

        def _parse_watch_active(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        watch_active = _parse_watch_active(d.pop("watch_active", UNSET))

        info_item_create = cls(
            name=name,
            description=description,
            identifiers=identifiers,
            initial_rep_spec_assignments=initial_rep_spec_assignments,
            initial_source_specs=initial_source_specs,
            initial_url=initial_url,
            owner=owner,
            pm_org_id=pm_org_id,
            rep_fields=rep_fields,
            watch_active=watch_active,
        )

        info_item_create.additional_properties = d
        return info_item_create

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
