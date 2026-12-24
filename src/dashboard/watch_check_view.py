"""The check-now control's context (archiver#370, #485): a ``CheckState`` made renderable.

Pure: the route reads the item's latest ``watch_check_commands`` row and its
``watch_status`` row, ``src.core.services.watch_check.check_state`` places them
on the ladder, and this turns the result into what ``_watch_check.html`` and
the Health cell show, and decides what the control's poll answers.

**One toast per command, from the poll alone (#485).** The poll's URL carries
the command and rung the page last rendered; ``poll_answer`` toasts only when
that same command now stands on a different rung. A section render, a reload
or a GET without those params renders the rung and never replays its toast. A
command sent for a retrieval (archiver#714) refreshes the section and says nothing.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TypedDict

from src.core.services.watch_check import CheckState
from src.dashboard.watch_panel import format_age

#: How often the control re-reads itself while its command is pending.
POLL_SECONDS = 5

#: After no answer, slower: a later completion still lands as done (D5).
NO_ANSWER_POLL_SECONDS = 30

#: How long after the request no answer keeps watching: Watcher reaps a silent
#: fetch at 1800 s and errors the item after 3 re-issues, about 2 h. Never less
#: than twice the timeout, so a long configured timeout still leaves a window.
NO_ANSWER_WATCH = timedelta(hours=2)

#: The stream a dead-lettered command lands on - Watcher's, probed by broker.
DLQ = "info.watch-check.dlq"

#: The request's toast: transient, because a request is not an outcome.
REQUESTED_FLASH = ("info", "Check requested - Watcher will fetch this item now.")


class CheckView(TypedDict):
    kind: str
    command_id: str
    open: bool
    retrieval: bool
    polls: bool
    poll_seconds: int
    requested_ago: str | None
    reason: str | None
    health: str | None
    health_reason: str | None
    health_status_code: int | None
    timeout_minutes: int
    dlq: str


@dataclass(frozen=True, slots=True)
class PollAnswer:
    """``changed`` False: a 204, the timer runs on. Else the block, refreshed."""

    changed: bool
    flash: tuple[str, str] | None = None


def check_view(state: CheckState | None, *, now: datetime, timeout: timedelta) -> CheckView | None:
    """``None`` for an item never checked; else the control's fields for ``state``."""
    if state is None:
        return None
    horizon = max(NO_ANSWER_WATCH, 2 * timeout)
    watching = state.kind == "no_answer" and now - state.requested_at < horizon
    return CheckView(
        kind=state.kind,
        command_id=state.command_id,
        open=state.open,
        retrieval=state.retrieval,
        polls=state.open or watching,
        poll_seconds=POLL_SECONDS if state.open else NO_ANSWER_POLL_SECONDS,
        requested_ago=format_age(state.requested_at, now=now),
        reason=state.reason,
        health=state.health,
        health_reason=state.health_reason,
        health_status_code=state.health_status_code,
        timeout_minutes=max(1, int(timeout.total_seconds() // 60)),
        dlq=DLQ,
    )


def poll_answer(view: CheckView | None, *, command: str | None, shown: str | None) -> PollAnswer:
    """What the poll answers, given what the page last rendered.

    Unchanged only while the same command still polls on the same rung. A
    different command (another tab clicked) or no params re-renders silently:
    only this page's own command, moved to a new rung, toasts. A retrieval's
    never does: nobody clicked, and the Retrieval block says how it ended.
    """
    if view is None or command is None or view["command_id"] != command:
        return PollAnswer(changed=True)
    if view["kind"] == shown:
        return PollAnswer(changed=not view["polls"])
    return PollAnswer(changed=True, flash=None if view["retrieval"] else _outcome_flash(view))


def _outcome_flash(view: CheckView) -> tuple[str, str] | None:
    """The toast for the rung ``view`` stands on; levels per docs/HTMX.md."""
    kind = view["kind"]
    if kind == "done":
        health = (view["health"] or "unknown").upper()
        if view["health"] == "ok":
            return ("success", f"Check done: health {health}.")
        detail = view["health_reason"] or "reason not reported"
        if view["health_status_code"] is not None:  # the watch_health macro's rule
            detail += f" · {view['health_status_code']}"
        return ("warning", f"Check done: health {health} - {detail}.")
    if kind == "rejected":
        return ("warning", f"Check rejected by Watcher: {view['reason']}.")
    if kind == "no_answer":
        return (
            "warning",
            f"No answer to the check after {view['timeout_minutes']} min. Watcher may have "
            f"dead-lettered it ({view['dlq']}), be down, or still be fetching; "
            "a later answer still shows here.",
        )
    return None
