"""Add a destination (archiver#654; picker #308): what each unassigned spec needs and renders.

One entry per RepSpec not actively assigned to the item (archiver#308). Readiness
is the rep_fields gate's own answer (``check_bag_against_spec``, the check
``assign_rep_spec`` refuses on), so *Ready* here is the assign that succeeds and
*Can't render* carries the gate's words verbatim (archiver#312). The path is
rendered through ``render_destination`` against the occasion the route hands in:
``preview_occasion``'s, the item's latest revision or the example when it has
none - the occasion the move 409 renders too (archiver#333).
Before any of that, the document itself: one that fails ``validate_rep_spec`` is
*Invalid*, since ``assign_rep_spec`` refuses it whatever the bag (archiver#334).

Pure: the route loads the bag, the specs, the revision and the org. Kept out of
the route module the way ``rep_fields_block.py`` is, so readiness has unit tests
that need no database.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from src.core.models import RepSpec
from src.core.rep_fields import OrgValues
from src.core.rep_fields_schema.validator import validate_rep_fields
from src.core.rep_spec_schema.validator import ValidationError, validate_rep_spec
from src.core.replication.destination import RenderOccasion, render_destination
from src.core.replication.errors import ReplicationRenderError
from src.core.replication.providers import UNWRITABLE_PROVIDERS
from src.core.replication.template import PURPOSE_MEDIA, document_purpose
from src.core.tools.rep_fields_gate import check_bag_against_spec
from src.dashboard.rep_fields_block import raw_keys


@dataclass(frozen=True, slots=True)
class PickerEntry:
    """One unassigned spec, as the picker lists it.

    ``readiness`` is ``ready``, ``needs`` (``needs`` lists the raw keys to
    enter), ``unrenderable`` (``reason`` is the gate's), ``invalid`` (``reason``
    is the document's first validation error, archiver#334) or ``unwritable``
    (``reason`` says which writer Replicator lacks, archiver#202). ``path`` is
    the rendered destination when ready; ``template`` is shown when it is not.
    ``media`` marks a media spec (archiver#687): it files preserved media and is
    never replicated, so the flow offers no *Replicate now*, and its path is one
    output's stem, rendered for a video's ``full``.
    """

    rep_spec_id: str
    name: str
    provider: str
    readiness: str
    needs: tuple[str, ...]
    reason: str | None
    path: str | None
    template: str | None
    media: bool = False

    @property
    def ready(self) -> bool:
        """Whether Assign is offered: the server re-checks either way."""
        return self.readiness == "ready"


def build_picker(
    bag: dict,
    specs: Sequence[RepSpec],
    *,
    occasion: RenderOccasion,
    org: OrgValues | None,
) -> tuple[PickerEntry, ...]:
    """An entry per spec in ``specs``, in the order given."""
    return tuple(_entry(bag, spec, occasion, org) for spec in specs)


def _entry(
    bag: dict, spec: RepSpec, occasion: RenderOccasion, org: OrgValues | None
) -> PickerEntry:
    document = spec.document or {}
    template = document.get("path_template")
    template = template if isinstance(template, str) else None

    def entry(readiness: str, **kw) -> PickerEntry:
        return PickerEntry(
            rep_spec_id=str(spec.rep_spec_id),
            name=spec.name,
            provider=spec.provider,
            readiness=readiness,
            template=template,
            media=document_purpose(document) == PURPOSE_MEDIA,
            **{"needs": (), "reason": None, "path": None, **kw},
        )

    if spec.provider in UNWRITABLE_PROVIDERS:
        return entry("unwritable", reason=UNWRITABLE_PROVIDERS[spec.provider])
    # The spec's fault, so ahead of the bag's: no Fields edit fixes it.
    ok, document_errors = validate_rep_spec(document)
    if not ok:
        return entry("invalid", reason=first_document_error(document_errors))
    # The gate files shape errors under ``missing``; as *Needs* a pre-#302
    # flat key would read as a key to add, when it is one to fix (CR 3).
    _, shape_errors = validate_rep_fields(bag)
    if shape_errors:
        problems = "; ".join(f"{e['path'].strip('/') or '/'}: {e['message']}" for e in shape_errors)
        return entry("unrenderable", reason=f"Rep Fields are off the v1 shape: {problems}")
    check = check_bag_against_spec(bag, document, org=org)
    if check.missing:
        needs = dict.fromkeys(_needs_label(m["path"]) for m in check.missing)
        return entry("needs", needs=tuple(needs))
    if check.unrenderable is not None:
        return entry("unrenderable", reason=check.unrenderable)
    if template is None:
        return entry("ready")
    try:
        path = render_destination(template, rep_fields=bag, occasion=occasion, org=org)
    except ReplicationRenderError as e:
        # The gate probes a placeholder occasion; the real one can still fail.
        return entry("unrenderable", reason=str(e))
    return entry("ready", path=path)


def first_document_error(errors: Sequence[ValidationError]) -> str:
    """The first validator error verbatim, prefixed by its field, counting the rest."""
    first, rest = errors[0], len(errors) - 1
    field = first["path"].strip("/")
    reason = f"{field}: {first['message']}" if field else first["message"]
    return f"{reason} (and {rest} more)" if rest else reason


def _needs_label(path: str) -> str:
    """The key(s) the operator types for a missing required key: ``org.title`` for its slug."""
    ns, _, key = path.strip("/").replace("/", ".").partition(".")
    if not key:
        return ns
    return " or ".join(f"{ns}.{raw}" for raw in raw_keys(key))
