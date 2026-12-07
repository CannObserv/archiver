"""The browser wait's three form fields, shared by the Capture Policy and Fetch Mode cards.

Both cards post ``wait_kind`` (``""`` for none, ``networkidle``, ``selector`` or
``delay``), ``wait_selector`` and ``wait_seconds``. Only the field the chosen kind
uses is read, so a selector left over from switching kinds is not an error. The
grammar is ``src.core.browser_wait`` (archiver#380 C, archiver#615).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, TypedDict

from pydantic import ValidationError

from src.core.browser_wait import canonical_wait, seconds_text


class WaitFields(TypedDict):
    wait_kind: str
    wait_selector: str
    wait_seconds: str


class WaitFormError(ValueError):
    """The submitted fields are not a wait; the message is the operator's to read."""


def wait_fields(wait: Mapping[str, Any] | None) -> WaitFields:
    """The fields prefilled from a stored (or about-to-be-stored) wait map."""
    if not wait:
        return WaitFields(wait_kind="", wait_selector="", wait_seconds="")
    seconds = wait.get("seconds")
    return WaitFields(
        wait_kind=str(wait.get("kind") or ""),
        wait_selector=str(wait.get("selector") or ""),
        # As stored when not a number: the operator corrects it in place (CR 2).
        wait_seconds=_seconds_field(seconds),
    )


def _seconds_field(seconds: Any) -> str:
    if seconds is None:
        return ""
    return seconds if isinstance(seconds, str) else seconds_text(seconds)


def wait_document(kind: str, selector: str, seconds: str) -> dict[str, Any] | None:
    """The fields as an unvalidated wait map, or ``None`` for no condition.

    Raises :class:`WaitFormError` when ``delay``'s seconds are not a number.
    """
    if kind == "":
        return None
    if kind == "selector":
        return {"kind": "selector", "selector": selector}
    if kind == "delay":
        try:
            value = float(seconds.strip())
        except ValueError as e:
            raise WaitFormError("delay seconds must be a number") from e
        return {"kind": "delay", "seconds": value}
    return {"kind": kind}


def parse_wait_fields(kind: str, selector: str, seconds: str) -> dict[str, Any] | None:
    """The fields as a canonical wait map, or ``None``. Raises :class:`WaitFormError`."""
    document = wait_document(kind, selector, seconds)
    try:
        return canonical_wait(document)
    except ValidationError as e:
        raise WaitFormError("; ".join(error_line(err) for err in e.errors())) from e


def error_line(err: Mapping[str, Any]) -> str:
    """One pydantic error in the operator's words: ``where: message``."""
    where = ".".join(str(part) for part in err["loc"] if not isinstance(part, int))
    message = str(err["msg"]).removeprefix("Value error, ")
    return f"{where}: {message}" if where else message
