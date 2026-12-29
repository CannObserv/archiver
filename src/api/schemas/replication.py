"""Pydantic IO schemas for copying an item's current version (archiver#748)."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

from src.api.schemas.info_item import InfoItemRepSpecOut


class ReplicateRequest(BaseModel):
    """Optional request body for ``POST …/rep-spec-assignments/{id}/replicate``."""

    model_config = {"extra": "forbid"}
    refresh: bool = Field(
        default=False,
        description=(
            "Send the copy again even when this version is already stored. It puts back a "
            "missing file and never replaces one: matching bytes change nothing, and "
            "different bytes end in `failed` with `destination_conflict`, the stored copy "
            "untouched. An open command is still returned: it is making the copy anyway."
        ),
    )


class ReplicationCommandOut(BaseModel):
    """One command to copy one version to one assignment's destination."""

    command_id: str = Field(description="Id of this command.")
    state: Literal["requested", "complete", "failed", "abandoned", "skipped"] = Field(
        description=(
            "`requested` is on its way; with a `reason`, an attempt failed and it is "
            "being retried. `complete` is stored at `public_url`. `failed` says why in "
            "`reason`; `abandoned` got no answer in time; `skipped` was refused before "
            "anything was sent."
        )
    )
    reason: str | None = Field(
        description=(
            "Why it failed, was abandoned or skipped, or is being retried. An open "
            "vocabulary: show it, don't branch on every value."
        )
    )
    detail: str | None = Field(description="More about `reason`, in words, if there is more.")
    source_revision_id: str = Field(
        description="The version it copies: `GET /source-revisions/{id}` reads it."
    )
    captured_at: datetime = Field(
        description="UTC timestamp when that version was first captured, not when it was copied."
    )
    destination: str | None = Field(
        description="Path in the destination store. Null when it was skipped before one rendered."
    )
    public_url: str | None = Field(description="Where this copy landed. Null until `complete`.")
    issued_at: datetime = Field(description="UTC timestamp of the request.")
    closed_at: datetime | None = Field(
        description="UTC timestamp when it was stored, failed, abandoned or skipped."
    )


class InfoItemRepSpecDetailOut(InfoItemRepSpecOut):
    """One RepSpec assignment, with the command that shows its current state."""

    command: ReplicationCommandOut | None = Field(
        description=(
            "The assignment's latest command, or the one `command_id` asked for. Null "
            "when it has never had one."
        )
    )


class ReplicateNowOut(BaseModel):
    """What ``replicate_now`` came to. The assignment stands either way."""

    outcome: Literal["requested", "refused"] = Field(
        description="`requested` issued `command`; `refused` copied nothing, and `code` says why."
    )
    code: str | None = Field(
        description="Why it was refused: the codes `POST …/replicate` answers a 422 with."
    )
    message: str | None = Field(description="The refusal in words.")
    command: ReplicationCommandOut | None = Field(
        description=(
            "The command issued, or the `skipped` row that records the refusal. Null when "
            "there was no version to consider."
        )
    )


class InfoItemRepSpecAssignedOut(InfoItemRepSpecOut):
    """A new RepSpec assignment, and what became of ``replicate_now``."""

    replicate_now: ReplicateNowOut | None = Field(
        default=None,
        description="Null when `replicate_now` wasn't asked for: nothing was copied.",
    )
