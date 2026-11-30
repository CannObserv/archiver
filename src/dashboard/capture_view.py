"""The Viewport Capture and Capture Policy cards' context (archiver#380).

Pure: the route reads the source's latest ``capture_commands`` row and its
``capture_policy``, and this turns them into what ``info_sources/_capture_card.html``
and ``info_sources/_capture_policy_card.html`` show (and InfoItem detail's
read-only ``info_items/_capture_summary.html``, archiver#502), and the policy
form back into a ``CapturePolicy``. Metadata only: this module reads no bytes; the
browser fetches the image from the image route.

**One toast per request, from the poll that sees it close (archiver#491).** The
poll's URL carries the command and state the card last rendered; ``poll_flash``
toasts only when that request now stands closed. The request is the re-issue
chain, one hop: the reaper re-issues a silent command under a new id, so the
command polled may not be the one that answers. A render without those params
(the detail page, a reload, a policy save) shows the outcome and never toasts.
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, TypedDict

from pydantic import ValidationError

from src.core.capture_policy import CapturePolicy, effective_policy
from src.core.capture_reader import image_uri
from src.core.models import CaptureCommand
from src.core.replication.permanent_store import in_captures_store, kept_capture_uri
from src.core.services.capture import (
    MAX_CAPTURE_REISSUES,
    STATE_ABANDONED,
    STATE_FAILED,
    STATE_REQUESTED,
    STATE_STORED,
)
from src.dashboard.watch_panel import format_age

#: How often the card re-reads itself while its command is open.
POLL_SECONDS = 5

#: Where a dead-lettered command lands - Replicator's, probed by broker.
DLQ = "content.capture.dlq"

#: The click's toast: transient, because a request is not an outcome.
REQUESTED_FLASH = ("info", "Capture requested - Replicator will render this source now.")


class CaptureView(TypedDict):
    command_id: str
    reissue_of: str | None
    state: str
    open: bool
    sent: str
    revision_id: str | None
    attempt: int
    max_attempts: int
    requested_ago: str | None
    captured_ago: str | None
    reason: str | None
    detail: str | None
    status_code: int | None
    image_width: int | None
    image_height: int | None
    size_bytes: int | None
    content_fingerprint: str | None
    final_url: str | None
    blob_uri: str | None
    kept: bool
    expires_at: datetime | None
    expired: bool
    persisted_at: datetime | None
    horizon_minutes: int
    dlq: str
    image_url: str | None
    image_note: str | None


#: Why a stored capture shows no image (archiver#380 D4), in the card's words.
NOTE_OLD_STORE = (
    "No image: stored before captures had their own bucket, beside raw downloads "
    "Archiver may not read."
)
NOTE_NO_READER = "No image: capture images are not readable on this server."


def capture_view(
    command: CaptureCommand | None,
    *,
    now: datetime,
    horizon: timedelta,
    image_reader: bool = False,
) -> CaptureView | None:
    """``None`` for a source never captured; else the card's fields for ``command``.

    ``image_reader``: whether the process holds the captures-bucket reader. The
    image itself is fetched by the browser from the image route, never here.
    """
    if command is None:
        return None
    expires = command.blob_expires_at
    if expires is not None and expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    return CaptureView(
        command_id=command.command_id,
        reissue_of=command.reissue_of,
        state=command.state,
        open=command.state == STATE_REQUESTED,
        sent=describe_profile(
            command.viewport_width, command.viewport_height, command.full_page, command.wait
        ),
        revision_id=str(command.source_revision_id) if command.source_revision_id else None,
        attempt=command.attempt,
        max_attempts=1 + MAX_CAPTURE_REISSUES,
        requested_ago=format_age(command.issued_at, now=now),
        captured_ago=format_age(command.captured_at, now=now),
        reason=command.reason,
        detail=command.detail,
        status_code=command.status_code,
        image_width=command.image_width,
        image_height=command.image_height,
        size_bytes=command.size_bytes,
        content_fingerprint=command.content_fingerprint,
        final_url=command.final_url,
        # Once kept, the temp URI goes with the temp store: show where the digest
        # lives in the permanent one (CR 13).
        blob_uri=_kept_uri(command) or command.blob_uri,
        kept=command.persisted_at is not None,
        expires_at=expires,
        expired=expires is not None and expires <= now,
        persisted_at=command.persisted_at,
        horizon_minutes=max(1, int(horizon.total_seconds() // 60)),
        dlq=DLQ,
        **_image_fields(command, now=now, image_reader=image_reader),
    )


def poll_flash(
    view: CaptureView | None, *, command: str | None, shown: str | None
) -> tuple[str, str] | None:
    """The poll's toast, given the command and state the card last rendered.

    ``None`` unless ``command`` - or the command it was re-issued as - has moved
    off ``shown`` to a closed state. Another command (a revision's capture,
    issued after this one closed) re-renders silently.
    """
    if view is None or command is None:
        return None
    if command not in (view["command_id"], view["reissue_of"]) or view["state"] == shown:
        return None
    return _outcome_flash(view)


def _outcome_flash(view: CaptureView) -> tuple[str, str] | None:
    """The toast for a closed ``view``; levels per docs/HTMX.md § Flash messages."""
    state = view["state"]
    if state == STATE_STORED:
        return ("success", f"Capture stored: {view['image_width']}×{view['image_height']} px.")
    if state == STATE_FAILED:
        code = f" · HTTP {view['status_code']}" if view["status_code"] is not None else ""
        return ("warning", f"Capture failed: {view['reason']}{code}.")
    if state == STATE_ABANDONED:
        attempt = view["attempt"]
        tail = f" (attempt {attempt} of {view['max_attempts']})" if attempt > 1 else ""
        return (
            "warning",
            f"No answer to the capture after {view['horizon_minutes']} min{tail}. Replicator "
            f"may still be retrying, or the command was dead-lettered ({view['dlq']}).",
        )
    return None


def image_path(command: CaptureCommand) -> str:
    """The dashboard route serving ``command``'s PNG."""
    return f"/dashboard/info-sources/{command.info_source_id}/captures/{command.command_id}.png"


