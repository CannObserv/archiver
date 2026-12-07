"""A source's capture policy: what a ``content.capture`` for it sends, and when (archiver#380 C).

Operator decision D2: the policy lives on the InfoSource (``info_sources.capture_policy``),
because a capture renders a URL and its settings are page-specific. D3: captures
on each new revision are **opt-in per source** (``on_revision``), on top of the
on-demand button; there is no schedule, because Watcher's cadence already drives
revisions.

A stored ``NULL`` means "no policy": on-demand captures use ``DEFAULT_POLICY``,
slice A's fixed profile, and no revision triggers one.

**Validated at write time against Replicator's limits**, so what we store is what
it will accept (``content-capture-issuer-contract.md``):

- each viewport side ``1..4096`` CSS pixels;
- ``wait`` is ``src.core.browser_wait.BrowserWait``, co-core's grammar, shared
  with the browser fetch's per-source wait (archiver#615): ``networkidle``,
  ``selector`` or ``delay`` up to ``MAX_DELAY_SECONDS``, Replicator's default
  ``REPLICATOR_CAPTURE_MAX_WAIT_SECONDS``.

An unknown key is refused at every level, and the types are strict, so a stored
document round-trips through ``model_dump(mode="json")`` unchanged.
"""

from __future__ import annotations

from typing import Any

from co_core.pure.models.changes import CaptureViewportEmit
from pydantic import BaseModel, Field, StrictBool, StrictInt, ValidationError

from src.core.browser_wait import MAX_DELAY_SECONDS, BrowserWait, wait_emit

__all__ = [
    "DEFAULT_POLICY",
    "MAX_DELAY_SECONDS",
    "MAX_VIEWPORT_SIDE",
    "CapturePolicy",
    "CaptureViewportPolicy",
    "effective_policy",
    "validate_capture_policy",
]

MAX_VIEWPORT_SIDE = 4096
"""Replicator refuses a side outside ``1..4096`` with ``invalid_request_options``."""


class CaptureViewportPolicy(BaseModel):
    """The browser viewport, in CSS pixels."""

    model_config = {"extra": "forbid"}

    width: StrictInt = Field(default=1280, ge=1, le=MAX_VIEWPORT_SIDE)
    height: StrictInt = Field(default=800, ge=1, le=MAX_VIEWPORT_SIDE)


class CapturePolicy(BaseModel):
    """A source's capture settings, and whether each new revision triggers one."""

    model_config = {"extra": "forbid"}

    viewport: CaptureViewportPolicy = Field(default_factory=CaptureViewportPolicy)
    full_page: StrictBool = True
    """The whole document (up to 4096 x 32768 px), or only the viewport."""
    wait: BrowserWait | None = None
    """``None``: capture once ``load`` fires."""
    on_revision: StrictBool = False
    """Capture each new revision of this source (D3's opt-in)."""

    def viewport_emit(self) -> CaptureViewportEmit:
        """The command's viewport, co-core's producer shape."""
        return CaptureViewportEmit(width=self.viewport.width, height=self.viewport.height)

    def wait_emit(self) -> Any:
        """The command's ``wait``, one of co-core's three variants, or ``None``."""
        return wait_emit(self.wait)


DEFAULT_POLICY = CapturePolicy()
"""Slice A's profile: 1280 x 800, full page, no wait; never on a revision."""


def effective_policy(stored: dict[str, Any] | None) -> CapturePolicy:
    """The stored policy, or ``DEFAULT_POLICY`` where the source has none."""
    return DEFAULT_POLICY if stored is None else CapturePolicy.model_validate(stored)


def validate_capture_policy(document: Any) -> tuple[bool, list[dict[str, str]]]:
    """``(ok, errors)`` in the stored-document sweep's shape (``audit_stored_documents``)."""
    try:
        CapturePolicy.model_validate(document)
    except ValidationError as e:
        return False, [
            {"path": "/" + "/".join(str(part) for part in err["loc"]), "message": err["msg"]}
            for err in e.errors()
        ]
    return True, []
