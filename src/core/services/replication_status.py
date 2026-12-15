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

Read-only and commit-free: this is a projection for a template, not a writer.
"""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import ReplicationCommand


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
