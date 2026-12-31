"""Pydantic IO schemas for InfoItem endpoints."""

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, model_validator

from src.api.schemas.identifier import InfoItemIdentifierIn, InfoItemIdentifierOut
from src.api.schemas.types import ULIDStr


class RepSpecAssignmentCreate(BaseModel):
    """One rep_spec assignment to atomically attach to a new InfoItem."""

    rep_spec_id: str = Field(min_length=1)
    activated_at: datetime | None = Field(default=None)


# ---------------------------------------------------------------------------
# Sub-resource create bodies (used by assignment routes)
# ---------------------------------------------------------------------------


class InfoItemSourceCreate(BaseModel):
    """Request body for POST /info-items/{id}/info-sources."""

    info_source_id: str = Field(min_length=1, description="ULID of an existing InfoSource.")


class InfoItemPrimarySourcePut(BaseModel):
    """Request body for PUT /info-items/{id}/primary-source (archiver#45)."""

    model_config = {"extra": "forbid"}
    info_source_id: ULIDStr = Field(
        description="ULID of an existing InfoSource to make the item's primary."
    )


class InfoItemRepSpecCreate(BaseModel):
    """Request body for POST /info-items/{id}/rep-spec-assignments."""

    rep_spec_id: str = Field(min_length=1, description="ULID of an existing RepSpec.")
    activated_at: datetime | None = Field(
        default=None, description="Effective date; defaults to now() when omitted."
    )
    replicate_now: bool = Field(
        default=False,
        description=(
            "Also copy the item's current version now (archiver#748). Without it, only the "
            "next version is copied. A refused copy leaves the assignment standing: read "
            "`replicate_now` in the response."
        ),
    )


class InfoItemRepSpecPublicUrlPatch(BaseModel):
    """Request body for PATCH /info-items/{id}/rep-spec-assignments/{assignment_id}.

    Writes the provider-native public URL back to an assignment row (active or
    deactivated): the manual write-back, for an operator or an external caller.
    A replication's ``public_url`` arrives over ``content.artifacts`` instead.
    """

    model_config = {"extra": "forbid"}
    public_url: str = Field(
        min_length=1,
        description="Provider-native public URL of the replicated artefact.",
    )


class InfoItemWatchSpecPut(BaseModel):
    """Request body for PUT /info-items/{id}/watch-spec.

    Replaces the whole document — this is not a merge. Omitting ``interval`` is
    how "inherit" is expressed (the host's default cadence, else Watcher's own),
    so a merge would make that state unreachable once an interval had been set.

    Carries cadence only. Whether the item is watched has its own route (``PUT /watch-active``)
    precisely so this body keeps one absence rule instead of two.
    """

    model_config = {"extra": "forbid"}
    document: dict[str, Any] = Field(
        description="A WatchSpec v1 document, validated server-side before it is stored."
    )


class InfoItemRepFieldsPut(BaseModel):
    """Request body for PUT /info-items/{id}/rep-fields (archiver#302).

    Replaces the whole bag; this is not a merge. The bag must be v1-shaped and
    keep every active assignment able to render. A valid bag that changes where
    an active assignment renders is refused with 409 unless
    ``allow_destination_change`` is true: later occasions would land at the new
    path, beside everything already published at the old one.
    """

    model_config = {"extra": "forbid"}
    rep_fields: dict[str, Any] = Field(
        description=(
            "The whole rep_fields bag (Rep Fields v1: namespace → key → scalar), "
            "validated against the item's active assignments before it is stored."
        )
    )
    allow_destination_change: bool = Field(
        default=False,
        description=(
            "Store the bag even though it changes the path an active assignment "
            "renders. Without it, such a bag is refused with 409."
        ),
    )


class InfoItemOrgPut(BaseModel):
    """Request body for PUT /info-items/{id}/org (archiver#304).

    ``pm_org_id`` is required, ``null`` included: unlinking is said, never
    implied by an omitted field.
    """

    model_config = {"extra": "forbid"}
    pm_org_id: ULIDStr | None = Field(
        description=(
            "The Power Map org to link, fetched from Power Map now; null unlinks. "
            "A merged id links the org it was merged into."
        )
    )
    allow_destination_change: bool = Field(
        default=False,
        description=(
            "Store the link even though it changes the path an active assignment "
            "renders. Without it, such a link is refused with 409, exactly as "
            "PUT /rep-fields refuses a moving bag."
        ),
    )


