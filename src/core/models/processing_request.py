"""Processing requests: a client's ask, its ``content.process`` commands (archiver#662 slice C).

A client asks Archiver to run one of Processor's media transforms
(``audio_features``, ``align``) over inputs Archiver recorded
(``ProcessingRequest``). Archiver sends one or more ``content.process`` commands
for it (``ProcessingCommand``: a first one, and at most one re-issue), and
Processor answers on ``content.derived``.

The request and the command are separate for media preservation's reason: the
resource a caller polls exists ``queued`` before any command is sent, and keeps
its id across a re-issue. It is also the cache index: (``processor``,
``input_digests``, ``spec_fingerprint``) names a result, so a repeat request is
answered from the row that already holds it.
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


class ProcessingRequest(Base):
    """One request for a processor's output over recorded inputs, and what became of it.

    States: ``queued`` → ``requested`` → ``stored`` | ``failed`` | ``abandoned``.
    ``stored`` covers an ``empty`` outcome too: that is a result, not a failure.

    **What was asked** is recorded as sent: the inputs as ``{uri, digest}`` pairs,
    the whole spec (its processor model's ``to_spec()``), the fingerprint
    computed for it, and the ``media_type`` the contract fixes per processor.

    **What came back** is taken from the first success (``processing_complete``),
    which outranks any failure or abandon: the output's
    digest, URI, size and type, ``processor_version`` (recorded, never keyed) and
    the fact's own ``spec_fingerprint``, which is what a cache hit matches on.
    A terminal failure records its ``reason``, ``detail`` and ``processor_version``:
    a failed ``extraction_error`` with a ``processor_version`` is a cached verdict
    (archiver#704).
    """

    __tablename__ = "processing_requests"

    request_id: Mapped[ULID] = mapped_column(ULIDType(), primary_key=True, default=generate_ulid)
    processor: Mapped[str] = mapped_column(String(32), nullable=False)
    info_source_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.info_sources.info_source_id", ondelete="CASCADE"),
        nullable=False,
    )
    """Reporting only, as on the command: the source the work concerns."""

    # What was asked.
    input_digests: Mapped[list[str]] = mapped_column(ARRAY(Text), nullable=False)
    """Bare hex, in the command's order: ``input_digest`` then ``extra_inputs``."""
    inputs: Mapped[list] = mapped_column(JSONB, nullable=False)
    spec: Mapped[dict] = mapped_column(JSONB, nullable=False)
    spec_fingerprint: Mapped[str] = mapped_column(Text, nullable=False)
    """co-core's ``spec_fingerprint`` of ``spec``, computed at the request."""
    media_type: Mapped[str | None] = mapped_column(Text, nullable=True)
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
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    # What came back (the first success, outranking any failure or abandon).
    empty: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    output_digest: Mapped[str | None] = mapped_column(Text, nullable=True)
    """``sha256:<hex>``, as Processor spells it."""
    output_uri: Mapped[str | None] = mapped_column(Text, nullable=True)
    output_size_bytes: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    output_media_type: Mapped[str | None] = mapped_column(Text, nullable=True)
    processor_version: Mapped[str | None] = mapped_column(Text, nullable=True)
    fact_spec_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    spec_schema_version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    decided_by_command_id: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'requested', 'stored', 'failed', 'abandoned')",
            name="ck_processing_requests_state",
        ),
        CheckConstraint(
            "processor IN ('audio_features', 'align')", name="ck_processing_requests_processor"
        ),
        # The dispatcher's scan: oldest queued first.
        Index(
            "ix_processing_requests_queued",
            "created_at",
            postgresql_where=text("state = 'queued'"),
        ),
        # The cache lookup: every branch of ``_cached`` filters on these two; the
        # fingerprint it then matches differs by branch (a stored hit's is the fact's).
        Index("ix_processing_requests_key", "processor", "input_digests"),
        # An ``align`` input is resolved by an envelope's digest.
        Index("ix_processing_requests_output_digest", "output_digest"),
        # ``source_views``' page and count, and the ``info_sources`` cascade (archiver#690).
        Index("ix_processing_requests_info_source", "info_source_id"),
        {"schema": "information"},
    )


class ProcessingCommand(Base):
    """One ``content.process`` command sent for a request.

    Media's shape: the ``command_id`` mapping is durable before the XADD, and the
    open commands are the in-flight count the throttle reads. States:
    ``requested`` → ``stored`` | ``failed`` | ``abandoned``.
    """

    __tablename__ = "processing_commands"

    command_id: Mapped[str] = mapped_column(Text, primary_key=True)
    request_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.processing_requests.request_id", ondelete="CASCADE"),
        nullable=False,
    )
    reissue_of: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("information.processing_commands.command_id", ondelete="SET NULL"),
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
    """Processor's token, or a local one (the reaper's, a re-issue's). Opaque."""
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    terminal: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_fact_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('requested', 'stored', 'failed', 'abandoned')",
            name="ck_processing_commands_state",
        ),
        CheckConstraint("attempt >= 1", name="ck_processing_commands_attempt"),
        # The reaper's scan and the throttle's count.
        Index(
            "ix_processing_commands_open",
            "issued_at",
            postgresql_where=text("closed_at IS NULL AND state = 'requested'"),
        ),
        Index("ix_processing_commands_request", "request_id"),
        {"schema": "information"},
    )
