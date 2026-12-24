"""Information Source — URL + ordered list of extraction specs."""

from datetime import UTC, datetime

from sqlalchemy import CheckConstraint, DateTime, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column
from ulid import ULID

from src.core.models.base import Base, ULIDType, generate_ulid


class InfoSource(Base):
    """An InfoSource — a URL and how to extract content from it.

    ``source_specs`` is a mutable ordered list of extraction specs. The first
    element is the primary strategy; subsequent elements are fallbacks, tried in
    order; the first spec whose extraction is non-empty wins. ``spec_position > 0``
    means a fallback was used, the selector-rot signal, except under ``raw_bytes`` (the
    file has no readable text). All specs must share a content-kind family;
    ``full_page`` pairs with any, and ``raw_bytes`` stands alone or comes last after it
    (validated at write time by ``create_info_source`` / ``update_info_source_specs``;
    ``families.py``).

    Multiple InfoSources may share the same URL when different InfoItems derive
    distinct semantic content from that URL using different extraction strategies.
    URL is immutable after creation; ``source_specs`` is mutable.
    """

    __tablename__ = "info_sources"

    info_source_id: Mapped[ULID] = mapped_column(
        ULIDType(), primary_key=True, default=generate_ulid
    )
    url: Mapped[str] = mapped_column(Text, nullable=False)
    source_specs: Mapped[list] = mapped_column(JSONB, nullable=False)
    domain_name: Mapped[str | None] = mapped_column(String(253), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        server_default=func.now(),
    )
    # none_as_null: clearing the policy (``= None``) must store SQL NULL, not
    # JSON ``null``, or the sweep and the trigger would read a document.
    capture_policy: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    """What a viewport capture of this source sends, and whether each new
    revision triggers one (archiver#380 slice C, D2/D3). A
    ``src.core.capture_policy.CapturePolicy`` document, validated on write;
    ``NULL`` = no policy: on-demand captures use the default profile and no
    revision triggers one."""
    render: Mapped[str] = mapped_column(
        String(16), nullable=False, default="http", server_default="http"
    )
    """How this source's ``content.fetch`` is carried out (archiver#379): ``http``,
    a plain request, or ``browser``, Replicator's confined renderer (replicator#63).
    Announced on ``info.registry`` beside ``active``, ``http`` as ``null``
    (``src.core.services.registry_announcement.wire_render``). Changed only through
    ``set_render``: a change is a fingerprint discontinuity."""
    wait: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True), nullable=True)
    """What a ``browser`` fetch waits for after ``load`` before Replicator stores
    the DOM (archiver#615, cannobserv#820): a ``src.core.browser_wait.BrowserWait``
    map, stored canonical. ``NULL`` = no condition: store at ``load``. Only under
    ``render = 'browser'`` (``ck_info_sources_wait_browser``; co-core's Emit refuses
    any other pairing). Announced beside ``render``; changed only through
    ``set_render``, where a change is a fingerprint discontinuity."""
    last_observed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    """When Watcher last successfully extracted this source — verified current
    as of T, whether or not the content changed (archiver#151).

    A provenance fact, not a dashboard convenience: materially stronger than
    "no record of a change", which conflates *verified same* with *never
    looked*. Two properties downstream readers must hold:

    - **Reported, not locally verified.** Watcher's claim on
      ``info.watch-status`` is the only source; there is no cross-check.
    - **A lower bound, not exact freshness.** The producer coalesces publishes,
      so this under-reports by up to the republish period.

    Written only by the watch-status consumer, monotonically (never backwards),
    and only when the observation postdates the current active binding — an
    observation older than the binding says nothing about *this* source.
    """

    __table_args__ = (
        Index("ix_info_sources_url", "url"),
        # Three read paths filter or group by domain_name (domain detail page +
        # its COUNT, domain list GROUP BY). The index was dropped in fff827419c6c
        # alongside the FK as ORM/DB alignment cleanup, not for cost reasons;
        # restored here — without the FK — now that the table is expected to grow.
        Index("ix_info_sources_domain_name", "domain_name"),
        # co-core's RenderMode exactly (tests/core/services/test_render_mode.py).
        CheckConstraint("render IN ('http', 'browser')", name="ck_info_sources_render"),
        # A wait beside http makes every announcement of the source raise (#615).
        CheckConstraint("wait IS NULL OR render = 'browser'", name="ck_info_sources_wait_browser"),
        {"schema": "information"},
    )
