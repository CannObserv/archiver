"""Pydantic IO schemas for media preservation (archiver#662 slice B)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.api.schemas.types import ULIDStr

MediaOutputName = Literal["full", "audio_track", "audio_rendition", "analysis-audio/1"]


class MediaPreservationCreate(BaseModel):
    """Request body for ``POST /info-items/{id}/media-preservations``."""

    model_config = {"extra": "forbid"}
    outputs: list[MediaOutputName] = Field(
        min_length=1,
        description=(
            "What to produce, each at most once. `full`, `audio_track` and "
            "`audio_rendition` are kept at the item's media assignment; "
            "`analysis-audio/1` is a working copy Processor reads, never filed."
        ),
    )
    kind: Literal["video", "audio"] | None = Field(
        default=None,
        description="The item's media kind: required with `full`, whose stem it names.",
    )
    info_source_id: ULIDStr | None = Field(
        default=None,
        description=(
            "Which of the item's sources to fetch. Omitted: the active binding's. "
            "Named: any source the item has ever bound."
        ),
    )
    refresh: bool = Field(
        default=False,
        description=(
            "Fetch again even when a stored preservation already answers. An open "
            "one is still returned: it is fetching anyway."
        ),
    )


class MediaOutputOut(BaseModel):
    """One requested output; every field but ``output`` is null until a fact reports it."""

    output: str
    status: Literal["stored", "failed", "not_applicable"] | None = Field(
        description="As Replicator reported it, or null while no fact has."
    )
    content_fingerprint: str | None = Field(description="sha256 of the stored bytes.")
    uri: str | None = Field(description="Where the bytes are stored.")
    public_url: str | None
    media_type: str | None
    size_bytes: int | None
    source_sha256: str | None = Field(description="sha256 of the fetched file it came from.")
    method: str | None = Field(description="How it was made, e.g. `copied`, `encoded`.")
    reason: str | None
    detail: str | None
    kept_uri: str | None = Field(
        default=None,
        description=(
            "The output's copy in Replicator's permanent store "
            "(`gs://<bucket>/blobs/<sha256>.bin`), as reported, or null when none was "
            "kept. Independent of `status`: a `failed` output whose destination copy "
            "failed may still have one."
        ),
    )


class MediaPreservationOut(BaseModel):
    """A media preservation: the request, its latest command, and what came back."""

    preservation_id: str
    info_item_id: str
    info_source_id: str
    url: str = Field(description="The source URL fetched, as it was at the request.")
    kind: str | None
    kind_mismatch: str | None = Field(
        default=None,
        description=(
            "How the stored outputs contradict `kind`, or null: `full` stored as the "
            "other kind's media type, or `audio_track` not applicable (`source_is_audio`) "
            "under `video`. `full` is already filed under `kind`'s stem; this flags it."
        ),
    )
    refresh: bool
    state: Literal["queued", "requested", "stored", "failed", "abandoned"] = Field(
        description=(
            "`queued` waits for a free slot (or for issuance to be on); `requested` "
            "is sent; the rest are closed."
        )
    )
    reason: str | None = Field(description="Why it failed or was abandoned.")
    detail: str | None
    outputs: list[MediaOutputOut] = Field(description="One entry per requested output, in order.")
    destination: dict | None = Field(
        description="The destination as sent: provider, alias, one stem per kept output."
    )
    command_id: str | None = Field(description="The latest command's id; null until sent.")
    attempt: int | None = Field(description="The latest command's attempt number.")
    tools: dict | None = Field(description="Tool versions the stored fact reported.")
    fetched: list[dict] | None = Field(description="The files fetched, as the fact reported.")
    created_at: datetime
    issued_at: datetime | None
    closed_at: datetime | None
