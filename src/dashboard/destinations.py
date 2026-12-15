"""The Replication section's Destinations table: one row per active assignment (archiver#654).

A RepSpec is a *destination*. A row says where it writes: the provider, the
credentials alias, and the path rendered for the latest revision. It also says
what last happened there and what happened before. The path goes through the
picker's own judgement (``build_picker``: the gate, then ``render_destination``
against ``preview_occasion``), so the table and the Add flow show one path for
one bag and spec.

``output`` names what the row copies. Every row copies the revision's raw bytes
today. The field exists so that a per-item output of another kind
(#408/#410/#411) can be a row of its own without another redesign.

Pure: the route loads the rows, the specs, the occasions, the bag and the org.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ulid import ULID

from src.core.models import InfoItemRepSpec, ReplicationCommand, RepSpec
from src.core.rep_fields import OrgValues
from src.core.replication.destination import RenderOccasion
from src.dashboard.rep_spec_picker import build_picker

OUTPUT_RAW = "raw"
NO_REVISION = "No revision yet: the path renders on the first."


@dataclass(frozen=True, slots=True)
class Destination:
    """One active assignment, as the Destinations table renders it.

    ``path`` is the destination rendered for the latest revision. When it can't
    be rendered, ``template`` and ``problem`` (why not) stand in for it.
    ``last_run`` is the newest occasion. ``history`` holds the ones before it,
    newest first, at most the cap. ``more`` says that older ones exist past the cap.
    """

    assignment: InfoItemRepSpec
    spec: RepSpec | None
    alias: str | None
    output: str
    path: str | None
    template: str | None
    problem: str | None
    last_run: ReplicationCommand | None
    history: tuple[ReplicationCommand, ...]
    more: bool


def build_destinations(
    assignments: Sequence[InfoItemRepSpec],
    specs_by_id: Mapping[ULID, RepSpec],
    recent: Mapping[ULID, Sequence[ReplicationCommand]],
    *,
    bag: dict,
    occasion: RenderOccasion,
    org: OrgValues | None,
    cap: int,
) -> tuple[Destination, ...]:
    """A row per assignment, in the order given.

    ``recent`` holds each assignment's newest occasions, newest first: up to
    ``cap + 2`` of them, which is the latest, then the cap, then one to show
    that more exist.
    """
    return tuple(
        _destination(
            a, specs_by_id.get(a.rep_spec_id), recent.get(a.id, ()), bag, occasion, org, cap
        )
        for a in assignments
    )


def _destination(
    assignment: InfoItemRepSpec,
    spec: RepSpec | None,
    commands: Sequence[ReplicationCommand],
    bag: dict,
    occasion: RenderOccasion,
    org: OrgValues | None,
    cap: int,
) -> Destination:
    earlier = tuple(commands[1:])
    path = template = problem = alias = None
    if spec is not None:
        document = spec.document or {}
        alias = document.get("credentials_alias") if isinstance(document, dict) else None
        (entry,) = build_picker(bag, [spec], occasion=occasion, org=org)
        template = entry.template
        if occasion.is_example:
            problem = NO_REVISION
        elif entry.path is not None:
            path = entry.path
        elif entry.readiness == "needs":
            problem = "Needs " + ", ".join(entry.needs)
        else:
            problem = entry.reason
    return Destination(
        assignment=assignment,
        spec=spec,
        alias=alias if isinstance(alias, str) else None,
        output=OUTPUT_RAW,
        path=path,
        template=template,
        problem=problem,
        last_run=commands[0] if commands else None,
        history=earlier[:cap],
        more=len(earlier) > cap,
    )
