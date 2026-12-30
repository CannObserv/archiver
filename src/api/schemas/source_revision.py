"""Pydantic schemas for SourceRevision create / read / patch."""

from datetime import datetime

from pydantic import BaseModel, Field, field_validator

# The fingerprint spelling is a domain rule, not an HTTP one — the bus ingest
# path applies the same check with no Pydantic layer to lean on.
from src.core.fingerprints import is_valid_fingerprint


class SourceRevisionCreate(BaseModel):
    """Request body for POST /source-revisions.

    ``source_revision_id`` is optional and may be supplied by the client so
    the scratch file at ``content_cache_uri`` can be written under its final
    filename BEFORE the POST round-trips. When
    omitted, the server allocates a ULID. Idempotency on
    ``(info_source_id, content_fingerprint)`` still wins on re-POST —
    a client-supplied ULID is honored on fresh inserts only; existing
    rows are returned as-is.
    """

    info_source_id: str
    content_fingerprint: str
    captured_at: datetime
    source_revision_id: str | None = None
    content_size_bytes: int | None = None
    content_media_type: str | None = None
    content_cache_uri: str | None = None
    content_cache_expires_at: datetime | None = None

    @field_validator("content_fingerprint")
    @classmethod
    def _fingerprint_format(cls, v: str) -> str:
        """Require sha256:<64 lowercase hex>."""
        if not is_valid_fingerprint(v):
            raise ValueError("must match 'sha256:<64 lowercase hex>'")
        return v


class KeptFileOut(BaseModel):
    """The raw file behind a revision, in the permanent store."""

    content_fingerprint: str = Field(
        description=(
            "sha256 of the raw file, bare hex with no `sha256:` prefix. Not the "
            "revision's own `content_fingerprint`, which is of the extracted text."
        )
    )
    uri: str = Field(description="Where the permanent copy is: `gs://<bucket>/blobs/<sha256>.bin`.")
    size_bytes: int | None = Field(
        description="Size of the raw file, as the permanent store reported it, if recorded."
    )
    media_type: str | None = Field(description="MIME type the origin served it as, if recorded.")
    media_type_mismatch: str | None = Field(
        description=(
            "How the served type contradicts the source URL's extension, naming both, "
            "e.g. a `.pdf` URL that answered `text/html`. A flag only: the file is kept "
            "either way. Null when they agree, or when either one names no kind of file."
        )
    )


class SourceRevisionOut(BaseModel):
    """Response body for source-revision endpoints."""

    source_revision_id: str = Field(description="ULID identifying this SourceRevision.")
    info_source_id: str = Field(
        description="ULID of the InfoSource this revision was captured from."
    )
    content_fingerprint: str = Field(
        description=(
            "Content hash in 'sha256:<64 hex chars>' format. "
            "Together with info_source_id, forms the idempotency key."
        )
    )
    captured_at: datetime = Field(
        description="UTC timestamp when the content was fetched and this revision recorded."
    )
    content_size_bytes: int | None = Field(
        description="Size of the fetched content in bytes, if recorded."
    )
    content_media_type: str | None = Field(
        description="MIME type of the fetched content (e.g. 'text/html'), if recorded."
    )
    content_cache_uri: str | None = Field(
        description=(
            "Watcher's scratch-file URI for the cached fetch (e.g. a file:// path). "
            "Null after cache expiry or explicit clearance."
        )
    )
    content_cache_expires_at: datetime | None = Field(
        description="UTC timestamp after which the cached content at content_cache_uri expires."
    )
    source_media_type: str | None = Field(
        default=None,
        description=(
            "MIME type the origin served, as against content_media_type, which "
            "describes the extracted content. Null on rows written through this "
            "API — only the content.revisions consumer observes it."
        ),
    )
    spec_fingerprint: str | None = Field(
        default=None,
        description=(
            "Identifies the source_specs the producer extracted under, as of the "
            "most recent observation. Recorded and compared, never enforced: a "
            "value differing from the InfoSource's current specs does not "
            "invalidate the revision. Null on rows written through this API."
        ),
    )
    spec_match: str | None = Field(
        default=None,
        description=(
            "Result of comparing spec_fingerprint against the InfoSource's specs: "
            "'current' (matched — see spec_position), 'superseded' (well-formed "
            "but matching none of them), or 'incomparable' (an unrecognised "
            "derivation or a malformed value, which is never treated as a "
            "mismatch). Reflects the most recent observation of this revision, "
            "not the one that created it. Null when no spec_fingerprint was "
            "reported."
        ),
    )
    spec_position: int | None = Field(
        default=None,
        description=(
            "Which source_specs index the producer extracted under; set only when "
            "spec_match is 'current'. 0 is the primary spec; anything higher means "
            "a fallback was used: specs are tried in order and the first whose "
            "extraction is non-empty wins, so the primary stopped matching (selector rot), or, "
            "when the spec used is raw_bytes, the file has no readable text. "
            "Refreshed with spec_match on re-observation."
        ),
    )
    command_id: str | None = Field(
        default=None,
        description=(
            "Correlation id of the content.fetch command behind these bytes. Null "
            "on rows written through this API."
        ),
    )
    file: KeptFileOut | None = Field(
        default=None,
        description=(
            "The raw file this revision was extracted from, once it is in the "
            "permanent store. Null until then, and on a revision only ever written "
            "through this API, which records no raw digest."
        ),
    )


class SourceVersionOut(BaseModel):
    """One saved version of a source, in its list (archiver#745).

    ``GET /source-revisions/{id}`` reads the rest. The temporary cache address is not
    here: nothing outside the host can open it.
    """

    source_revision_id: str = Field(description="ULID identifying this version.")
    info_source_id: str = Field(description="ULID of the InfoSource it was captured from.")
    captured_at: datetime = Field(
        description="When this version was first captured (UTC). A later return to it is not shown."
    )
    current: bool = Field(
        description=(
            "Whether this is what the source served when it was last fetched. True of one "
            "version, and not always the newest: a page can change back to an older one."
        )
    )
    content_fingerprint: str = Field(
        description=(
            "`sha256:<64 hex chars>` of what the source's specs extract: the text, or "
            "under `raw_bytes` the file itself."
        )
    )
    content_size_bytes: int | None = Field(
        description="Size in bytes of what the specs extract, if recorded."
    )
    content_media_type: str | None = Field(
        description="MIME type of what the specs extract, if recorded."
    )
    source_media_type: str | None = Field(
        description="MIME type the site served, e.g. `application/pdf`, if recorded."
    )
    file: KeptFileOut | None = Field(
        description="The raw file, once it is in the permanent store. Null until then."
    )
    public_urls: list[str] = Field(
        description=(
            "Every public address this version was copied to, first copied first; [] when it "
            "never was. Includes copies made under an assignment that is now deactivated."
        )
    )


class SourceRevisionCachePatch(BaseModel):
    """Request body for PATCH /source-revisions/{id}.

    Both fields are optional (omitting leaves the DB column untouched).
    Supplying ``null`` explicitly clears the field.
    Use ``model_dump(exclude_unset=True)`` to distinguish omitted from null.
    """

    model_config = {"extra": "forbid"}

    content_cache_uri: str | None = None
    content_cache_expires_at: datetime | None = None
