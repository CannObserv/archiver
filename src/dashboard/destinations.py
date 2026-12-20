"""The Replication section's Destinations table: one row per active assignment (archiver#654).

A RepSpec is a *destination*. A row says where it writes: the provider, the
credentials alias, and the path rendered for the latest revision. It also says
what last happened there and what happened before. The path goes through the
picker's own judgement (``build_picker``: the gate, then ``render_destination``
against ``preview_occasion``), so the table and the Add flow show one path for
one bag and spec.

``output`` names what the row copies: the revision's raw bytes, or, for a media
assignment (``document_purpose`` is ``media``, archiver#662), preserved media.
A media row is never a replication target, so it carries no path: its template
fills ``media.*`` per output, and the picker's render would fill it with the
example video and pass one output's stem off as the revision's (archiver#687).

Pure: the route loads the rows, the specs, the occasions, the bag and the org.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from ulid import ULID

from src.core.models import InfoItemRepSpec, ReplicationCommand, RepSpec
from src.core.rep_fields import OrgValues
from src.core.replication.destination import RenderOccasion
from src.core.replication.template import PURPOSE_MEDIA, document_purpose
from src.dashboard.rep_fields_block import FieldRow, build_fields
from src.dashboard.rep_spec_picker import build_picker

OUTPUT_RAW = "raw"
OUTPUT_MEDIA = "media"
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
    output = OUTPUT_RAW
    if spec is not None:
        document = spec.document or {}
        alias = document.get("credentials_alias") if isinstance(document, dict) else None
        if is_media(spec):
            # The row shows the template, never a path: rendering one would fill
            # media.* with the example video and pass its stem off as this one's.
            raw = document.get("path_template") if isinstance(document, dict) else None
            template = raw if isinstance(raw, str) else None
            output = OUTPUT_MEDIA
        else:
            template, path, problem = judge_path(bag, spec, occasion=occasion, org=org)
            if occasion.is_example:
                path, problem = None, NO_REVISION
    return Destination(
        assignment=assignment,
        spec=spec,
        alias=alias if isinstance(alias, str) else None,
        output=output,
        path=path,
        template=template,
        problem=problem,
        last_run=commands[0] if commands else None,
        history=earlier[:cap],
        more=len(earlier) > cap,
    )


def is_media(spec: RepSpec) -> bool:
    """Whether ``spec`` files preserved media: ``document_purpose``, the one predicate."""
    return document_purpose(spec.document) == PURPOSE_MEDIA


def judge_path(
    bag: dict, spec: RepSpec, *, occasion: RenderOccasion, org: OrgValues | None
) -> tuple[str | None, str | None, str | None]:
    """``(template, path, problem)`` for ``spec`` on ``bag``: the picker's own judgement.

    ``path`` is the rendered destination when the gate passes and the render
    succeeds. Otherwise ``problem`` says why, in the gate's words: *Needs …*
    with the raw keys to enter, or its reason.
    """
    (entry,) = build_picker(bag, [spec], occasion=occasion, org=org)
    if entry.path is not None:
        return entry.template, entry.path, None
    if entry.readiness == "needs":
        return entry.template, None, "Needs " + ", ".join(entry.needs)
    return entry.template, None, entry.reason


@dataclass(frozen=True, slots=True)
class FieldGroup:
    """The Path fields one destination needs, under its name (archiver#654).

    ``rows`` are the Path fields block's rows for this spec alone. ``scope`` is the
    keys its form owns: the rows and the stored overrides beneath them, which
    is what ``merge_scoped`` replaces on save. ``path``/``problem`` say where
    the stored bag sends it, as ``judge_path`` reads it. ``example`` is true when
    that path renders against the stand-in occasion (no revision yet), so the
    block can say so rather than pass the zeros off as the real path. ``media``
    is true for a media spec (archiver#687): its path is one output's stem,
    rendered for a video's ``full``, and the block says so.
    """

    assignment_id: ULID
    spec: RepSpec
    rows: tuple[FieldRow, ...]
    scope: tuple[str, ...]
    path: str | None
    problem: str | None
    example: bool = False
    media: bool = False


def build_field_groups(
    bag: dict,
    assigned: Sequence[tuple[InfoItemRepSpec, RepSpec]],
    *,
    occasion: RenderOccasion,
    org: OrgValues | None,
    item_name: str,
) -> tuple[FieldGroup, ...]:
    """A group per destination whose spec requires a field, in the order given.

    A key two destinations need appears in both groups, since both depend on
    it. A spec requiring nothing has no group.
    """
    groups = []
    for assignment, spec in assigned:
        rows = build_fields(
            bag, [(spec.name, spec.document or {})], org=org, item_name=item_name
        ).rows
        if not rows:
            continue
        scope = tuple(
            dict.fromkeys([k for r in rows for k in (r.key, *(o.key for o in r.overrides))])
        )
        _template, path, problem = judge_path(bag, spec, occasion=occasion, org=org)
        groups.append(
            FieldGroup(
                assignment_id=assignment.id,
                spec=spec,
                rows=rows,
                scope=scope,
                path=path,
                problem=problem,
                example=occasion.is_example,
                media=is_media(spec),
            )
        )
    return tuple(groups)
