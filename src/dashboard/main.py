"""Dashboard registration - call register_dashboard(app) once at startup."""

from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import RedirectResponse
from sqlalchemy.exc import DBAPIError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.requests import Request

from src.dashboard.build_header import BuildHeaderMiddleware
from src.dashboard.deps import DashboardAuthRequired, require_same_origin
from src.dashboard.errors import (
    dashboard_dbapi_error,
    dashboard_http_exception,
    dashboard_not_found,
    dashboard_request_validation,
    dashboard_unhandled_exception,
)
from src.dashboard.exceptions import DashboardNotFound
from src.dashboard.routes.bus_triage import router as bus_triage_router
from src.dashboard.routes.domains import router as domains_router
from src.dashboard.routes.index import router as index_router
from src.dashboard.routes.info_items import router as info_items_router
from src.dashboard.routes.info_sources import router as info_sources_router
from src.dashboard.routes.notifications import router as notifications_router
from src.dashboard.routes.power_map import router as power_map_router
from src.dashboard.routes.register import router as register_router
from src.dashboard.routes.rep_specs import router as rep_specs_router
from src.dashboard.routes.settings import router as settings_router
from src.dashboard.routes.source_revisions import router as source_revisions_router
from src.dashboard.static_assets import STATIC_MOUNT, VersionedStaticFiles


async def _dashboard_auth_redirect(
    request: Request, exc: DashboardAuthRequired
) -> RedirectResponse:
    return RedirectResponse(url=exc.redirect_to, status_code=307)


def register_dashboard(app: FastAPI) -> None:
    """Mount static files, register exception handlers, include dashboard routers.

    **Call after ``register_error_handlers(app)``.** Each wrapping handler below
    takes the app's only slot for its exception class and delegates
    non-dashboard paths back to the API handler it wrapped; installed in the
    other order, the API's would replace *these* and a browser would be back to
    reading JSON (#178).
    """
    static_dir = Path(__file__).parent / "static"
    # Cache-Control per request: immutable only for the live build's URL (#584).
    app.mount(
        STATIC_MOUNT,
        VersionedStaticFiles(directory=str(static_dir)),
        name="dashboard-static",
    )
    # X-Archiver-Build on every /dashboard response, for stale-build.js (#589).
    app.add_middleware(BuildHeaderMiddleware)
    app.add_exception_handler(DashboardAuthRequired, _dashboard_auth_redirect)
    app.add_exception_handler(DashboardNotFound, dashboard_not_found)
    app.add_exception_handler(Exception, dashboard_unhandled_exception)
    app.add_exception_handler(StarletteHTTPException, dashboard_http_exception)
    app.add_exception_handler(RequestValidationError, dashboard_request_validation)
    # A NUL byte in a form field or a path param is a 400 page, not a 500 crash
    # page: Postgres refuses it, the operator typed it, and the driver names no
    # field (#650). Starlette picks this over the Exception handler by MRO.
    app.add_exception_handler(DBAPIError, dashboard_dbapi_error)
    # include_in_schema=False on every router: dashboard routes are HTML +
    # proxy-header auth, and clients/python/scripts/regen.sh generates the SDK
    # from app.openapi() - any leaked path becomes public client surface (#87).
    # require_same_origin on every router: the login cookie is the only
    # credential and rides a cross-port request from this VM, so each write must
    # come from our own origin (#404). Mounted here, it covers routes by
    # construction and resolves ahead of each route's auth and session; the
    # walk in tests/dashboard/test_same_origin_guard.py catches a way around it.
    for router in (
        bus_triage_router,
        domains_router,
        register_router,
        index_router,
        info_items_router,
        info_sources_router,
        notifications_router,
        power_map_router,
        rep_specs_router,
        source_revisions_router,
        settings_router,
    ):
        app.include_router(
            router, include_in_schema=False, dependencies=[Depends(require_same_origin)]
        )