class InfoItemWatchActivePut(BaseModel):
    """Request body for PUT /info-items/{id}/watch-active.

    ``active`` is required: NULL on the column means "the registry has no
    opinion yet", which is reachable only by never having written, never by an
    operator asserting it.
    """

    model_config = {"extra": "forbid"}
    active: bool = Field(
        description=(
            "True watches the item: Watcher checks it on its schedule. False is not "
            "watched: the item stays registered and its source can still be retrieved. "
            "Distinct from removal, which is a deletion."
        )
    )


class InfoItemTagsPut(BaseModel):
    """Request body for PUT /info-items/{id}/tags (archiver#362).

    The whole set, replacing what is stored: ``[]`` clears it. ``tags`` is
    required, so clearing is said, never implied by an omitted field.
    """

    model_config = {"extra": "forbid"}
    tags: list[str] = Field(
        description=(
            "The item's new tag set. Each tag is stripped, then must be non-empty, at "
            "most 255 characters, and free of commas and control characters. Case is "
            "kept; exact duplicates are dropped; at most 32 distinct tags. Stored sorted."
        )
    )


class InfoItemCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    owner: str | None = Field(default=None, max_length=200)
    rep_fields: dict[str, Any] = Field(default_factory=dict)
    pm_org_id: ULIDStr | None = Field(
        default=None,
        description=(
            "Optional Power Map org to link at create, fetched from Power Map. "
            "While linked, rep_fields may not carry org.title or org.acronym: "
            "the org supplies them."
        ),
    )
    initial_url: str | None = Field(
        default=None,
        description="Optional URL to atomically create an InfoSource binding for this item.",
    )
    initial_source_specs: list[dict[str, Any]] | None = Field(
        default=None,
        description=(
            "Extraction specs for the initial InfoSource. Required when initial_url is set. "
            "Each element is a SourceSpec v1 document (schema_version, extraction, fingerprint). "
            "For a document (PDF, Word file, image) use [full_page, raw_bytes]: one with no "
            "readable text is kept only by raw_bytes (archiver#714). "
            "[] means not extracted (archiver#696): a URL-only item such as a media recording. "
            "Its source is bound but never announced, so Watcher never fetches it as a page; "
            "adding a spec later announces it. Omitting the field with initial_url is a 422: "
            "the choice is stated, never implied."
        ),
    )
    initial_rep_spec_assignments: list[RepSpecAssignmentCreate] = Field(
        default_factory=list,
        description=(
            "Optional list of RepSpec assignments to atomically create alongside "
            "the new InfoItem. Each rep_spec_id must reference an existing RepSpec. "
            "rep_fields are validated against each RepSpec's required_fields."
        ),
    )
    identifiers: list[InfoItemIdentifierIn] = Field(
        default_factory=list,
        max_length=32,
        description=(
            "Identifiers to attach at create (archiver#661), each a type slug from "
            "GET /identifier-types and a value. An exact duplicate pair is dropped. "
            "An unknown slug or a value off the type's pattern is a 422; a value a "
            "one-item type's other holder has is a 409 identifier_taken naming it. "
            "Any refusal creates nothing."
        ),
    )
    watch_active: bool | None = Field(
        default=None,
        description=(
            "Whether the item is watched, from its first info.registry frame (archiver#661). "
            "false creates it registered but not watched: Watcher never schedules it, though "
            "its source can still be retrieved (archiver#714); "
            'omitted or null keeps "no opinion yet", which Watcher reads as active '
            "on a new item. Later changes go through PUT /info-items/{id}/watch-active."
        ),
    )

    @model_validator(mode="after")
    def _check_specs_require_url(self) -> "InfoItemCreate":
        if self.initial_source_specs is not None and self.initial_url is None:
            raise ValueError("initial_source_specs requires initial_url to be set")
        if self.initial_url is not None and self.initial_source_specs is None:
            raise ValueError("initial_url requires initial_source_specs to be set")
        return self


class InfoItemSourceOut(BaseModel):
    """Light projection of an info_item_sources row: one tenure of a binding."""

    # Optional only so an SDK talking to a pre-4.29 server still parses its
    # bindings, as pm_org_id/org were added; this server always sets it.
    id: str | None = Field(
        default=None,
        description=(
            "ULID of this binding row; always set since archiver 4.29. Each row is one "
            "tenure (archiver#392): a source swapped back to after a later primary "
            "appears again under a new id."
        ),
    )
    info_source_id: str
    # Optional for the same reason: archiver 4.74 is the first to send it.
    url: str | None = Field(
        default=None,
        description="The source's address; always set since archiver 4.74 (archiver#745).",
    )
    is_active: bool = Field(
        description="True when deactivated_at is null (binding is currently active)."
    )
    created_at: datetime
    deactivated_at: datetime | None = Field(
        default=None,
        description="UTC timestamp when this binding was deactivated, or null if still active.",
    )


