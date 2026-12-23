"""Pydantic IO schemas for retrievals (archiver#714 slice C)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.api.schemas.source_revision import KeptFileOut


class RetrievalCreate(BaseModel):
    """Optional request body for ``POST /info-items/{id}/retrievals``."""

    model_config = {"extra": "forbid"}
    refresh: bool = Field(
        default=False,
        description=(
            "Fetch again even when the source is already kept. An open retrieval is "
            "still returned: it is fetching anyway."
        ),
    )


class RetrievalOut(BaseModel):
    """One fetch of an item's active source, and what became of it."""

    retrieval_id: str = Field(description="ULID of this retrieval.")
    info_item_id: str = Field(description="ULID of the InfoItem it is for.")
    info_source_id: str = Field(
        description="ULID of the source that was active when it was asked for."
    )
    state: Literal[
        "queued", "requested", "retrieved", "kept", "failed", "abandoned", "superseded"
    ] = Field(
        description=(
            "`queued` waits to be sent; `requested` is sent; `retrieved` has its "
            "revision, and its bytes are on their way to the permanent store; `kept` is "
            "done. `failed` says why in `reason`; `abandoned` got no answer in time; "
            "`superseded` means the item left the source first."
        )
    )
    reason: str | None = Field(
        description=(
            "Why it failed or was abandoned. On a `queued` one, why Watcher last "
            "refused it. An open vocabulary: show it, don't branch on every value."
        )
    )
    detail: str | None = Field(description="More about `reason`, in words, if there is more.")
    http_status: int | None = Field(
        description="The status the origin answered with, when a failed fetch had one."
    )
    command_id: str | None = Field(
        description=(
            "The latest check command sent for it. Null until sent, and when a "
            "scheduled check answered first."
        )
    )
    created_at: datetime = Field(description="UTC timestamp of the request.")
    issued_at: datetime | None = Field(description="UTC timestamp when it was last sent.")
    next_attempt_at: datetime | None = Field(
        description="A refused one is not sent again before this UTC timestamp."
    )
    retrieved_at: datetime | None = Field(
        description="UTC timestamp when its revision was recorded."
    )
    closed_at: datetime | None = Field(
        description="UTC timestamp when it was kept, failed, abandoned or superseded."
    )
    source_revision_id: str | None = Field(
        description="The revision that answered it: `GET /source-revisions/{id}` reads it."
    )
    file: KeptFileOut | None = Field(description="The raw file it kept. Null until `kept`.")
