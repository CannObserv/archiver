"""HTML error pages for `/dashboard`, wrapping the API's JSON handlers (#178).

FastAPI exception handlers are app-wide and there is exactly **one slot per
exception class** - ``add_exception_handler(Exception, ...)`` assigns, it does
not append. So a dashboard handler cannot simply be *added*: registering a
second one would take `/api/v1` with it and answer the SDK with HTML. Each
handler here therefore branches on the path and delegates the non-dashboard case
straight back to `src/api/errors.py`. Registration order is load-bearing -
`register_dashboard(app)` runs after `register_error_handlers(app)` in
`src/api/main.py`, so these wrappers are the ones installed.

Four classes are wrapped, because all four answer a browser today:

* ``Exception`` - the crash the issue was filed about.
* ``StarletteHTTPException`` - FastAPI's own 404 on a mistyped `/dashboard/...`
  URL, its 405, and any ``raise_envelope`` a dashboard route makes.
* ``RequestValidationError`` - the one arm `src/dashboard/pagination.py` could
  not close by clamping: a `Form(...)` field that never arrives.
* ``DBAPIError`` - a NUL byte Postgres refuses (archiver#650): a 400 page, not
  the crash. Any other database error is re-raised to the ``Exception`` arm.

**Shape depends on the request.** A *partial* htmx request (a poll, a row save)
gets `_error_body.html` alone: its body is discarded or retargeted into part of
the page, where a whole `<!doctype html>` document would be nested markup. A
hard load and a *boosted* navigation get the standalone `_error.html`. htmx takes
a boosted response's `<body>` and `<title>` the same way for every page, and the
document's `<head>` carries the build `<meta>` that `static/stale-build.js`
compares, so a new release's error page reloads rather than swapping into an
old tab's `<head>` (#586).

**And htmx will not swap a non-2xx at all** unless told to, which is why the
page alone is not the fix: see the `htmx:beforeSwap` listener in
`static/htmx-errors.js`, which swaps the error page in for a boosted request.

A *partial* failure must not replace the screen, so it is announced instead -
through ``HX-Trigger: showFlash``, the same mechanism every other dashboard
outcome uses. htmx reads that header before it decides whether to swap, so the
event fires from a response it then discards (proved against the real library in
``tests/js/htmx-error-trigger.test.js``). Reusing it also makes one class of bug
unrepresentable: ``json.dumps`` escapes non-ASCII, where the hand-written header
this replaced was latin-1 and turned an em dash into ``?`` on every crash toast.
"""

from __future__ import annotations

import http
import json
import secrets

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import Response
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException

from src.api.errors import (
    database_error_handler,
    http_exception_handler,
    request_validation_handler,
    unhandled_exception_handler,
    unstorable_text_sqlstate,
)
from src.core.logging import get_logger
from src.dashboard.build_header import build_headers, is_dashboard_path
from src.dashboard.exceptions import DashboardNotFound
from src.dashboard.templating import dashboard_templates

logger = get_logger(__name__)

_templates = dashboard_templates()

_CRASH_HEADING = "Something went wrong"
_CRASH_MESSAGE = (
    "The dashboard could not complete that request. Nothing further was attempted; "
    "work already confirmed is unaffected."
)

# FastAPI's stock detail strings, which read as terse machine output on a page.
_STOCK_DETAIL = {
    "Not Found": "That page does not exist. It may have been renamed, or the ID may be wrong.",
    "Method Not Allowed": "That address does not accept this kind of request.",
}


def _is_dashboard(request: Request) -> bool:
    """Whether this request wants HTML rather than the JSON envelope."""
    return is_dashboard_path(request.url.path)


def _heading_for(status_code: int) -> str:
    if status_code >= 500:
        return _CRASH_HEADING
    try:
        return f"{status_code} - {http.HTTPStatus(status_code).phrase}"
    except ValueError:
        return f"{status_code} - Error"


def _flash_header(message: str) -> str:
    """The ``HX-Trigger`` value that raises one error toast.

    ASCII by construction: `json.dumps` escapes anything wider, so no message -
    including one interpolated from a row an operator typed - can either mangle
    the toast or raise inside the error handler, which would cost them the page
    as well as the request.
    """
    return json.dumps({"showFlash": {"level": "error", "body": " ".join(message.split())}})