class InfoItemRepSpecOut(BaseModel):
    """Projection of an info_item_rep_specs row."""

    id: str
    rep_spec_id: str
    activated_at: datetime
    deactivated_at: datetime | None
    public_url: str | None


class InfoItemOrgOut(BaseModel):
    """The linked Power Map org, as archiver last saw it (archiver#304).

    A local snapshot, refreshed on link and by the follower. The nullable
    fields are notices; none of them stops replication.
    """

    pm_org_id: str = Field(description="Power Map org id.")
    name: str = Field(description="Canonical name: the effective bag's org.title.")
    acronym: str | None = Field(
        description="Canonical acronym: the effective bag's org.acronym, absent when null."
    )
    active: bool = Field(description="Power Map's active flag.")
    archived_at: datetime | None = Field(description="When Power Map archived the org, if it did.")
    succeeded_by: str | None = Field(
        description="A re-key: the id of the *different* org that succeeds this one. Not followed."
    )
    merged_into: str | None = Field(description="Set when this org was merged into another.")
    renamed_from: str | None = Field(
        description="The previous canonical name, when a refresh saw the name or acronym change."
    )
    renamed_at: datetime | None = Field(description="When archiver saw that change.")
    missing_since: datetime | None = Field(
        description=(
            "First check that found the org gone from Power Map; the snapshot still renders."
        )
    )
    checked_at: datetime = Field(description="When archiver last got an answer about the org.")


class InfoItemWatchOut(BaseModel):
    """How an item's watching goes (archiver#745): Status, and what it is read from.

    What Watcher last reported, as Archiver stored it. Reading it asks Watcher nothing.
    """

    # A plain str: the wire-vocabulary rule, so an older SDK reads a newer server's key.
    status: str = Field(
        description=(
            "One word, the dashboard's own. Being checked: `ok`; `unhealthy` (see `health`); "
            "`no_status`, Watcher has never reported on it; `unchecked`, Watcher has it and no "
            "check has finished. Not being checked: `not_watched`; `retrieval_failed`, not "
            "watched and its last retrieval failed; `not_watching`, nothing to fetch; "
            "`host_paused`; `host_archived`; `archived`. A later release may add one."
        )
    )
    applied_active: bool | None = Field(
        description=(
            "Whether Watcher is checking it on a schedule. Null before its first report. "
            "Differs from `watch_active` while a change is on its way."
        )
    )
    interval: str | None = Field(
        description=(
            "The interval Archiver asks for, e.g. `1d`, wherever it was set. Null: none is "
            "set, and Watcher uses its own default."
        )
    )
    interval_source: str | None = Field(
        description=(
            "Where `interval` was set: `profile` (the item's temporal profile), `item` (its "
            "`watch_spec`) or `domain` (its host's default). Null when `interval` is."
        )
    )
    applied_interval: str | None = Field(
        description=(
            "The interval Watcher last said it is using, its own default included: with "
            "`interval` null this still names one, e.g. `1d`. When both are set, they differ "
            "while a change is on its way, or if Watcher couldn't use the one asked for. Null "
            "before its first report, or if it couldn't report one."
        )
    )
    last_attempt_at: datetime | None = Field(
        description="When Watcher last tried to check it (UTC), whether or not that worked."
    )
    last_observed_at: datetime | None = Field(
        description=(
            "When a check last succeeded (UTC), including one the site answered with "
            '"not modified".'
        )
    )
    last_full_fetch_at: datetime | None = Field(
        description="When the site last sent the content itself (UTC)."
    )
    last_changed_at: datetime | None = Field(
        description=(
            "When the newest version of its current source was first captured (UTC). A page "
            "that changes back to an earlier version doesn't move it. Null before the first."
        )
    )
    health: str | None = Field(
        description=(
            "What Watcher says about its last check. An open vocabulary: only `ok` means "
            "healthy. Null or `unknown` means no check has finished. On an item that isn't being "
            "checked it is from its last fetch, which can be old: read `status` first."
        )
    )
    health_reason: str | None = Field(
        description=(
            "Why the last check failed, e.g. `http_status`, if Watcher said. An open "
            "vocabulary: show it, don't branch on every value."
        )
    )
    health_status_code: int | None = Field(
        description="The HTTP status the site answered with, when `health_reason` is `http_status`."
    )
    reported_at: datetime | None = Field(
        description="When Watcher sent the report these come from (UTC). Null before the first."
    )


