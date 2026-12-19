"""Render a ``content.replicate`` destination, or refuse to (archiver#168).

The issuer renders and the consumer receives strings (the ``content.replicate``
issuer contract's T3/R1). That places two obligations here that a downstream
service could not discharge:

**Refuse locally what the consumer would refuse remotely.** Replicator answers a
traversal segment, an absolute path or a container escape with a terminal
``invalid_destination`` fact — arriving asynchronously, on a service that cannot
fix the RepSpec. The same conditions are visible before the XADD, so they are
checked here and the command is never published.

**Refuse rather than rewrite.** A value carrying ``/`` or a space could be
slugified into something path-shaped, and the temptation is real because the bag
is author-entered free text. Two objections: the rendered path becomes a
*citable public URL*, so quietly altering it changes what the registry
publishes; and two distinct values that sanitize to one path render one
destination — which comes back as ``destination_conflict``, a token that reports
a conflict rather than the collapse that caused it. So the charset is narrow and
a value outside it is an error naming the field.

**A media document renders per output** (archiver#662, #410 §4): the
``media.*`` vocabulary (:class:`MediaVars`) fills its namespace as the occasion
fills ``source_revision.*``. A preview has no output, so it renders
:data:`EXAMPLE_MEDIA`, which is ``full`` of a video item.

**The occasion namespace wins over the bag.** ``source_revision.*`` is supplied
per replication and a same-named bag namespace cannot shadow it — the reservation
in ``template.validate_path_template`` keeps such a bag from being *declarable*,
and this keeps it from mattering if one exists anyway.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from urllib.parse import unquote

from co_core.pure.storage import SourceRevisionVars

from src.core.rep_fields import OrgValues, effective_rep_fields, empty_slug_reason
from src.core.replication.errors import ReplicationRenderError
from src.core.replication.template import (
    MEDIA_NAMESPACE,
    OCCASION_NAMESPACE,
    MalformedTemplateError,
    parse_placeholders,
)

# The stand-in revision for a preview with no revision behind it, and for the
# assignment-time pre-flight: all zeros, so a path reads as an example and never
# as a citable id, and segment-safe by construction, so anything it fails on is
# the bag's or the template's doing.
EXAMPLE_REVISION_ID = "0" * 26
_EXAMPLE_FINGERPRINT = "sha256:" + "0" * 64
_EXAMPLE_MEDIA_TYPE = "text/html"

# What a rendered value may contain. Deliberately narrower than "safe": these are
# the characters that survive a GCS object name, a Drive file name and an
# archive.org identifier without encoding, quoting, or a provider-specific rule.
_SEGMENT_SAFE = re.compile(r"\A[A-Za-z0-9._-]+\Z")

# Segments no path may contain — traversal, the current directory, and the empty
# segment a doubled or trailing separator produces.
_REFUSED_SEGMENTS = frozenset({"", ".", ".."})

_DRIVE_QUALIFIER = re.compile(r"\A[A-Za-z]:")


class DestinationRenderError(ReplicationRenderError):
    """Base for every reason a destination could not be produced.

    One base so the issuance path (archiver#169) can record "unrenderable" as a
    single skip reason while still logging which of the five it was. It sits
    under ``ReplicationRenderError`` alongside ``MalformedTemplateError``, so a
    caller catches one class rather than two hierarchies (CR #4).
    """


class MissingFieldError(DestinationRenderError):
    """A placeholder names a bag value the InfoItem does not hold.

    ``required_fields`` is checked when a RepSpec is *assigned*, but
    ``rep_fields`` stays editable afterwards — so a template that was renderable
    at assignment can stop being renderable without anything failing loudly.

    ``reason`` replaces the generic message when the key is a ``_slug`` its raw
    value slugged to nothing, so the text names the field the operator typed
    (archiver#312) — the same wording the rep_fields gate refuses with.
    """

    def __init__(self, namespace: str, key: str, reason: str | None = None) -> None:
        self.field = f"{namespace}.{key}"
        super().__init__(reason or f"rep_fields has no non-null value for {self.field}")


class InvalidFieldValueError(DestinationRenderError):
    """A bag value cannot be a path segment as written."""

    def __init__(self, namespace: str, key: str, value: object) -> None:
        self.field = f"{namespace}.{key}"
        self.value = value
        super().__init__(
            f"rep_fields value for {self.field} is not usable as a path segment: {value!r} "
            "(allowed: letters, digits, '.', '_', '-')"
        )


class InvalidOccasionError(DestinationRenderError):
    """An occasion value is not usable as a path segment.

    Separate from ``InvalidFieldValueError`` because the remedy differs: a bad
    bag value is an author's to fix, while a bad occasion value means the
    *caller* built ``RenderOccasion`` from something other than the revision row
    — a bug in the issuance path, not in the registry's content.
    """

    def __init__(self, key: str, value: object, reason: str) -> None:
        self.key = f"{OCCASION_NAMESPACE}.{key}"
        self.value = value
        super().__init__(f"occasion value {self.key} is unusable ({reason}): {value!r}")


class UnsafeDestinationError(DestinationRenderError):
    """The rendered path is one the consumer's guards would refuse."""

    def __init__(self, rendered: str, reason: str) -> None:
        self.rendered = rendered
        super().__init__(f"rendered destination refused ({reason}): {rendered!r}")


class DestinationCollisionError(DestinationRenderError):
    """Two assignments of one InfoItem rendered the same destination."""

    def __init__(self, destination: str, keys: list[str]) -> None:
        self.destination = destination
        self.keys = keys
        super().__init__(
            f"assignments {', '.join(keys)} render the same destination {destination!r}; "
            "one would land as destination_conflict rather than as the path-design error it is"
        )


@dataclass(frozen=True, slots=True)
class RenderOccasion:
    """The per-replication half of the template vocabulary.

    Named for the *occasion* rather than for the revision: a fresh ``command_id``
    and a fresh destination belong to one issuance, and a second replication of
    the same revision under the same assignment is a second occasion with the
    same values — which is exactly what makes a redelivery target the same key
    (T4's no-op row) while a genuinely new occasion does not.
    """

    source_revision_id: str
    content_fingerprint: str
    captured_at: datetime
    # What the origin served (``source_revisions.source_media_type``); ``None``
    # when unknown, which renders ``ext`` as ``bin``. Optional so the
    # assignment-time probe, which has no revision yet, can render.
    source_media_type: str | None = None

    @property
    def is_example(self) -> bool:
        """Whether this is :func:`example_occasion`'s stand-in rather than a revision's."""
        return self.source_revision_id == EXAMPLE_REVISION_ID

    def values(self) -> dict[str, str]:
        """The ``source_revision.*`` vocabulary, rendered path-safe.

        The values are co-core's ``SourceRevisionVars.rendered()`` (archiver#529,
        cannobserv#703), the one home of this vocabulary, so a template
        renders here the key co-core's ``StorageProvider`` renders for the same
        revision. In brief: ``fingerprint`` drops the ``sha256:`` prefix;
        ``captured_at`` is the basic ISO form (``%Y%m%dT%H%M%SZ``), with no
        colons; ``year``, ``month``, ``day``, ``day_unpadded``,
        ``date_segment``, ``date_label`` and ``datetime_time_segment`` are the
        ``_DateProps`` spellings, all in UTC; ``ext`` is co-core's media-type
        table (archiver#210), ``bin`` when the type is unknown or absent.

        ``date_label`` below year 1000 is co-core's ``%Y-%m-%d``, which glibc
        leaves unpadded; the ``isoformat()`` this used to call padded it. One
        renderer is the point, and no capture carries such a year.

        Three refusals stay Archiver's, because the remedy is the caller's (see
        ``InvalidOccasionError``):

        - a naive ``captured_at``, checked before co-core sees it;
        - a key ``rendered()`` leaves out because its input was empty (an empty
          ULID, an empty digest). Looking it up later would report a missing
          *template* key for what is a bad occasion;
        - a value outside the segment charset (CR #2). ``id`` and
          ``fingerprint`` are the stored values verbatim, and a guard covering
          half the inputs is half a guard.

        Raises:
            InvalidOccasionError: ``captured_at`` is naive, a value is absent,
                or a value cannot be a path segment.
        """
        if self.captured_at.tzinfo is None:
            # astimezone() would read a naive value as VM-local and then stamp
            # 'Z' on the converted result — a wrong timestamp asserted as UTC,
            # inside a path that is permanent and citable (CR #3). The registry's
            # own column is timezone-aware, so this only ever fires on a caller
            # that built the occasion from something else.
            raise InvalidOccasionError("captured_at", self.captured_at, "naive datetime")

        values = SourceRevisionVars(
            revision_id=self.source_revision_id,
            content_fingerprint=self.content_fingerprint,
            media_type=self.source_media_type or "",
            dt=self.captured_at,
        ).rendered()
        absent = sorted(SourceRevisionVars.RENDER_KEYS - values.keys())
        if absent:
            raise InvalidOccasionError(absent[0], self._input_for(absent[0]), "absent")
        for key, value in values.items():
            if not _SEGMENT_SAFE.match(value) or value in _REFUSED_SEGMENTS:
                raise InvalidOccasionError(
                    key, value, "not usable as a path segment (allowed: A-Za-z0-9._-)"
                )
        return values

    def _input_for(self, key: str) -> object:
        """The field an absent rendered ``key`` came from, for the refusal's message."""
        if key == "id":
            return self.source_revision_id
        if key == "fingerprint":
            return self.content_fingerprint
        # Unreachable today: a naive captured_at is refused first and it is never
        # None, so co-core renders every date key. Kept as the fallback should
        # rendered() start leaving one out.
        return self.captured_at


MEDIA_KINDS = frozenset({"video", "audio"})


@dataclass(frozen=True, slots=True)
class MediaVars:
    """One preserved output's ``media.*`` values (#410 §4's table).

    ``kind`` is the folder (``video-tvw``) and ``label`` the file name's word
    (``…-audio-tvw``). Both are ``video`` or ``audio``: they are fixed by the
    output and the item's kind, so a value off that pair is a caller's bug.
    """

    kind: str
    label: str

    def __post_init__(self) -> None:
        for name in ("kind", "label"):
            value = getattr(self, name)
            if value not in MEDIA_KINDS:
                raise ValueError(f"media.{name} must be one of {sorted(MEDIA_KINDS)}: {value!r}")

    def values(self) -> dict[str, str]:
        """The ``media.*`` vocabulary, keyed as the template names it."""
        return {"kind": self.kind, "label": self.label}


EXAMPLE_MEDIA = MediaVars(kind="video", label="video")
"""What a preview renders a media template with: a video item's ``full``."""


def example_occasion() -> RenderOccasion:
    """A labelled stand-in occasion for an item with no revision: zeros, now, HTML.

    What every "where this will write" preview falls back to (archiver#308, #333)
    and what the assignment-time probe renders.
    """
    return RenderOccasion(
        source_revision_id=EXAMPLE_REVISION_ID,
        content_fingerprint=_EXAMPLE_FINGERPRINT,
        captured_at=datetime.now(UTC),
        source_media_type=_EXAMPLE_MEDIA_TYPE,
    )


def render_destination(
    template: str,
    *,
    rep_fields: Mapping[str, object],
    occasion: RenderOccasion,
    org: OrgValues | None,
    media: MediaVars = EXAMPLE_MEDIA,
) -> str:
    """Resolve ``template`` into the provider-relative path the command carries.

    ``media`` fills ``media.*``, which only a media document names (the gate
    keeps it out of a revision template); a media stem is rendered once per
    output with that output's values.

    The bag is read through ``effective_rep_fields`` first (archiver#206,
    #303), so ``org``'s name and acronym fill whatever the stored bag leaves
    unset. Every string field's ``<key>_slug`` companion derives with co-core's
    ``normalize_string`` — the one slugger the storage framework's ``*Vars`` use,
    so ``{org.title_slug}`` here is the directory the CLI writes beside — and a
    stored ``_slug`` key is left alone as an explicit override. Resolution never
    touches a raw placeholder: ``{org.title}`` still renders the value as
    entered and is refused, not rewritten, when it cannot be a segment.

    Raises:
        MalformedTemplateError: the template is not parseable. Unreachable for a
            document that passed ``validate_path_template``, which is why this
            is not folded into ``DestinationRenderError`` — it means the gate was
            bypassed, not that this replication cannot proceed.
        MissingFieldError: a bag value is absent or null.
        InvalidFieldValueError: a bag value is not usable as a path segment.
        UnsafeDestinationError: the rendered path would be refused downstream.
    """
    occasion_values = occasion.values()
    media_values = media.values()
    bag = effective_rep_fields(dict(rep_fields), org)
    rendered = template
    for namespace, key in parse_placeholders(template):
        if namespace == MEDIA_NAMESPACE:
            value = media_values.get(key)
            if value is None:
                raise MalformedTemplateError(
                    f"{MEDIA_NAMESPACE}.{key} is not a value the renderer supplies"
                )
        elif namespace == OCCASION_NAMESPACE:
            value = occasion_values.get(key)
            if value is None:
                raise MalformedTemplateError(
                    f"{OCCASION_NAMESPACE}.{key} is not a value the renderer supplies"
                )
        else:
            value = _bag_value(bag, namespace, key)
        rendered = rendered.replace(f"{{{namespace}.{key}}}", value)

    _assert_safe(rendered)
    return rendered


def probe_destination(
    document: Mapping[str, object],
    rep_fields: Mapping[str, object],
    *,
    org: OrgValues | None,
    occasion: RenderOccasion | None = None,
) -> str | None:
    """Check that this document + bag could render, before the assignment exists.

    ``assign_rep_spec`` validates that every ``required_fields`` entry is present
    and non-null, which is a weaker statement than "renders": a value of
    ``"WA LCB"`` satisfies presence and then fails every replication under that
    spec (CR #5). Assignment is the last *synchronous* moment where an author can
    fix it — afterwards ``document`` is frozen (#83) and the failure arrives as a
    bus fact on a service that cannot repair it, which is the outcome the whole
    issuer-renders decision exists to avoid.

    A document with no ``path_template`` is a no-op: document validity is the
    create/update gate's job, and reporting it here would blame the assignment
    for a document that was already incomplete.

    Returns the rendered path, or ``None`` when there is no template. Without an
    ``occasion`` the probe renders :func:`example_occasion`. Two probes given one
    occasion differ only where their bags do: ``set_rep_fields`` compares a
    bag's path before and after a save that way (archiver#302), against the
    item's latest revision when it has one (archiver#333).

    Raises:
        ReplicationRenderError: the pair cannot produce a destination.
    """
    template = document.get("path_template")
    if not isinstance(template, str):
        return None
    return render_destination(
        template,
        rep_fields=rep_fields,
        org=org,
        occasion=occasion or example_occasion(),
    )


def find_collisions(rendered: Mapping[str, str]) -> dict[str, list[str]]:
    """Group a fan-out set by destination, keeping only the shared ones.

    Keyed by whatever identifies the assignment to the caller (archiver#169
    passes ``info_item_rep_spec_id``). Returns ``{destination: [keys]}`` for
    every destination more than one key renders, empty when all are distinct.

    Non-raising because the issuance path decides *what to skip* from the
    answer: raising on the first group found would leave a second collision
    invisible, and skipping the whole set on account of one collision refuses
    assignments that are perfectly fine (CR #11/#12).
    """
    by_destination: dict[str, list[str]] = {}
    for key, destination in rendered.items():
        by_destination.setdefault(destination, []).append(key)
    return {
        destination: sorted(keys) for destination, keys in by_destination.items() if len(keys) > 1
    }


def assert_distinct_destinations(rendered: Mapping[str, str]) -> None:
    """Refuse a fan-out set in which two assignments target one path.

    The raising form, for callers that want a hard stop rather than a set to
    triage.

    Raises:
        DestinationCollisionError: two or more keys share a destination.
    """
    collisions = find_collisions(rendered)
    for destination, keys in collisions.items():
        raise DestinationCollisionError(destination, keys)


def _bag_value(bag: Mapping[str, object], namespace: str, key: str) -> str:
    """Resolve one bag entry into a path segment.

    ``bag`` is the **resolved** bag, not the InfoItem's stored one: the caller
    has already run ``effective_rep_fields`` over it, so a ``_slug`` key is
    present here whether it was stored or derived. Naming it ``rep_fields``
    erased that distinction one frame below the only place it is made.
    """
    namespace_bag = bag.get(namespace)
    if not isinstance(namespace_bag, Mapping):
        raise MissingFieldError(namespace, key)
    if key not in namespace_bag or namespace_bag[key] is None:
        raise MissingFieldError(namespace, key, empty_slug_reason(bag, namespace, key))

    raw = namespace_bag[key]
    # bool before int: it *is* an int in Python, and "True" is a Python spelling
    # rather than a path one.
    if isinstance(raw, bool):
        value = "true" if raw else "false"
    elif isinstance(raw, int | float):
        value = str(raw)
    elif isinstance(raw, str):
        value = raw
    else:
        raise InvalidFieldValueError(namespace, key, raw)

    if not _SEGMENT_SAFE.match(value):
        raise InvalidFieldValueError(namespace, key, raw)
    if value in _REFUSED_SEGMENTS:
        raise InvalidFieldValueError(namespace, key, raw)
    return value


def _assert_safe(rendered: str) -> None:
    """Apply the consumer's path guards to the rendered string.

    Checked on the rendered value and again on its percent-decoded form, per the
    issuer contract's T3: ``%2e%2e`` is a traversal a provider may normalize even
    though the literal string carries no ``..``.
    """
    for candidate in _decodings(rendered):
        _assert_safe_form(rendered, candidate)


def _decodings(rendered: str) -> list[str]:
    decoded = unquote(rendered)
    return [rendered] if decoded == rendered else [rendered, decoded]


def _assert_safe_form(rendered: str, candidate: str) -> None:
    if not candidate:
        raise UnsafeDestinationError(rendered, "empty")
    if candidate.startswith("/"):
        raise UnsafeDestinationError(rendered, "absolute path")
    if candidate.endswith("/"):
        raise UnsafeDestinationError(rendered, "trailing separator")
    if "\\" in candidate:
        raise UnsafeDestinationError(rendered, "backslash")
    if _DRIVE_QUALIFIER.match(candidate):
        raise UnsafeDestinationError(rendered, "drive qualifier")
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in candidate):
        raise UnsafeDestinationError(rendered, "control character")
    for segment in candidate.split("/"):
        if segment in _REFUSED_SEGMENTS:
            raise UnsafeDestinationError(rendered, f"segment {segment!r}")
        if segment != segment.strip():
            raise UnsafeDestinationError(rendered, "untrimmed segment")
