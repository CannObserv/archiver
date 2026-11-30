"""A source's fetch render mode: Archiver's policy, carried on ``info.registry`` (archiver#379).

``InfoSource.render`` says how Watcher's ``content.fetch`` for the source is
carried out: ``http``, a plain request (today's fetch), or ``browser``, which
Replicator loads in its confined renderer and stores as the DOM at the ``load``
event (replicator#63). Archiver records it; Watcher puts it on the command
(watcher#414, which also stops replaying conditional-GET validators under
``browser``); Replicator carries it out. Both announced support before any
source here could be set to ``browser``, which co-core's issuer MUST requires.

**The wire maps ``http`` to ``null``.** co-core reads ``None`` as "no opinion,
fetch over ``http``" and Replicator takes ``None`` and ``"http"`` down one path,
byte for byte, so announcing ``null`` costs nothing. It keeps every ``http``
source's frame exactly what it was before the column existed, so no hourly full
set moves Watcher's stored mode. Only ``browser`` puts a value on the wire
(``registry_announcement.wire_render``, beside the builder both emit paths use).

**A change is a fingerprint discontinuity.** Rendered bytes differ from HTTP
bytes for the same URL, so the first revision after a flip reads as a content
change. ``set_render`` refuses a change without an explicit acknowledgement,
the #376 D3 rule for a user-agent change. With one, it stores the mode,
re-announces every item the source actively backs (each generation bumped),
records the change durably with its actor (``fetch_discontinuities``,
archiver#567, shared with #376's user-agent change), and logs a structured
WARNING naming the source, its items and the record.

**Only HTML renders.** Under ``browser``, Replicator closes a download or a
non-HTML document ``not_fetchable``. The latest revision's media type is
reported on the change, as a warning inside the acknowledgement rather than a
refusal: it is a past observation, and a refusal would leave no override.

**Previews fetch over HTTP only.** ``preview-extraction`` and
``fetch-and-render`` take a URL, not a source, and Archiver has no browser, so
on a ``browser`` source they can show the empty shell the mode exists to avoid.

**#376 D5 lands here.** Once a source can carry fetch headers, a change to
``browser`` while it carries any entry but ``user-agent``, or any credential,
is refused in ``set_render`` and the refusal names the other field. Nothing
stores headers yet, so the only Emit rule ``render`` meets alone is the
vocabulary, which the request schema and the column's CHECK hold: no
announcement built from a stored mode can raise.
"""

from dataclasses import dataclass
from typing import get_args

from co_core.pure.models.changes import RenderMode
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.logging import get_logger
from src.core.models import FetchDiscontinuityRow, InfoItemSource, InfoSource, SourceRevision
from src.core.services.fetch_discontinuity import (
    Actor,
    FetchDiscontinuity,
    record_fetch_discontinuities,
)
from src.core.services.registry_announcement import announce_for_info_source

logger = get_logger(__name__)

#: co-core's vocabulary, never a fork of it; the column's CHECK names the same two.
RENDER_MODES: tuple[str, ...] = get_args(RenderMode)
DEFAULT_RENDER = "http"
BROWSER = "browser"

#: The 409's field-error code, on the API and in the SDK's ``Conflict``.
CODE_RENDER_DISCONTINUITY = "render_discontinuity"

#: What Replicator stores under ``browser`` (its issuer reference, "What the
#: success fact says"); anything else closes ``not_fetchable``.
HTML_MEDIA_TYPES = frozenset({"text/html", "application/xhtml+xml"})


def non_html_media_type(media_type: str | None) -> str | None:
    """``media_type``'s bare type when it is not HTML, else ``None``.

    Parameters and case are dropped. ``None`` in, ``None`` out: a source with no
    observed type makes no claim either way.
    """
    if media_type is None:
        return None
    bare = media_type.split(";", 1)[0].strip().lower()
    return None if bare in HTML_MEDIA_TYPES else bare


@dataclass(frozen=True)
class RenderChange:
    """One source's mode moving from ``before`` to ``after``, and what it touches."""

    info_source_id: ULID
    before: str
    after: str
    info_item_ids: tuple[ULID, ...]
    latest_source_media_type: str | None

    @property
    def not_fetchable_media_type(self) -> str | None:
        """The latest revision's non-HTML type when the change is to ``browser``."""
        if self.after != BROWSER:
            return None
        return non_html_media_type(self.latest_source_media_type)

    def as_data(self) -> dict:
        """The change as the API's 409 ``data`` carries it: ids as strings."""
        return {
            "info_source_id": str(self.info_source_id),
            "render_before": self.before,
            "render_after": self.after,
            "info_item_ids": [str(i) for i in self.info_item_ids],
            "latest_source_media_type": self.latest_source_media_type,
            "not_fetchable_media_type": self.not_fetchable_media_type,
        }


