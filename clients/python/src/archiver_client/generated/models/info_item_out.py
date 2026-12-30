from __future__ import annotations

import datetime
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, TypeVar, cast

from attrs import define as _attrs_define
from attrs import field as _attrs_field
from dateutil.parser import isoparse

from ..types import UNSET, Unset

if TYPE_CHECKING:
    from ..models.info_item_identifier_out import InfoItemIdentifierOut
    from ..models.info_item_org_out import InfoItemOrgOut
    from ..models.info_item_out_rep_fields import InfoItemOutRepFields
    from ..models.info_item_out_watch_spec import InfoItemOutWatchSpec
    from ..models.info_item_rep_spec_out import InfoItemRepSpecOut
    from ..models.info_item_source_out import InfoItemSourceOut
    from ..models.info_item_watch_out import InfoItemWatchOut


T = TypeVar("T", bound="InfoItemOut")


@_attrs_define
class InfoItemOut:
    """
    Attributes:
        created_at (datetime.datetime): UTC timestamp when the InfoItem was created.
        description (None | str): Optional freetext description of the InfoItem's content or purpose.
        info_item_id (str): ULID identifying this InfoItem.
        name (str): Human-readable label for the InfoItem.
        owner (None | str): Optional owner identifier (team or individual) for this InfoItem.
        rep_fields (InfoItemOutRepFields): Operator-defined JSONB bag of structured metadata fields for this item, as
            stored. While a Power Map org is linked (pm_org_id), org.title and org.acronym are never stored here: they come
            from `org`.
        updated_at (datetime.datetime): UTC timestamp of the last update to the InfoItem.
        watch_spec (InfoItemOutWatchSpec): Cadence policy for this item (WatchSpec v1): '{"schema_version": 1,
            "interval": "1d"}'. The item's own intent: `interval` is optional, and when absent the item inherits its host's
            default cadence, else Watcher's own. info.registry announces the resolved interval (archiver#364). Doesn't say
            whether the item is watched; see watch_active. Written via PUT /info-items/{id}/watch-spec.
        archived_at (datetime.datetime | None | Unset): When the item's watch was archived, or null (archiver#361). An
            archived item is announced inactive whatever its watch_active, which it keeps: restore returns it to that state.
            Watch-only - the item stays listed and editable. Written via POST /info-items/{id}/archive and /restore.
        dashboard_url (None | str | Unset): Absolute URL of this item's Archiver dashboard detail page. Null when
            ARCHIVER_PUBLIC_BASE_URL is not configured on the server.
        identifiers (list[InfoItemIdentifierOut] | Unset): The item's identifiers (archiver#661), by type slug then
            value; [] when it has none. Written at create or via POST/DELETE /info-items/{id}/identifiers; found by GET
            /info-items?identifier_type=&identifier_value=. Never announced.
        info_item_rep_specs (list[InfoItemRepSpecOut] | Unset): Effective-dated RepSpec assignments for this InfoItem.
        info_item_sources (list[InfoItemSourceOut] | Unset): Bound InfoSources. By default only active bindings are
            returned (is_active=true). Pass include_deactivated=true to also include previous primaries and other
            deactivated bindings. At most one active binding (is_active=true) exists — the current primary. Deactivated
            bindings (is_active=false) are previous primaries, preserved as succession history.
        org (InfoItemOrgOut | None | Unset): The linked org's local snapshot, or null when unlinked.
        pm_org_id (None | str | Unset): The linked Power Map org's id, or null when unlinked. Written via PUT /info-
            items/{id}/org.
        tags (list[str] | Unset): The item's tags (archiver#362), de-duplicated and sorted; [] when it has none. Case-
            sensitive. Written via PUT /info-items/{id}/tags. Never announced; read by the notification composer.
        watch (InfoItemWatchOut | None | Unset): Whether the item is being checked and how that goes (archiver#745);
            always set since archiver 4.74. `watch_active` is what was asked for; this is what Watcher reports.
        watch_active (bool | None | Unset): Whether the item is watched. True: Watcher checks it on its schedule. False:
            not watched, still registered. null means the registry has no opinion yet (not imported from Watcher). A sibling
            of watch_spec rather than a key inside it: a policy document shared across items could not carry it per item.
            Written via PUT /info-items/{id}/watch-active.
    """

    created_at: datetime.datetime
    description: None | str
    info_item_id: str
    name: str
    owner: None | str
    rep_fields: InfoItemOutRepFields
    updated_at: datetime.datetime
    watch_spec: InfoItemOutWatchSpec
    archived_at: datetime.datetime | None | Unset = UNSET
    dashboard_url: None | str | Unset = UNSET
    identifiers: list[InfoItemIdentifierOut] | Unset = UNSET
    info_item_rep_specs: list[InfoItemRepSpecOut] | Unset = UNSET
    info_item_sources: list[InfoItemSourceOut] | Unset = UNSET
    org: InfoItemOrgOut | None | Unset = UNSET
    pm_org_id: None | str | Unset = UNSET
    tags: list[str] | Unset = UNSET
    watch: InfoItemWatchOut | None | Unset = UNSET
    watch_active: bool | None | Unset = UNSET
    additional_properties: dict[str, Any] = _attrs_field(init=False, factory=dict)

    def to_dict(self) -> dict[str, Any]:
        from ..models.info_item_org_out import InfoItemOrgOut
        from ..models.info_item_watch_out import InfoItemWatchOut

        created_at = self.created_at.isoformat()

        description: None | str
        description = self.description

        info_item_id = self.info_item_id

        name = self.name

        owner: None | str
        owner = self.owner

        rep_fields = self.rep_fields.to_dict()

        updated_at = self.updated_at.isoformat()

        watch_spec = self.watch_spec.to_dict()

        archived_at: None | str | Unset
        if isinstance(self.archived_at, Unset):
            archived_at = UNSET
        elif isinstance(self.archived_at, datetime.datetime):
            archived_at = self.archived_at.isoformat()
        else:
            archived_at = self.archived_at

        dashboard_url: None | str | Unset
        if isinstance(self.dashboard_url, Unset):
            dashboard_url = UNSET
        else:
            dashboard_url = self.dashboard_url

        identifiers: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.identifiers, Unset):
            identifiers = []
            for identifiers_item_data in self.identifiers:
                identifiers_item = identifiers_item_data.to_dict()
                identifiers.append(identifiers_item)

        info_item_rep_specs: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.info_item_rep_specs, Unset):
            info_item_rep_specs = []
            for info_item_rep_specs_item_data in self.info_item_rep_specs:
                info_item_rep_specs_item = info_item_rep_specs_item_data.to_dict()
                info_item_rep_specs.append(info_item_rep_specs_item)

        info_item_sources: list[dict[str, Any]] | Unset = UNSET
        if not isinstance(self.info_item_sources, Unset):
            info_item_sources = []
            for info_item_sources_item_data in self.info_item_sources:
                info_item_sources_item = info_item_sources_item_data.to_dict()
                info_item_sources.append(info_item_sources_item)

        org: dict[str, Any] | None | Unset
        if isinstance(self.org, Unset):
            org = UNSET
        elif isinstance(self.org, InfoItemOrgOut):
            org = self.org.to_dict()
        else:
            org = self.org

        pm_org_id: None | str | Unset
        if isinstance(self.pm_org_id, Unset):
            pm_org_id = UNSET
        else:
            pm_org_id = self.pm_org_id

        tags: list[str] | Unset = UNSET
        if not isinstance(self.tags, Unset):
            tags = self.tags

        watch: dict[str, Any] | None | Unset
        if isinstance(self.watch, Unset):
            watch = UNSET
        elif isinstance(self.watch, InfoItemWatchOut):
            watch = self.watch.to_dict()
        else:
            watch = self.watch

        watch_active: bool | None | Unset
        if isinstance(self.watch_active, Unset):
            watch_active = UNSET
        else:
            watch_active = self.watch_active

        field_dict: dict[str, Any] = {}
        field_dict.update(self.additional_properties)
        field_dict.update(
            {
                "created_at": created_at,
                "description": description,
                "info_item_id": info_item_id,
                "name": name,
                "owner": owner,
                "rep_fields": rep_fields,
                "updated_at": updated_at,
                "watch_spec": watch_spec,
            }
        )
        if archived_at is not UNSET:
            field_dict["archived_at"] = archived_at
        if dashboard_url is not UNSET:
            field_dict["dashboard_url"] = dashboard_url
        if identifiers is not UNSET:
            field_dict["identifiers"] = identifiers
        if info_item_rep_specs is not UNSET:
            field_dict["info_item_rep_specs"] = info_item_rep_specs
        if info_item_sources is not UNSET:
            field_dict["info_item_sources"] = info_item_sources
        if org is not UNSET:
            field_dict["org"] = org
        if pm_org_id is not UNSET:
            field_dict["pm_org_id"] = pm_org_id
        if tags is not UNSET:
            field_dict["tags"] = tags
        if watch is not UNSET:
            field_dict["watch"] = watch
        if watch_active is not UNSET:
            field_dict["watch_active"] = watch_active

        return field_dict

    @classmethod
    def from_dict(cls: type[T], src_dict: Mapping[str, Any]) -> T:
        from ..models.info_item_identifier_out import InfoItemIdentifierOut
        from ..models.info_item_org_out import InfoItemOrgOut
        from ..models.info_item_out_rep_fields import InfoItemOutRepFields
        from ..models.info_item_out_watch_spec import InfoItemOutWatchSpec
        from ..models.info_item_rep_spec_out import InfoItemRepSpecOut
        from ..models.info_item_source_out import InfoItemSourceOut
        from ..models.info_item_watch_out import InfoItemWatchOut

        d = dict(src_dict)
        created_at = isoparse(d.pop("created_at"))

        def _parse_description(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        description = _parse_description(d.pop("description"))

        info_item_id = d.pop("info_item_id")

        name = d.pop("name")

        def _parse_owner(data: object) -> None | str:
            if data is None:
                return data
            return cast(None | str, data)

        owner = _parse_owner(d.pop("owner"))

        rep_fields = InfoItemOutRepFields.from_dict(d.pop("rep_fields"))

        updated_at = isoparse(d.pop("updated_at"))

        watch_spec = InfoItemOutWatchSpec.from_dict(d.pop("watch_spec"))

        def _parse_archived_at(data: object) -> datetime.datetime | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, str):
                    raise TypeError()
                archived_at_type_0 = isoparse(data)

                return archived_at_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(datetime.datetime | None | Unset, data)

        archived_at = _parse_archived_at(d.pop("archived_at", UNSET))

        def _parse_dashboard_url(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        dashboard_url = _parse_dashboard_url(d.pop("dashboard_url", UNSET))

        _identifiers = d.pop("identifiers", UNSET)
        identifiers: list[InfoItemIdentifierOut] | Unset = UNSET
        if _identifiers is not UNSET:
            identifiers = []
            for identifiers_item_data in _identifiers:
                identifiers_item = InfoItemIdentifierOut.from_dict(identifiers_item_data)

                identifiers.append(identifiers_item)

        _info_item_rep_specs = d.pop("info_item_rep_specs", UNSET)
        info_item_rep_specs: list[InfoItemRepSpecOut] | Unset = UNSET
        if _info_item_rep_specs is not UNSET:
            info_item_rep_specs = []
            for info_item_rep_specs_item_data in _info_item_rep_specs:
                info_item_rep_specs_item = InfoItemRepSpecOut.from_dict(
                    info_item_rep_specs_item_data
                )

                info_item_rep_specs.append(info_item_rep_specs_item)

        _info_item_sources = d.pop("info_item_sources", UNSET)
        info_item_sources: list[InfoItemSourceOut] | Unset = UNSET
        if _info_item_sources is not UNSET:
            info_item_sources = []
            for info_item_sources_item_data in _info_item_sources:
                info_item_sources_item = InfoItemSourceOut.from_dict(info_item_sources_item_data)

                info_item_sources.append(info_item_sources_item)

        def _parse_org(data: object) -> InfoItemOrgOut | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                org_type_0 = InfoItemOrgOut.from_dict(data)

                return org_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(InfoItemOrgOut | None | Unset, data)

        org = _parse_org(d.pop("org", UNSET))

        def _parse_pm_org_id(data: object) -> None | str | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(None | str | Unset, data)

        pm_org_id = _parse_pm_org_id(d.pop("pm_org_id", UNSET))

        tags = cast(list[str], d.pop("tags", UNSET))

        def _parse_watch(data: object) -> InfoItemWatchOut | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            try:
                if not isinstance(data, dict):
                    raise TypeError()
                watch_type_0 = InfoItemWatchOut.from_dict(data)

                return watch_type_0
            except (TypeError, ValueError, AttributeError, KeyError):
                pass
            return cast(InfoItemWatchOut | None | Unset, data)

        watch = _parse_watch(d.pop("watch", UNSET))

        def _parse_watch_active(data: object) -> bool | None | Unset:
            if data is None:
                return data
            if isinstance(data, Unset):
                return data
            return cast(bool | None | Unset, data)

        watch_active = _parse_watch_active(d.pop("watch_active", UNSET))

        info_item_out = cls(
            created_at=created_at,
            description=description,
            info_item_id=info_item_id,
            name=name,
            owner=owner,
            rep_fields=rep_fields,
            updated_at=updated_at,
            watch_spec=watch_spec,
            archived_at=archived_at,
            dashboard_url=dashboard_url,
            identifiers=identifiers,
            info_item_rep_specs=info_item_rep_specs,
            info_item_sources=info_item_sources,
            org=org,
            pm_org_id=pm_org_id,
            tags=tags,
            watch=watch,
            watch_active=watch_active,
        )

        info_item_out.additional_properties = d
        return info_item_out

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
