"""Retrieval: one fetch of an item's active source, tracked to kept bytes (archiver#714)."""

from datetime import UTC, datetime

from sqlalchemy import (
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
from sqlalchemy.orm import Mapped, mapped_column
from ulid import ULID

from src.core.models.base import Base, ULIDType, generate_ulid


class Retrieval(Base):
    """One ask for the bytes behind an item's active source, and what became of it.

    Separate from watching: ``watch_active`` says whether Watcher checks on a
    schedule, a row here says one fetch is wanted. ``src.core.services.retrievals``
    owns every write.

    States: ``queued`` → ``requested`` → ``retrieved`` (the revision exists) →
    ``kept`` (its bytes are in the permanent store), or ``failed`` /
    ``abandoned`` / ``superseded`` (the source was unbound first). Open is
    ``queued`` or ``requested``: an item has at most one.
    """

    __tablename__ = "retrievals"

    retrieval_id: Mapped[ULID] = mapped_column(ULIDType(), primary_key=True, default=generate_ulid)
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
    """The active source when it was asked for: what a fetch must be of to answer it."""
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    """When it was asked for: a fetch must be issued at or after this to answer it."""

    state: Mapped[str] = mapped_column(String(20), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    """Why it failed or was abandoned, or, while ``queued``, why its last command was
    refused. Watcher's token verbatim, or a local one. Opaque."""
    detail: Mapped[str | None] = mapped_column(Text, nullable=True)
    http_status: Mapped[int | None] = mapped_column(Integer, nullable=True)
    """The origin's status, when Watcher reported one."""

    # The command, and the retries after a passing refusal.
    command_id: Mapped[str | None] = mapped_column(
        Text,
        ForeignKey("information.watch_check_commands.command_id", ondelete="SET NULL"),
        nullable=True,
    )
    """The latest ``info.watch-check`` command. ``None`` if none was needed: a scheduled
    check can answer a queued row."""
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    requeues: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=0, server_default=text("0")
    )
    next_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    """Not sent before this; set by a refusal."""

    # The answer.
    source_revision_id: Mapped[ULID | None] = mapped_column(
        ULIDType(),
        ForeignKey("information.source_revisions.source_revision_id", ondelete="SET NULL"),
        nullable=True,
    )
    retrieved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'requested', 'retrieved', 'kept', 'failed', 'abandoned', "
            "'superseded')",
            name="ck_retrievals_state",
        ),
        # One open retrieval per item, whatever path asked twice.
        Index(
            "uq_retrievals_open",
            "info_item_id",
            unique=True,
            postgresql_where=text("state IN ('queued', 'requested')"),
        ),
        # The dispatcher's scan (oldest queued first), its open count and the reaper's.
        Index(
            "ix_retrievals_unsettled",
            "state",
            "created_at",
            postgresql_where=text("state IN ('queued', 'requested', 'retrieved')"),
        ),
        # An item's list, newest first, and the cascade from info_items.
        Index("ix_retrievals_item", "info_item_id", "created_at"),
        # The answer rule's lookup, and the cascade from info_sources.
        Index("ix_retrievals_source", "info_source_id"),
        # The refusal's lookup, and the SET NULL from watch_check_commands.
        Index("ix_retrievals_command", "command_id"),
        # ``kept``'s lookup, and the SET NULL from source_revisions.
        Index("ix_retrievals_revision", "source_revision_id"),
        {"schema": "information"},
    )
