"""Pydantic IO schemas for top-level InfoSource endpoints."""

from datetime import datetime
from typing import Any

from co_core.pure.models.changes import RenderMode
from pydantic import BaseModel, Field

from src.core.capture_policy import CapturePolicy

_CAPTURE_POLICY_DOC = (
    "What a viewport capture of this source sends (viewport, full_page, wait) and whether "
    "each new revision triggers one (on_revision). null = no policy: an on-demand capture "
    "uses 1280x800, full page, no wait, and no revision triggers one (archiver#380)."
)


class InfoSourceCreate(BaseModel):
    """Request body for POST /info-sources."""

    model_config = {"extra": "forbid"}

    url: str = Field(description="URL to fetch. Immutable after creation.")
    source_specs: list[dict[str, Any]] = Field(
        description=(
            "Ordered list of extraction specs. First element is the primary strategy; "
            "subsequent elements are fallbacks, tried in order; the first spec whose "
            "extraction is non-empty wins. spec_position > 0 means a fallback was used, "
            "the selector-rot signal. All must share a "
            "content-kind family (html_text: css, xpath; json: jsonpath); full_page "
            "pairs with either. Each element is a SourceSpec v1 "
            "document (schema_version, extraction, fingerprint — no target section)."
        )
    )


class InfoSourcePatch(BaseModel):
    """Request body for PATCH /info-sources/{id}/source-specs."""

    model_config = {"extra": "forbid"}

    source_specs: list[dict[str, Any]] = Field(
        description="Replacement source_specs list. Same constraints as on creation."
    )


class InfoSourceCapturePolicyPatch(BaseModel):
    """Request body for PATCH /info-sources/{id}/capture-policy."""

    model_config = {"extra": "forbid"}

    capture_policy: CapturePolicy | None = Field(
        description=(
            "The replacement policy, replaced whole; omitted keys take their defaults. "
            "null clears it. Each viewport side 1..4096; a delay wait at most 30 s."
        )
    )


_RENDER_DOC = (
    "How this source's content.fetch is carried out (archiver#379): http, a plain request, "
    "or browser, which Replicator loads in its confined renderer and stores as the DOM at "
    "the load event. Use browser only for a source that serves HTML: Replicator closes a "
    "download or a non-HTML document not_fetchable. Announced on info.registry, http as "
    "null. preview-extraction and fetch-and-render fetch over HTTP only, so on a browser "
    "source they can show the empty shell the mode exists to avoid."
)


class InfoSourceRenderPatch(BaseModel):
    """Request body for PATCH /info-sources/{id}/render."""

    model_config = {"extra": "forbid"}

    render: RenderMode = Field(description=_RENDER_DOC)
    acknowledge_discontinuity: bool = Field(
        default=False,
        description=(
            "Required to change the mode. Rendered bytes differ from HTTP bytes for the same "
            "URL, so the first revision after a change reads as a content change. Without it "
            "a change is a 409 render_discontinuity whose data names the items re-announced "
            "and, for a change to browser, a non-HTML latest revision. Saving the current "
            "mode is a 200 that changes and announces nothing."
        ),
    )


class InfoSourceOut(BaseModel):
    """Projection of an info_sources row."""

    info_source_id: str = Field(description="ULID identifying this InfoSource.")
    url: str = Field(description="URL to fetch.")
    source_specs: list[dict[str, Any]] = Field(description="Ordered list of extraction specs.")
    domain_name: str | None = Field(
        description="Hostname derived from URL; references the domains table."
    )
    created_at: datetime = Field(description="UTC timestamp when the InfoSource was created.")
    # As stored, not re-validated: a schema tightened later must not 500 every
    # read of a row the sweep would flag (the notification content_config rule).
    capture_policy: dict[str, Any] | None = Field(
        default=None,
        description=_CAPTURE_POLICY_DOC + " As stored: a CapturePolicy with every default filled.",
    )
    # A plain str on output: the wire-vocabulary rule, consumers tolerate a new mode.
    render: str = Field(default="http", description=_RENDER_DOC)


class FetchDiscontinuityOut(BaseModel):
    """One acknowledged change to how a source is fetched (archiver#567).

    A render flip or a user-agent change moves the bytes stored for the same URL,
    so the first revision after it may differ because of the change, not the page.
    """

    fetch_discontinuity_id: str = Field(description="ULID of this record.")
    info_source_id: str = Field(description="ULID of the InfoSource whose fetch changed.")
    field: str = Field(
        description=(
            "What moved: render (the render mode) or user_agent (the resolved user-agent, "
            "archiver#376). An open string: a caller tolerates a value it doesn't know."
        )
    )
    before_value: str | None = Field(
        description="The value before. For user_agent, null is Watcher's default."
    )
    after_value: str | None = Field(
        description="The value after. For user_agent, null is Watcher's default."
    )
    domain_name: str | None = Field(
        description="The host whose Domain save moved this source; null for a source save."
    )
    changed_at: datetime = Field(
        description=(
            "When the change was saved (UTC): the save transaction's start. A fetch "
            "issued before it used the old settings."
        )
    )
    surface: str = Field(
        description=(
            "How it was saved: api, dashboard, or backfill (a row written by hand from the "
            "log). An open string: a caller tolerates a value it doesn't know."
        )
    )
    changed_by: str | None = Field(
        description="ULID of the app user who saved it (a key's owner on the API); null if unknown."
    )
    changed_by_key: str | None = Field(
        description="ULID of the API key that saved it; null for a dashboard save."
    )
