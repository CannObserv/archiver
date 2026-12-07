"""The browser wait condition: what a page must reach after ``load`` before it is kept.

One grammar, co-core's ``CaptureWait``, for both commands that drive Replicator's
browser:

- **viewport capture** (archiver#380 C): ``CapturePolicy.wait``, sent on
  ``content.capture``;
- **browser fetch** (archiver#615, cannobserv#820): ``InfoSource.wait``,
  announced on ``info.registry`` beside ``render="browser"``. Watcher carries it
  onto ``content.fetch`` (watcher#486), and Replicator waits for it before it
  stores the DOM (replicator#285).

The kinds are ``networkidle``, ``selector`` (a non-blank CSS selector) and
``delay`` (``seconds``: finite, over zero, at most ``MAX_DELAY_SECONDS``).

**Archiver enforces the delay bound itself.** ``RegistryAnnouncementEmit``
accepts a ``delay`` of any positive length, but Replicator refuses one over its
bound as ``invalid_request_options``. On the fetch path that is a failed check
every cycle, so the bound is checked here, at write time. Archiver does not
parse CSS: a selector the browser can't parse still comes back
``invalid_request_options``.

**The stored shape is canonical.** An unknown key is refused, the types are
strict, and ``canonical_wait`` drops the fields a kind doesn't use. The Emit's
dump carries explicit nulls (``{"kind": "networkidle", "selector": null,
"seconds": null}``), so a stored map is never compared with an Emit dump.
``wait_text`` spells a map as compact JSON with sorted keys, which is the
``fetch_discontinuities`` before and after text; it does not validate, so an
invalid stored map can still be replaced.
"""

from __future__ import annotations

import json
import math
from typing import Any, Literal

from co_core.pure.models.changes import CaptureWaitEmit
from pydantic import (
    BaseModel,
    Field,
    StrictFloat,
    StrictInt,
    TypeAdapter,
    ValidationError,
    model_validator,
)

MAX_DELAY_SECONDS = 30.0
"""Replicator's default wait bound; a longer ``delay`` is refused up front."""

MAX_SELECTOR_LENGTH = 1024

WaitKind = Literal["networkidle", "selector", "delay"]

_WAIT_EMIT = TypeAdapter(CaptureWaitEmit)


# Named for capture, where it began (archiver#380 C), as co-core's own
# ``CaptureWait`` is. The class name is the OpenAPI component and the SDK model
# (``archiver_client``'s ``CaptureWaitPolicy``), so it stays; code says ``BrowserWait``.
class CaptureWaitPolicy(BaseModel):
    """What a page must reach after ``load`` before it is captured or its DOM stored."""

    model_config = {"extra": "forbid"}

    kind: WaitKind
    selector: str | None = Field(default=None, max_length=MAX_SELECTOR_LENGTH)
    """``selector`` only: the CSS selector that must be visible."""
    seconds: StrictFloat | StrictInt | None = None
    """``delay`` only: how long to wait after ``load``."""

    @model_validator(mode="after")
    def _fields_match_kind(self) -> CaptureWaitPolicy:
        if self.kind == "selector":
            if self.selector is None or not self.selector.strip():
                raise ValueError("a selector wait needs a non-blank selector")
        elif self.selector is not None:
            raise ValueError(f"a {self.kind} wait takes no selector")
        if self.kind == "delay":
            if self.seconds is None:
                raise ValueError("a delay wait needs seconds")
            if not math.isfinite(self.seconds) or not 0 < self.seconds <= MAX_DELAY_SECONDS:
                raise ValueError(f"delay seconds must be over 0 and at most {MAX_DELAY_SECONDS:g}")
        elif self.seconds is not None:
            raise ValueError(f"a {self.kind} wait takes no seconds")
        return self

    def canonical(self) -> dict[str, Any]:
        """The stored map: the kind and only the fields it uses."""
        return self.model_dump(exclude_none=True)


BrowserWait = CaptureWaitPolicy
"""The one wait grammar, by its role; ``CaptureWaitPolicy`` is its wire name."""


def canonical_wait(document: Any) -> dict[str, Any] | None:
    """``document`` validated and reduced to its stored map; ``None`` stays ``None``.

    Explicit nulls for unused fields are accepted and dropped, so an Emit's
    dump canonicalizes to the map that produced it. Raises ``ValidationError``
    on anything else the grammar refuses.
    """
    if document is None:
        return None
    if isinstance(document, dict):
        document = {k: v for k, v in document.items() if v is not None}
    return BrowserWait.model_validate(document).canonical()


def wait_text(document: Any) -> str | None:
    """The map as compact, key-sorted JSON, null fields dropped; ``None`` for no condition.

    Not validated: it spells history, and a stored map the grammar now refuses
    (written by hand, or under an older bound) is recorded as it was stored, so
    replacing it is never blocked by it (CR 1). A map that passes the grammar
    spells the same as its canonical form.
    """
    if document is None:
        return None
    if isinstance(document, dict):
        document = {k: v for k, v in document.items() if v is not None}
    return json.dumps(document, sort_keys=True, separators=(",", ":"))


def seconds_text(seconds: Any) -> str:
    """A ``delay``'s seconds for display: ``2.5``, ``2``; anything but a number as
    JSON (``null``, ``"5"``), so a stored map the grammar refuses still reads (CR 2)."""
    if isinstance(seconds, int | float) and not isinstance(seconds, bool):
        return f"{seconds:g}"
    return json.dumps(seconds)


def wait_summary(text: str | None) -> str:
    """A ``wait_text`` value in a phrase: ``none``, ``networkidle``,
    ``selector <css>`` or ``delay <n> s``. A text that no longer parses is shown
    as stored rather than raising: the row is history."""
    if text is None:
        return "none"
    try:
        wait = json.loads(text)
        kind = wait["kind"]
    except (ValueError, TypeError, KeyError):
        return text
    if kind == "selector":
        return f"selector {wait.get('selector')}"
    if kind == "delay":
        return f"delay {seconds_text(wait.get('seconds'))} s"
    return str(kind)


def wait_emit(wait: BrowserWait | None) -> Any:
    """co-core's producer variant for ``wait``, or ``None``."""
    if wait is None:
        return None
    return _WAIT_EMIT.validate_python(wait.canonical())


def validate_wait(document: Any) -> tuple[bool, list[dict[str, str]]]:
    """``(ok, errors)`` in the stored-document sweep's shape (``audit_stored_documents``)."""
    try:
        BrowserWait.model_validate(document)
    except ValidationError as e:
        return False, [
            {"path": "/" + "/".join(str(part) for part in err["loc"]), "message": err["msg"]}
            for err in e.errors()
        ]
    return True, []