class RenderDiscontinuity(Exception):
    """A change of mode, refused because it wasn't acknowledged. Nothing was stored."""

    def __init__(self, change: RenderChange) -> None:
        super().__init__(f"render {change.before} -> {change.after} is a fingerprint discontinuity")
        self.change = change


@dataclass(frozen=True)
class RenderResult:
    """What ``set_render`` did: ``change`` and ``discontinuity`` are ``None`` on a no-op."""

    source: InfoSource
    change: RenderChange | None
    announced: int
    discontinuity: FetchDiscontinuityRow | None = None


async def _active_item_ids(session: AsyncSession, info_source_id: ULID) -> tuple[ULID, ...]:
    """The items ``announce_for_info_source`` would re-announce, in id order."""
    rows = await session.execute(
        select(InfoItemSource.info_item_id)
        .where(
            InfoItemSource.info_source_id == info_source_id,
            InfoItemSource.deactivated_at.is_(None),
        )
        .order_by(InfoItemSource.info_item_id, InfoItemSource.id)
    )
    return tuple(rows.scalars())


async def _latest_media_type(session: AsyncSession, info_source_id: ULID) -> str | None:
    """The newest revision's ``source_media_type``, the order the source page lists."""
    return (
        await session.execute(
            select(SourceRevision.source_media_type)
            .where(SourceRevision.info_source_id == info_source_id)
            .order_by(SourceRevision.captured_at.desc(), SourceRevision.source_revision_id.desc())
            .limit(1)
        )
    ).scalar_one_or_none()


async def set_render(
    session: AsyncSession,
    info_source_id: ULID,
    render: str,
    *,
    acknowledge_discontinuity: bool,
    actor: Actor,
) -> RenderResult:
    """Set the source's render mode; the caller commits.

    The source row is locked first, so two saves serialize and neither judges
    "no change" from a mode the other is replacing. That is the spec save's
    order too: the source row, then (through the announcement) its items.
    ``FOR NO KEY UPDATE``, the lock the spec save's ``UPDATE`` takes: it
    conflicts with itself, but not with the ``FOR KEY SHARE`` a revision insert
    takes through its foreign key, nor with ``bind_info_source``'s, which comes
    after the bind's item lock. ``FOR UPDATE`` would stall ingest for the source
    and invert that order (CR 1, ``test_render_mode_locking.py``).

    An acknowledged change is recorded for ``actor`` (archiver#567) after the
    announcement, in this transaction: the insert's foreign keys take only
    ``FOR KEY SHARE``, on the source row this transaction already holds and on
    the actor's ``app_users`` / ``api_keys`` rows, so the lock order is unchanged.

    Raises ``LookupError`` for a missing source and ``RenderDiscontinuity`` for
    an unacknowledged change. ``render`` is a ``RenderMode``; callers validate it.
    """
    source = await session.get(
        InfoSource, info_source_id, with_for_update={"key_share": True}, populate_existing=True
    )
    if source is None:
        raise LookupError(str(info_source_id))
    if source.render == render:
        return RenderResult(source=source, change=None, announced=0)

    change = RenderChange(
        info_source_id=source.info_source_id,
        before=source.render,
        after=render,
        info_item_ids=await _active_item_ids(session, source.info_source_id),
        latest_source_media_type=await _latest_media_type(session, source.info_source_id),
    )
    if not acknowledge_discontinuity:
        raise RenderDiscontinuity(change)

    source.render = render
    await session.flush()
    announced = await announce_for_info_source(session, source.info_source_id)
    (discontinuity,) = await record_fetch_discontinuities(
        session,
        [FetchDiscontinuity(source.info_source_id, "render", change.before, change.after)],
        actor,
    )
    logger.warning(
        "fetch render mode changed",
        extra={
            **change.as_data(),
            "announced": announced,
            "fetch_discontinuity_id": str(discontinuity.fetch_discontinuity_id),
            "surface": actor.surface,
            "changed_by": None if actor.user_id is None else str(actor.user_id),
        },
    )
    return RenderResult(
        source=source, change=change, announced=announced, discontinuity=discontinuity
    )