def _image_fields(command: CaptureCommand, *, now: datetime, image_reader: bool) -> dict:
    """``image_url`` when the browser can fetch the image, else ``image_note`` saying why."""
    if command.state != STATE_STORED:
        return {"image_url": None, "image_note": None}
    if not in_captures_store(command.blob_uri):
        return {"image_url": None, "image_note": NOTE_OLD_STORE}
    if image_uri(command, now=now) is None:
        return {"image_url": None, "image_note": None}  # expired, or not a PNG
    if not image_reader:
        return {"image_url": None, "image_note": NOTE_NO_READER}
    return {"image_url": image_path(command), "image_note": None}


def _kept_uri(command: CaptureCommand) -> str | None:
    """The permanent store's URI once persisted; ``None`` before, or for a malformed digest."""
    if command.persisted_at is None or command.content_fingerprint is None:
        return None
    try:
        return kept_capture_uri(command.blob_uri, command.content_fingerprint)
    except ValueError:
        return None


# ---------------------------------------------------------------------------
# The policy: what it says, its form, and the form back into a policy (slice C)
# ---------------------------------------------------------------------------


def describe_wait(wait: Mapping[str, Any] | None) -> str:
    """When the page is captured, in the operator's words."""
    if not wait:
        return "after load"
    kind = wait.get("kind")
    if kind == "networkidle":
        return "once the network is idle"
    if kind == "selector":
        return f"once {wait.get('selector')} is visible"
    if kind == "delay":
        return f"{wait.get('seconds'):g} s after load"
    return f"after a {kind} wait"


def describe_profile(
    width: int, height: int, full_page: bool, wait: Mapping[str, Any] | None
) -> str:
    """``390×844, viewport only, once #main is visible``."""
    page = "full page" if full_page else "viewport only"
    return f"{width}×{height}, {page}, {describe_wait(wait)}"


class PolicyView(TypedDict):
    set: bool
    invalid: bool
    profile: str
    on_revision: bool


class PolicyForm(TypedDict):
    width: str
    height: str
    full_page: bool
    wait_kind: str
    wait_selector: str
    wait_seconds: str
    on_revision: bool


class PolicyFormError(ValueError):
    """The submitted form is not a policy; the message is the operator's to read."""


def policy_view(stored: dict | None) -> PolicyView:
    """The card's statement of the source's effective policy."""
    try:
        policy = effective_policy(stored)
    except ValidationError:
        return PolicyView(set=True, invalid=True, profile="", on_revision=False)
    return PolicyView(
        set=stored is not None,
        invalid=False,
        profile=_profile(policy),
        on_revision=policy.on_revision,
    )


def policy_form(stored: dict | None) -> PolicyForm:
    """The form's fields, prefilled from the effective policy (the default if unusable)."""
    try:
        policy = effective_policy(stored)
    except ValidationError:
        policy = effective_policy(None)
    wait = policy.wait
    return PolicyForm(
        width=str(policy.viewport.width),
        height=str(policy.viewport.height),
        full_page=policy.full_page,
        wait_kind=wait.kind if wait else "",
        wait_selector=(wait.selector or "") if wait else "",
        wait_seconds=f"{wait.seconds:g}" if wait and wait.seconds is not None else "",
        on_revision=policy.on_revision,
    )


def parse_policy_form(form: PolicyForm) -> CapturePolicy:
    """The submitted fields as a policy. Raises :class:`PolicyFormError`.

    Only the field the chosen wait kind uses is read, so a selector left over
    from switching kinds is not an error.
    """
    document: dict[str, Any] = {
        "viewport": {
            "width": _whole(form["width"], "width"),
            "height": _whole(form["height"], "height"),
        },
        "full_page": form["full_page"],
        "on_revision": form["on_revision"],
        "wait": _wait(form),
    }
    try:
        return CapturePolicy.model_validate(document)
    except ValidationError as e:
        raise PolicyFormError("; ".join(_error_line(err) for err in e.errors())) from e


def _wait(form: PolicyForm) -> dict[str, Any] | None:
    kind = form["wait_kind"]
    if kind == "":
        return None
    if kind == "selector":
        return {"kind": "selector", "selector": form["wait_selector"]}
    if kind == "delay":
        raw = form["wait_seconds"].strip()
        try:
            seconds = float(raw)
        except ValueError as e:
            raise PolicyFormError("delay seconds must be a number") from e
        return {"kind": "delay", "seconds": seconds}
    return {"kind": kind}


def _whole(raw: str, name: str) -> int:
    try:
        return int(raw.strip())
    except ValueError as e:
        raise PolicyFormError(f"{name} must be a whole number of pixels") from e


def _error_line(err: Mapping[str, Any]) -> str:
    where = ".".join(str(part) for part in err["loc"] if not isinstance(part, int))
    message = str(err["msg"]).removeprefix("Value error, ")
    return f"{where}: {message}" if where else message


def _profile(policy: CapturePolicy) -> str:
    wait = policy.wait.model_dump() if policy.wait else None
    return describe_profile(policy.viewport.width, policy.viewport.height, policy.full_page, wait)
