"""A character Postgres cannot store is a client error, not a crash (archiver#650).

Postgres refuses a NUL byte in ``text`` (SQLSTATE 22021) and an escape ``jsonb``
cannot decode (22P05) with a ``DBAPIError``. One handler answers both: a 422
envelope on the API, a 400 page on the dashboard, and no ERROR traceback. Every
other ``DBAPIError`` keeps the 500 and the incident id - it is a real fault, and
a caller must not learn from a status code that a query or a connection failed.

The exceptions below are the driver's own classes, wrapped the way SQLAlchemy's
asyncpg adapter wraps them, so the SQLSTATE the handler reads is the real one.
No database is reached.
"""

from __future__ import annotations

from typing import Any

import asyncpg
import pytest
from fastapi import APIRouter, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import DBAPIError

from src.api.errors import register_error_handlers
from src.dashboard.errors import dashboard_dbapi_error
from src.dashboard.exceptions import DashboardNotFound


def _dbapi_error(exc_class: type[BaseException]) -> DBAPIError:
    """A ``DBAPIError`` around one of asyncpg's PostgreSQL errors."""
    orig = exc_class('invalid byte sequence for encoding "UTF8": 0x00')
    return DBAPIError("INSERT INTO info_items (name) VALUES ($1)", {"name": "a\x00b"}, orig)


def _raise_nul() -> Any:
    raise _dbapi_error(asyncpg.exceptions.CharacterNotInRepertoireError)


def _raise_jsonb_escape() -> Any:
    raise _dbapi_error(asyncpg.exceptions.UntranslatableCharacterError)


def _raise_unique_violation() -> Any:
    raise _dbapi_error(asyncpg.exceptions.UniqueViolationError)


def _build_app() -> FastAPI:
    """The real registration order: API handlers, then the dashboard's slots."""
    app = FastAPI()
    register_error_handlers(app)
    app.add_exception_handler(DashboardNotFound, dashboard_dbapi_error)
    app.add_exception_handler(DBAPIError, dashboard_dbapi_error)

    router = APIRouter()

    for path, handler in (
        ("/api/v1/nul", _raise_nul),
        ("/api/v1/jsonb-escape", _raise_jsonb_escape),
        ("/api/v1/unique", _raise_unique_violation),
        ("/dashboard/nul", _raise_nul),
        ("/dashboard/unique", _raise_unique_violation),
    ):
        router.add_api_route(path, handler, methods=["GET"])

    app.include_router(router)
    return app


@pytest.fixture()
def client() -> TestClient:
    return TestClient(_build_app(), raise_server_exceptions=False)


def test_api_nul_is_a_422_envelope(client: TestClient) -> None:
    """A NUL in a bound parameter answers 422 with the envelope, not a 500."""
    r = client.get("/api/v1/nul")

    assert r.status_code == 422
    body = r.json()["detail"]
    assert body["kind"] == "body"
    assert body["message"] == "text may not contain a NUL character"
    assert body["errors"] == []


def test_api_jsonb_escape_is_the_same_422(client: TestClient) -> None:
    """SQLSTATE 22P05 is the same client mistake and takes the same arm."""
    r = client.get("/api/v1/jsonb-escape")

    assert r.status_code == 422
    assert r.json()["detail"]["message"] == "text may not contain a NUL character"


def test_api_rejection_is_logged_at_warning_without_a_traceback(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    """Input is not a crash: WARNING with the path, no ERROR and no exc_info."""
    caplog.set_level("DEBUG")
    client.get("/api/v1/nul")

    rejections = [
        r for r in caplog.records if r.getMessage() == "Rejected a value Postgres cannot store"
    ]
    assert len(rejections) == 1
    assert rejections[0].levelname == "WARNING"
    assert rejections[0].exc_info is None
    assert rejections[0].path == "/api/v1/nul"  # type: ignore[attr-defined]
    assert not [r for r in caplog.records if r.levelname == "ERROR"]


def test_api_other_dbapi_error_stays_a_500(client: TestClient) -> None:
    """A unique violation is ours, not the caller's: still the 500 envelope."""
    r = client.get("/api/v1/unique")

    assert r.status_code == 500
    assert r.json()["detail"] == {
        "kind": "server",
        "message": "internal server error",
        "errors": [],
    }


def test_dashboard_nul_is_a_400_page(client: TestClient) -> None:
    """A browser gets a 400 page that names the character, not a crash page."""
    r = client.get("/dashboard/nul")

    assert r.status_code == 400
    assert r.headers["content-type"].startswith("text/html")
    assert "NUL byte" in r.text
    assert "Something went wrong" not in r.text
    assert "Incident" not in r.text


def test_dashboard_other_dbapi_error_keeps_the_crash_page(client: TestClient) -> None:
    """Any other database failure is still a 500 with an incident id."""
    r = client.get("/dashboard/unique")

    assert r.status_code == 500
    assert "Something went wrong" in r.text
    assert "Incident" in r.text
