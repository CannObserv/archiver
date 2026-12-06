"""FetchDiscontinuityRow: an acknowledged change to how a source is fetched (archiver#567 D1)."""

from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func
from sqlalchemy.orm import Mapped, mapped_column
from ulid import ULID

from src.core.browser_wait import wait_summary
from src.core.models.base import Base, ULIDType, generate_ulid

#: What moved. ``render`` is #379's mode; ``user_agent`` is #376 D3's resolved UA;
#: ``wait`` is #615's browser wait condition, as ``browser_wait.wait_text``.
DISCONTINUITY_FIELDS: tuple[str, ...] = ("render", "user_agent", "wait")
#: How the change was made. ``backfill`` is a row written by hand from the
#: WARNING, for a change made before this table existed (D8).
DISCONTINUITY_SURFACES: tuple[str, ...] = ("api", "dashboard", "backfill")


def _in(column: str, values: tuple[str, ...]) -> str:
    return f"{column} IN ({', '.join(repr(v) for v in values)})"


class FetchDiscontinuityRow(Base):
    """One source's fetch settings moving, written in the save's own transaction.

    A render flip or a user-agent change moves the bytes Replicator stores for
    the same URL, so the next comparison of two observations may show the
    change, not the source. This row is the durable record; readers derive their
    labels from it at read time (``src.core.services.fetch_discontinuity``).
    Immutable, kept forever, one row per source a save moves.

    ``changed_at`` defaults to the transaction's start: before the commit, so
    before Watcher can issue a fetch under the new settings (D2). Actors are ids
    only, so the production read role reads the table whole (archiver#348).
    """

    __tablename__ = "fetch_discontinuities"

    fetch_discontinuity_id: Mapped[ULID] = mapped_column(
        ULIDType(), primary_key=True, default=generate_ulid
    )
    info_source_id: Mapped[ULID] = mapped_column(
        ULIDType(),
        ForeignKey("information.info_sources.info_source_id", ondelete="CASCADE"),
        nullable=False,
    )
    field: Mapped[str] = mapped_column(Text, nullable=False)
    before_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    """For ``user_agent``, ``NULL`` is Watcher's pin (no override); for ``wait``,
    no condition."""
    after_value: Mapped[str | None] = mapped_column(Text, nullable=True)
    domain_name: Mapped[str | None] = mapped_column(Text, nullable=True)
    """The host whose Domain save moved this source (#376); ``NULL`` for a source save."""
    changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    surface: Mapped[str] = mapped_column(Text, nullable=False)
    changed_by: Mapped[ULID | None] = mapped_column(
        ULIDType(),
        ForeignKey("information.app_users.id", ondelete="SET NULL"),
        nullable=True,
    )
    changed_by_key: Mapped[ULID | None] = mapped_column(
        ULIDType(),
        ForeignKey("information.api_keys.id", ondelete="SET NULL"),
        nullable=True,
    )
    """The API key that saved it; ``NULL`` for a dashboard save."""

    @property
    def summary(self) -> str:
        """What moved, in one phrase: ``render http → browser``; the UA's ``None`` reads as
        Watcher's default. The dashboard, revision detail and the notification NOTE share it."""
        if self.field == "user_agent":
            before = self.before_value or "Watcher's default"
            after = self.after_value or "Watcher's default"
            return f"user agent {before} → {after}"
        if self.field == "wait":
            return f"wait {wait_summary(self.before_value)} → {wait_summary(self.after_value)}"
        return f"{self.field} {self.before_value} → {self.after_value}"

    __mapper_args__ = {"eager_defaults": True}

    __table_args__ = (
        CheckConstraint(_in("field", DISCONTINUITY_FIELDS), name="ck_fetch_discontinuities_field"),
        CheckConstraint(
            _in("surface", DISCONTINUITY_SURFACES), name="ck_fetch_discontinuities_surface"
        ),
        CheckConstraint(
            "field <> 'render' OR ("
            "before_value IS NOT NULL AND after_value IS NOT NULL"
            " AND before_value IN ('http', 'browser') AND after_value IN ('http', 'browser'))",
            name="ck_fetch_discontinuities_render_values",
        ),
        CheckConstraint(
            "before_value IS DISTINCT FROM after_value", name="ck_fetch_discontinuities_moved"
        ),
        Index("ix_fetch_discontinuities_source_changed", "info_source_id", "changed_at"),
        {"schema": "information"},
    )