class InfoItemOut(BaseModel):
    info_item_id: str = Field(description="ULID identifying this InfoItem.")
    name: str = Field(description="Human-readable label for the InfoItem.")
    description: str | None = Field(
        description="Optional freetext description of the InfoItem's content or purpose."
    )
    owner: str | None = Field(
        description="Optional owner identifier (team or individual) for this InfoItem."
    )
    rep_fields: dict[str, Any] = Field(
        description=(
            "Operator-defined JSONB bag of structured metadata fields for this item, as "
            "stored. While a Power Map org is linked (pm_org_id), org.title and "
            "org.acronym are never stored here: they come from `org`."
        )
    )
    pm_org_id: str | None = Field(
        default=None,
        description=(
            "The linked Power Map org's id, or null when unlinked. "
            "Written via PUT /info-items/{id}/org."
        ),
    )
    org: InfoItemOrgOut | None = Field(
        default=None,
        description="The linked org's local snapshot, or null when unlinked.",
    )
    watch_spec: dict[str, Any] = Field(
        description=(
            "Cadence policy for this item (WatchSpec v1): "
            '\'{"schema_version": 1, "interval": "1d"}\'. The item\'s own intent: '
            "`interval` is optional, and when absent the item inherits its host's default "
            "cadence, else Watcher's own. info.registry announces the resolved interval "
            "(archiver#364). Doesn't say whether the item is watched; see watch_active. "
            "Written via PUT /info-items/{id}/watch-spec."
        )
    )
    watch_active: bool | None = Field(
        default=None,
        description=(
            "Whether the item is watched. True: Watcher checks it on its schedule. False: not "
            "watched, still registered. null means the registry has no opinion yet (not "
            "imported from Watcher). "
            "A sibling of watch_spec rather than a key inside it: a policy document "
            "shared across items could not carry it per item. "
            "Written via PUT /info-items/{id}/watch-active."
        ),
    )
    # Optional only so an SDK talking to a pre-4.74 server still parses its items.
    watch: InfoItemWatchOut | None = Field(
        default=None,
        description=(
            "Whether the item is being checked and how that goes (archiver#745); always "
            "set since archiver 4.74. `watch_active` is what was asked for; this is what "
            "Watcher reports."
        ),
    )
    archived_at: datetime | None = Field(
        default=None,
        description=(
            "When the item's watch was archived, or null (archiver#361). An archived "
            "item is announced inactive whatever its watch_active, which it keeps: "
            "restore returns it to that state. Watch-only - the item stays listed and "
            "editable. Written via POST /info-items/{id}/archive and /restore."
        ),
    )
    tags: list[str] = Field(
        default_factory=list,
        description=(
            "The item's tags (archiver#362), de-duplicated and sorted; [] when it has "
            "none. Case-sensitive. Written via PUT /info-items/{id}/tags. Never "
            "announced; read by the notification composer."
        ),
    )
    identifiers: list[InfoItemIdentifierOut] = Field(
        default_factory=list,
        description=(
            "The item's identifiers (archiver#661), by type slug then value; [] when it "
            "has none. Written at create or via POST/DELETE /info-items/{id}/identifiers; "
            "found by GET /info-items?identifier_type=&identifier_value=. Never announced."
        ),
    )
    created_at: datetime = Field(description="UTC timestamp when the InfoItem was created.")
    updated_at: datetime = Field(description="UTC timestamp of the last update to the InfoItem.")
    info_item_sources: list[InfoItemSourceOut] = Field(
        default_factory=list,
        description=(
            "Bound InfoSources. By default only active bindings are returned "
            "(is_active=true). Pass include_deactivated=true to also include previous "
            "primaries and other deactivated bindings. At most one active binding "
            "(is_active=true) exists — the current primary. Deactivated bindings "
            "(is_active=false) are previous primaries, preserved as succession history."
        ),
    )
    info_item_rep_specs: list[InfoItemRepSpecOut] = Field(
        default_factory=list,
        description="Effective-dated RepSpec assignments for this InfoItem.",
    )
    dashboard_url: str | None = Field(
        default=None,
        description=(
            "Absolute URL of this item's Archiver dashboard detail page. "
            "Null when ARCHIVER_PUBLIC_BASE_URL is not configured on the server."
        ),
    )
