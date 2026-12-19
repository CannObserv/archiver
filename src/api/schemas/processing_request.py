"""Pydantic IO schemas for processing requests (archiver#662 slice C)."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

ProcessorName = Literal["audio_features", "align"]

InlineReason = Literal["not_json", "too_large", "reader_not_configured", "unavailable"]


class ProcessingRequestCreate(BaseModel):
    """Request body for ``POST /processing-requests``."""

    model_config = {"extra": "forbid"}
    processor: ProcessorName = Field(
        description=(
            "`audio_features`: the speech envelope of one analysis copy. `align`: per-Segment "
            "offsets between two envelopes. `extract` is Watcher's and is not offered."
        )
    )
    inputs: list[str] = Field(
        min_length=1,
        max_length=2,
        description=(
            "Digests, bare hex or `sha256:<hex>`, in order. `audio_features`: one, the "
            "`content_fingerprint` of a stored `analysis-audio/1` output. `align`: two, "
            "reference then target, each the `output.digest` of a stored `audio_features` "
            "request. Archiver derives every store URI; none is taken."
        ),
    )
    spec: dict[str, Any] | None = Field(
        default=None,
        description=(
            "The processor's spec (co-core `FeaturesSpec` / `AlignSpec`), integers only. "
            "Omitted fields take their defaults; it is sent, and stored, whole."
        ),
    )


class ProcessInputOut(BaseModel):
    """One input as sent: the store URI Archiver derived, and the digest."""

    uri: str
    digest: str = Field(description="Bare hex.")


class ProcessingOutputOut(BaseModel):
    """What the deciding ``processing_complete`` fact reported."""

    empty: bool = Field(description="A result with nothing stored, not a failure.")
    digest: str | None = Field(description="`sha256:<hex>`; null when empty.")
    uri: str | None = Field(description="Where Processor stored it; null when empty.")
    size_bytes: int
    media_type: str
    processor_version: str | None = Field(description="Reported, never part of the cache key.")
    spec_fingerprint: str | None = Field(description="Processor's fingerprint of the spec run.")
    spec_schema_version: int | None


class ProcessingRequestOut(BaseModel):
    """A processing request: what was asked, its latest command, and what came back."""

    request_id: str
    processor: str
    info_source_id: str = Field(
        description="The source the work concerns, derived from the inputs."
    )
    inputs: list[ProcessInputOut]
    spec: dict[str, Any] = Field(description="The spec as sent, whole.")
    spec_fingerprint: str = Field(description="co-core's fingerprint of `spec`, at the request.")
    media_type: str | None
    state: Literal["queued", "requested", "stored", "failed", "abandoned"] = Field(
        description=(
            "`queued` waits for a free slot (or for issuance to be on); `requested` is sent; "
            "the rest are closed. `stored` includes an empty outcome."
        )
    )
    reason: str | None = Field(description="Why it failed or was abandoned.")
    detail: str | None
    output: ProcessingOutputOut | None = Field(description="Null until stored.")
    output_inline: Any | None = Field(
        description=(
            "A stored JSON output (an alignment) of at most 1 MiB, read and hash-checked: "
            "null otherwise, with `output_inline_reason` saying why."
        )
    )
    output_inline_reason: InlineReason | None = Field(
        description=(
            "Why a stored, non-empty output isn't inline: `not_json` (an envelope), "
            "`too_large`, `reader_not_configured`, `unavailable` (the read failed). Null when "
            "inlined or when there is no output."
        )
    )
    command_id: str | None = Field(description="The latest command's id; null until sent.")
    attempt: int | None = Field(description="The latest command's attempt number.")
    created_at: datetime
    issued_at: datetime | None
    closed_at: datetime | None