def _render(
    request: Request,
    *,
    status_code: int,
    message: str,
    heading: str | None = None,
    incident_id: str | None = None,
    toast: str | None = None,
    extra_headers: dict[str, str] | None = None,
) -> Response:
    """Render the error page: the bare block for a partial, else the full document."""
    is_htmx = "HX-Request" in request.headers
    is_partial = is_htmx and request.headers.get("HX-Boosted") != "true"
    template = "_error_body.html" if is_partial else "_error.html"
    # `Allow` on a 405 is required by RFC 9110 and rides on the exception, so
    # those go on first; the flash is ours and wins any collision.
    headers = dict(extra_headers or {})
    # Only a *partial* gets the toast. A hard load has no htmx to read it, and a
    # boosted request swaps the page in, which has already said this once.
    if is_partial:
        headers["HX-Trigger"] = _flash_header(toast or message)
    # The 500 is sent from ServerErrorMiddleware, outside BuildHeaderMiddleware,
    # so every error shape names its build here (#589).
    headers.update(build_headers())
    return _templates.TemplateResponse(
        request,
        template,
        {
            "heading": heading or _heading_for(status_code),
            "message": message,
            "incident_id": incident_id,
        },
        status_code=status_code,
        headers=headers,
    )


async def dashboard_unhandled_exception(request: Request, exc: Exception) -> Response:
    """Uncaught exception: HTML + an incident id on `/dashboard`, else the envelope.

    The page never carries ``str(exc)`` - an exception message is as likely to
    hold a DSN or a bound parameter as anything an operator can act on. The id
    is the join: printed once here, logged once beside the traceback.
    """
    if not _is_dashboard(request):
        return await unhandled_exception_handler(request, exc)

    incident_id = secrets.token_hex(4)
    logger.exception(
        "Unhandled exception on a dashboard route",
        exc_info=exc,
        extra={"incident_id": incident_id, "path": request.url.path},
    )
    return _render(
        request,
        status_code=500,
        message=_CRASH_MESSAGE,
        incident_id=incident_id,
        toast=f"{_CRASH_HEADING} - incident {incident_id}.",
    )


async def dashboard_http_exception(request: Request, exc: StarletteHTTPException) -> Response:
    """HTTPException: the envelope's ``message`` is author-written prose - show it."""
    if not _is_dashboard(request):
        return await http_exception_handler(request, exc)

    detail = exc.detail
    if isinstance(detail, dict) and "message" in detail:
        message = str(detail["message"])
    elif isinstance(detail, str) and detail:
        message = _STOCK_DETAIL.get(detail, detail)
    else:
        message = _heading_for(exc.status_code)

    # A 5xx raised deliberately still deserves the incident id: the operator's
    # next move is the log either way.
    incident_id = None
    if exc.status_code >= 500:
        incident_id = secrets.token_hex(4)
        logger.exception(
            "Server-error HTTPException on a dashboard route",
            exc_info=exc,
            extra={"incident_id": incident_id, "path": request.url.path, "detail": message},
        )

    return _render(
        request,
        status_code=exc.status_code,
        message=message,
        incident_id=incident_id,
        toast=None if incident_id is None else f"{message} - incident {incident_id}.",
        extra_headers=exc.headers,
    )


async def dashboard_request_validation(request: Request, exc: RequestValidationError) -> Response:
    """A malformed request FastAPI rejects before any dashboard code runs.

    Reachable only through a form the browser did not fill as the template
    intended - every dashboard query param is a ``str`` that
    `src/dashboard/pagination.py` clamps by hand, pinned by
    ``test_no_dashboard_route_declares_a_coercible_param``. Rendering it is
    still better than the silence htmx gives a 422 nobody handles.
    """
    if not _is_dashboard(request):
        return await request_validation_handler(request, exc)

    fields = [str(err["loc"][-1]) for err in exc.errors() if err.get("loc")]
    named = ", ".join(dict.fromkeys(fields))
    message = (
        f"That form could not be submitted - check: {named}."
        if named
        else "That form could not be submitted."
    )
    return _render(request, status_code=422, message=message)


_UNSTORABLE_MESSAGE = (
    "That input held a character that cannot be stored (a NUL byte), so nothing was "
    "saved. Remove it and try again."
)


async def dashboard_database_error(request: Request, exc: DBAPIError) -> Response:
    """A NUL Postgres refused: a 400 page, or a toast for a partial (archiver#650).

    The operator's input, not a crash, so no incident id and a WARNING without a
    traceback. A dashboard free-text filter never gets here: ``free_text`` drops
    the NUL first, so a paste still searches. Any other database error is
    re-raised to the ``Exception`` arm, the crash page and its incident id.
    """
    if not _is_dashboard(request):
        return await database_error_handler(request, exc)
    sqlstate = unstorable_text_sqlstate(exc)
    if sqlstate is None:
        raise exc
    logger.warning(
        "Refused text Postgres cannot store (a NUL) on a dashboard route",
        extra={"path": request.url.path, "sqlstate": sqlstate},
    )
    return _render(request, status_code=400, message=_UNSTORABLE_MESSAGE)


async def dashboard_not_found(request: Request, exc: DashboardNotFound) -> Response:
    """A dashboard route's own "no such row" - its message is the page's."""
    return _render(request, status_code=404, message=exc.message)


__all__ = [
    "dashboard_database_error",
    "dashboard_http_exception",
    "dashboard_not_found",
    "dashboard_request_validation",
    "dashboard_unhandled_exception",
]
