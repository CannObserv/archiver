"""Media preservation: the request, its ``content.media`` commands, and their outputs.

archiver#662 slice B, to #410's Q7 decision. A client asks Archiver to preserve
an Information Item's media (``MediaPreservation``). Archiver sends one or more
``content.media`` commands for it (``MediaCommand``: a first one, and at most one
re-issue). Replicator answers on ``content.artifacts``, reporting each output on
its own (``MediaOutput``).

The preservation and the command are separate because the resource the caller
polls outlives any one command. It exists ``queued`` before a command is sent
(the issuance switch is off, or the in-flight limit is reached) and keeps its id
across a re-issue.
"""

from datetime import UTC, datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column
from ulid import ULID

from src.core.models.base import Base, ULIDType, generate_ulid


class MediaPreservation(Base):
    """One request to preserve an item's media, and what became of it.

    States: ``queued`` → ``requested`` → ``stored`` | ``failed`` | ``abandoned``.

    **What was asked** is recorded verbatim: the outputs, the item's ``kind``, the
    URL, and the destination as sent (the assignment's provider, alias, options
    and the rendered ``stems``). The command carries resolved values only, so the
    row is the only record of what was asked.

    **What came back** is taken from the first ``media_stored`` (``tools``,
    ``fetched``, and the ``media_outputs`` rows). The first success decides.
    """

    __tablename__ = "media_preservations"

    preservation_id: Mapped[ULID] = mapped_column(
        ULIDType(), primary_key=True, default=generate_ulid
    )
    info_item_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.info_items.info_item_id", ondelete="CASCADE"),
        nullable=False,
    )
    info_source_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.info_sources.info_source_id", ondelete="CASCADE"),
        nullable=False,
    )

    # What was asked.
    url: Mapped[str] = mapped_column(Text, nullable=False)
    outputs: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    kind: Mapped[str | None] = mapped_column(String(10), nullable=True)
    """The item's kind, ``video`` or ``audio``: fills ``full``'s ``media.*``."""
    info_item_rep_spec_id: Mapped[ULID | None] = mapped_column(
        ULIDType(),
        ForeignKey("information.info_item_rep_specs.id", ondelete="SET NULL"),
        nullable=True,
    )
    """The media assignment the stems were rendered from; ``None`` when only
    ``analysis-audio/1`` was asked, which files nothing there."""
    destination: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    """The command's ``destination`` as sent, or ``None``."""
    source_credentials_alias: Mapped[str | None] = mapped_column(Text, nullable=True)
    refresh: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )

    # Lifecycle.
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """When the first command went out; ``None`` while queued."""
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # What came back (``media_stored``).
    tools: Mapped[dict | None] = mapped_column(JSONB, nullable=True)
    fetched: Mapped[list | None] = mapped_column(JSONB, nullable=True)
    stored_command_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    """The command whose ``media_stored`` decided the outputs."""

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'requested', 'stored', 'failed', 'abandoned')",
            name="ck_media_preservations_state",
        ),
        CheckConstraint(
            "kind IS NULL OR kind IN ('video', 'audio')", name="ck_media_preservations_kind"
        ),
        # The dispatcher's scan: oldest queued first.
        Index(
            "ix_media_preservations_queued",
            "created_at",
            postgresql_where=text("state = 'queued'"),
        ),
        # The request's "already covered?" lookup.
        Index("ix_media_preservations_item_source", "info_item_id", "info_source_id"),
        {"schema": "information"},
    )


class MediaCommand(Base):
    """One ``content.media`` command sent for a preservation.

    Capture's shape: the ``command_id`` mapping is durable before the XADD (it is
    written in the outbox transaction), and the open commands are a query. That
    query is also the in-flight count the throttle reads. States: ``requested`` →
    ``stored`` | ``failed`` | ``abandoned``.
    """

    __tablename__ = "media_commands"

    command_id: Mapped[str] = mapped_column(Text, primary_key=True)
    preservation_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.media_preservations.preservation_id", ondelete="CASCADE"),
        nullable=False,
    )
    reissue_of: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("information.media_commands.command_id", ondelete="SET NULL"),
        nullable=True,
    )
    attempt: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default=text("1")
    )
    issued_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Replicator's producer-owned token, or the reaper's local one. Opaque."""
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_code: Mapped[int | None] = mapped_column(Integer, nullable=True)
    attempts: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """Replicator's own attempt count, from ``media_failed``."""
    terminal: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_fact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('requested', 'stored', 'failed', 'abandoned')",
            name="ck_media_commands_state",
        ),
        CheckConstraint("attempt >= 1", name="ck_media_commands_attempt"),
        # The reaper's scan and the throttle's count.
        Index(
            "ix_media_commands_open",
            "issued_at",
            postgresql_where=text("closed_at IS NULL AND state = 'requested'"),
        ),
        Index("ix_media_commands_preservation", "preservation_id"),
        {"schema": "information"},
    )


class MediaOutput(Base):
    """One output of a preservation, as a fact reported it.

    Written from ``media_stored``, and from a terminal ``media_failed`` that
    carries ``outputs``. ``content_fingerprint`` is the stored file's sha256 as
    bare hex: slice C looks up an ``analysis-audio/1`` copy by it.

    ``kept_uri`` (archiver#700) is a kept output's copy in Replicator's permanent
    store, as reported, never derived. It is independent of ``status``: a
    ``failed`` output whose destination copy failed may still have one. Six rows
    stored before archiver#700 have theirs from Replicator's manifest, not a fact
    (archiver#709, migration ``709c4e8a1d36``).
    """

    __tablename__ = "media_outputs"

    preservation_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.media_preservations.preservation_id", ondelete="CASCADE"),
        primary_key=True,
    )
    output: Mapped[str] = mapped_column(Text, primary_key=True)
    status: Mapped[str] = mapped_column(String(20), nullable=False)
    command_id: Mapped[str | None] = mapped_column(Text, nullable=True)
    """The command whose fact reported this output."""
    content_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    public_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    media_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    source_sha256: Mapped[str | None] = mapped_column(Text, nullable=True)
    method: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    kept_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    """The permanent copy, ``gs://<bucket>/blobs/<sha256>.bin``; null when none was kept."""

    __table_args__ = (
        CheckConstraint(
            "status IN ('stored', 'failed', 'not_applicable')",
            name="ck_media_outputs_status",
        ),
        Index("ix_media_outputs_fingerprint", "content_fingerprint"),
        {"schema": "information"},
    )
