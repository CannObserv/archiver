"""Read the current replication state of an assignment (archiver#171).

`#170` gave `info_item_rep_specs.public_url` an automated writer. This is the
other half of #143's requirement — *do not ship a column that silently
populates*: the assignment views render where the URL came from, or why there
is not one yet.

The answer is the **latest occasion**, and "occasion" deliberately includes the
refusals. #169 persists a `state="skipped"` row for every assignment it declined
to publish for, because a refusal that lives only in a log line renders in the
dashboard as "not replicated yet" — indistinguishable from a replication still
in flight, and permanent.

Read-only and commit-free: a projection for a template or an API body, not a writer.
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import ReplicationCommand, SourceRevision
from src.core.services.replication_issuance import STATE_COMPLETE


@dataclass(frozen=True, slots=True)
class CommandView:
    """A command, and when the version it copies was captured (archiver#748)."""

    command: ReplicationCommand
    captured_at: datetime


async def command_view(
    session: AsyncSession, assignment_id: ULID, *, command_id: str | None = None
) -> CommandView | None:
    """The assignment's latest command, or its ``command_id``; ``None`` when it has none.

    A command that is another assignment's is ``None`` too.
    """
    if command_id is None:
        command = (await latest_commands_by_assignment(session, [assignment_id])).get(assignment_id)
    else:
        command = await session.get(ReplicationCommand, command_id)
        if command is not None and command.info_item_rep_spec_id != assignment_id:
            command = None
    if command is None:
        return None
    captured_at = await session.scalar(
        select(SourceRevision.captured_at).where(
            SourceRevision.source_revision_id == command.source_revision_id
        )
    )
    return CommandView(command, captured_at)


async def latest_commands_by_assignment(
    session: AsyncSession, assignment_ids: Sequence[ULID]
) -> dict[ULID, ReplicationCommand]:
    """The newest occasion per assignment, keyed by ``info_item_rep_spec_id``.

    Assignments with no occasion at all are **absent** rather than mapped to
    ``None``: a template asking ``latest.get(id)`` gets one falsy answer either
    way, and the dict then carries no rows that mean nothing.

    Ordering matches ``_is_newest_occasion``'s — ``issued_at`` then
    ``command_id``, which is ULID-shaped and therefore monotonic within a
    millisecond, so two occasions minted in the same instant still resolve
    deterministically rather than by insertion order.
    """
    if not assignment_ids:
        return {}
    result = await session.execute(
        select(ReplicationCommand)
        .where(ReplicationCommand.info_item_rep_spec_id.in_(list(assignment_ids)))
        .distinct(ReplicationCommand.info_item_rep_spec_id)
        .order_by(
            ReplicationCommand.info_item_rep_spec_id,
            ReplicationCommand.issued_at.desc(),
            ReplicationCommand.command_id.desc(),
        )
    )
    return {command.info_item_rep_spec_id: command for command in result.scalars()}


async def recent_commands_by_assignment(
    session: AsyncSession, assignment_ids: Sequence[ULID], *, limit: int
) -> dict[ULID, list[ReplicationCommand]]:
    """Each assignment's newest ``limit`` occasions, newest first (archiver#654).

    The InfoItem page's Destinations table: the first is the row's *Last run*,
    the rest its history. One windowed read over ``ix_replication_commands_target``
    for every row, rather than one per row. Ordered as
    ``latest_commands_by_assignment`` is, so the two never disagree on which
    occasion is the latest; assignments with none are absent.
    """
    if not assignment_ids:
        return {}
    rank = (
        func.row_number()
        .over(
            partition_by=ReplicationCommand.info_item_rep_spec_id,
            order_by=(ReplicationCommand.issued_at.desc(), ReplicationCommand.command_id.desc()),
        )
        .label("rank")
    )
    ranked = (
        select(ReplicationCommand.command_id, rank)
        .where(ReplicationCommand.info_item_rep_spec_id.in_(list(assignment_ids)))
        .subquery()
    )
    result = await session.execute(
        select(ReplicationCommand)
        .join(ranked, ranked.c.command_id == ReplicationCommand.command_id)
        .where(ranked.c.rank <= limit)
        .order_by(
            ReplicationCommand.info_item_rep_spec_id,
            ReplicationCommand.issued_at.desc(),
            ReplicationCommand.command_id.desc(),
        )
    )
    recent: dict[ULID, list[ReplicationCommand]] = {}
    for command in result.scalars():
        recent.setdefault(command.info_item_rep_spec_id, []).append(command)
    return recent


async def commands_before(
    session: AsyncSession, assignment_id: ULID, *, before: str, limit: int
) -> list[ReplicationCommand]:
    """The ``limit`` occasions after ``before`` in newest-first order: history's *Show more*.

    Keyed on a command rather than an offset, so an occasion issued while the
    operator reads does not shift the page. A ``before`` that is not this
    assignment's command pages nothing.
    """
    anchor = (
        await session.execute(
            select(ReplicationCommand.issued_at, ReplicationCommand.command_id).where(
                ReplicationCommand.command_id == before,
                ReplicationCommand.info_item_rep_spec_id == assignment_id,
            )
        )
    ).one_or_none()
    if anchor is None:
        return []
    result = await session.execute(
        select(ReplicationCommand)
        .where(
            ReplicationCommand.info_item_rep_spec_id == assignment_id,
            tuple_(ReplicationCommand.issued_at, ReplicationCommand.command_id)
            < tuple_(anchor.issued_at, anchor.command_id),
        )
        .order_by(ReplicationCommand.issued_at.desc(), ReplicationCommand.command_id.desc())
        .limit(limit)
    )
    return list(result.scalars())


async def public_urls_by_revision(
    session: AsyncSession, revision_ids: Collection[ULID]
) -> dict[ULID, list[str]]:
    """Where each version's copies are, first copied first; one never copied is absent.

    From the ``complete`` commands, never ``info_item_rep_specs.public_url``: that column
    belongs to the assignment's newest command, which can be another version's. A
    deactivated assignment's copy is still public, so it counts. A repeat to the same
    address is one copy.
    """
    if not revision_ids:
        return {}
    rows = await session.execute(
        select(ReplicationCommand.source_revision_id, ReplicationCommand.public_url)
        .where(
            ReplicationCommand.source_revision_id.in_(revision_ids),
            ReplicationCommand.state == STATE_COMPLETE,
            ReplicationCommand.public_url.is_not(None),
        )
        .order_by(ReplicationCommand.issued_at, ReplicationCommand.command_id)
    )
    urls: dict[ULID, list[str]] = {}
    for revision_id, url in rows:
        found = urls.setdefault(revision_id, [])
        if url not in found:
            found.append(url)
    return urls
