"""Shared fixtures for Archiver service tests — async engine + httpx client."""

import asyncio
import hashlib
import os
import re
from collections.abc import AsyncGenerator
from pathlib import Path

import httpx2
import pytest
from alembic import command as alembic_command
from alembic.config import Config as AlembicConfig
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from ulid import ULID

from src.api.deps import get_db_session
from src.api.main import app
from src.core.db_safety import database_name
from tests.httpx2_wire import Httpx2Wire

# ---------------------------------------------------------------------------
# Test API key — seeded once per session; all existing tests send this value.
# After Epic 2, require_api_key does a DB hash lookup instead of env-var check.
# ---------------------------------------------------------------------------
_TEST_API_KEY_RAW = "test-secret-key"
_TEST_API_KEY_HASH = hashlib.sha256(_TEST_API_KEY_RAW.encode()).hexdigest()

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
if not TEST_DATABASE_URL:
    raise RuntimeError(
        "TEST_DATABASE_URL is not set. "
        "It lives in the repo .env: load it as AGENTS.md § Environment Files "
        "shows, or run bash scripts/pre-ship.sh, which loads it alone."
    )


def _check_test_url_safety(test_url: str) -> None:
    """Raise unless test_url names a ``_test`` database other than production's.

    Prevents DROP SCHEMA ... CASCADE teardown from destroying production data
    when TEST_DATABASE_URL is accidentally set to a production connection string.
    The comparisons catch the URL a sourced env file supplies; the name rule
    holds without one, as it must since archiver#339 made ``/etc/archiver/.env``
    root's alone. ``_test`` only, not ``_dev``: archiver_dev keeps its data.
    """
    for var in ("ARCHIVER_DATABASE_URL", "DATABASE_URL"):
        prod_url = os.environ.get(var)
        if prod_url and test_url == prod_url:
            raise RuntimeError(
                f"TEST_DATABASE_URL must not equal {var}. "
                "Teardown runs DROP SCHEMA IF EXISTS information CASCADE "
                "and would destroy all production data. "
                "Set TEST_DATABASE_URL to a dedicated test database "
                "(database name should include '_test')."
            )
    name = database_name(test_url)
    if not (name and name.endswith("_test")):
        raise RuntimeError(
            f"TEST_DATABASE_URL names database {name or '<unparseable>'!r}; the name "
            "must end in '_test'. Teardown runs DROP SCHEMA IF EXISTS information "
            "CASCADE against it, so anything else is refused (archiver#339)."
        )


_check_test_url_safety(TEST_DATABASE_URL)

# Point the application itself at the test database for the whole session.
#
# The `client` fixture runs the real FastAPI lifespan, and anything resolving
# the URL from the environment rather than through the `get_db_session`
# override — get_engine() for the outbox publisher, alembic's get_url(), and
# the src.core.db_safety production guard — would otherwise read the
# *production* ARCHIVER_DATABASE_URL that .env supplies. Pinning it makes the
# override and the environment agree, and means a test can never reach
# production even if it bypasses the dependency override.
#
# DATABASE_URL is cleared because src.core.database falls back to it.
#
# At import rather than in a fixture because it must be in place before *any*
# fixture resolves the URL, and deliberately never restored — the process
# exists only to run this suite, and a restore would hand the production URL
# back. This is the single mechanism managing these two variables.
os.environ["ARCHIVER_DATABASE_URL"] = TEST_DATABASE_URL
os.environ.pop("DATABASE_URL", None)

# Scrub every outbound-service address for the same reason, and one more
# (archiver#157): the DB pin above contains *transactional* writes, but an HTTP
# call or a stream publish is a side effect no savepoint can roll back. On
# 2026-08-13 a suite run with /etc/archiver/.env sourced provisioned 108 real
# WatchedItems into production watcher — the lifespan read WATCHER_BASE_URL and
# built a real client, and every provisioning route's POST went to the live
# service (all 201; watch_error notification flood until hand-cleaned). That
# specific route is closed by construction since archiver#142 (no SDK, no
# outbound HTTP to Watcher at all), so the two WATCHER_* names have left this
# list — the incident stays because the *reasoning* generalises to what remains. The
# Redis vars ride along because the lifespan starts the outbox publisher and
# registry-snapshot tasks against ARCHIVER_REDIS_URL — the production broker,
# where a live consumer now reconciles info.registry; only the savepoint
# fixture's uncommitted rows kept the streams clean that day. The two
# systemd-only gates (ARCHIVER_BUS_CONSUMER, ARCHIVER_ALLOW_PRODUCTION_DB)
# must never be honoured in a test process at all.
#
# The Power Map pair (archiver#304) rides along for the HTTP half of that
# reasoning: the lifespan builds a real client from ARCHIVER_POWER_MAP_API_KEY,
# and a route test that forgot its fake would read production Power Map with
# the service's credential. Tests use tests/core/power_map/fake.py.
#
# Same mechanism and reasoning as the DB pin: at import, before any fixture,
# never restored. A test that needs one of these sets it explicitly
# (monkeypatch.setenv), which restores itself on teardown.
_OUTBOUND_SERVICE_ENV_VARS = (
    "ARCHIVER_REDIS_URL",
    "ARCHIVER_DEV_REDIS_URL",
    "ARCHIVER_BUS_CONSUMER",
    "ARCHIVER_ALLOW_PRODUCTION_DB",
    "ARCHIVER_POWER_MAP_API_KEY",
    "ARCHIVER_POWER_MAP_BASE_URL",
    "ARCHIVER_DEV_POWER_MAP_API_KEY",
    # The drift check's Status monitor (#338): a disabled monitor still pages on
    # an alert, and a stray ok masks real silence, so no test holds the real one.
    "ARCHIVER_STATUS_URL",
    "CO_ARCHIVER_DRIFT_MONITOR_ID",
    # The nightly backup (#233): its monitor for the drift reason; its bucket
    # and key so a test that forgot its fake client cannot write the real one.
    "CO_ARCHIVER_BACKUP_MONITOR_ID",
    "ARCHIVER_BACKUP_BUCKET",
    "GOOGLE_APPLICATION_CREDENTIALS",
    # The liveness heartbeat (#297), for the drift reason, and the directory its
    # key is read from: with both, a lifespan test would check in for production.
    "CO_ARCHIVER_LIVE_MONITOR_ID",
    "CREDENTIALS_DIRECTORY",
    # The org follower's monitor (#476), for the drift reason.
    "CO_ARCHIVER_PM_ORG_REFRESH_MONITOR_ID",
    # The Watcher domain import's credential (#360): its --base-url has no
    # default, but a test that forgot to inject ``environ`` must not hold a key.
    "ARCHIVER_API_KEY",
    # Notifier (#368), the watcher#277 incident itself: a lifespan holding these
    # would build a real client, and a notification cannot be recalled. The dev
    # pair too, so nothing a test runs can map it. CREDENTIALS_DIRECTORY is above.
    "ARCHIVER_NOTIFIER_BASE_URL",
    "ARCHIVER_NOTIFIER_API_KEY",
    "ARCHIVER_NOTIFIER_ENABLED",
    "ARCHIVER_DEV_NOTIFIER_BASE_URL",
    "ARCHIVER_DEV_NOTIFIER_API_KEY",
    # The processor-text reader (#367): with a bucket and CREDENTIALS_DIRECTORY
    # (above), a lifespan test would build a real GCS client.
    "ARCHIVER_PROCESSOR_TEXT_BUCKET",
)
for _var in _OUTBOUND_SERVICE_ENV_VARS:
    os.environ.pop(_var, None)
# And by prefix (#368): a Notifier variable added later is cleared before anyone
# remembers to list it. The names above stay, so the audit can see them.
NOTIFIER_ENV_PREFIXES = ("ARCHIVER_NOTIFIER_", "ARCHIVER_DEV_NOTIFIER_")
for _var in [name for name in os.environ if name.startswith(NOTIFIER_ENV_PREFIXES)]:
    os.environ.pop(_var, None)

# Behaviour switches a sourced env file may carry. Not outbound themselves, but
# ARCHIVER_PERSIST_ISSUANCE set in /etc/archiver/.env would make every revision a
# test records also write a persist command and an outbox row, and counts that
# pass in CI would fail on this VM. Tests that need it set it (archiver#276).
os.environ.pop("ARCHIVER_PERSIST_ISSUANCE", None)
# And media issuance (archiver#662): set, every media request a test makes would
# also send a content.media command. Tests that need it set it.
os.environ.pop("ARCHIVER_MEDIA_ISSUANCE", None)
# And processing issuance (archiver#662 slice C), for content.process.
os.environ.pop("ARCHIVER_PROCESSING_ISSUANCE", None)
# And retrieval issuance (archiver#714), for info.watch-check.
os.environ.pop("ARCHIVER_RETRIEVAL_ISSUANCE", None)
# Same for the content.fetch-policy producer (archiver#366): set in a shell, every
# domain write a test makes would also queue an outbox row. Tests that need it
# set it.
os.environ.pop("ARCHIVER_FETCH_POLICY_PRODUCER", None)
# And check-now (archiver#370): set in a shell, every Watcher panel a test renders
# would carry the block. Tests that need it set it.
os.environ.pop("ARCHIVER_WATCH_CHECK_ENABLED", None)
# And capture now (archiver#380): set in a shell, every InfoSource detail a test
# renders would carry the card. Tests that need it set it.
os.environ.pop("ARCHIVER_CAPTURE_ENABLED", None)
# And the notify cutover instant (archiver#369): set in a shell, every lifespan a
# test runs would refuse to start without Notifier, or queue sends with it.
os.environ.pop("ARCHIVER_NOTIFY_CUTOVER_AT", None)
os.environ.pop("ARCHIVER_DEV_NOTIFY_CUTOVER_AT", None)


# ---------------------------------------------------------------------------
# The browser tier (archiver#546): collected only when ``-m`` selects it, or
# when a command-line path names something under ``tests/browser/`` (CR 3:
# pytest never consults this hook for an explicit file, so a named directory
# follows suit rather than silently collecting nothing).
#
# Not by ``addopts``: a command-line ``-m`` replaces that expression, so CI's
# ``-m "not integration"`` would bring the tier back (power-map #304). Ignoring
# the directory also means a run that never asked for the tier never imports
# Playwright, so the default gate needs no ``browser`` group; one that asks
# without it fails on ``tests/browser/conftest.py``'s import, never a skip.
# ---------------------------------------------------------------------------
BROWSER_DIR = Path(__file__).resolve().parent / "browser"
_NOT_BROWSER = re.compile(r"\bnot\s+browser\b")
_BROWSER = re.compile(r"\bbrowser\b")


def selects_browser(markexpr: str) -> bool:
    """True when a ``-m`` expression names ``browser`` other than as ``not browser``."""
    return bool(_BROWSER.search(_NOT_BROWSER.sub("", markexpr)))


def in_browser_tier(path: Path) -> bool:
    """True for ``tests/browser/`` and anything under it, compared resolved (CR 2)."""
    resolved = path.resolve()
    return resolved == BROWSER_DIR or BROWSER_DIR in resolved.parents


def names_browser_path(args: list[str], invocation_dir: Path) -> bool:
    """True when a command-line path (``file::node`` ids too) lies in the tier."""
    return any(in_browser_tier(invocation_dir / arg.split("::")[0]) for arg in args)


def pytest_ignore_collect(collection_path: Path, config: pytest.Config) -> bool | None:
    """Leave ``tests/browser/`` uncollected unless the run asks for it."""
    if not in_browser_tier(collection_path):
        return None
    if selects_browser(config.option.markexpr or ""):
        return None
    if names_browser_path(config.args, config.invocation_params.dir):
        return None
    return True


def _run_alembic_upgrade() -> None:
    """Run alembic upgrade head against TEST_DATABASE_URL.

    Must execute in a thread (via run_in_executor) because alembic/env.py
    calls asyncio.run() internally, which conflicts with a running event loop.
    alembic's get_url() reads ARCHIVER_DATABASE_URL, which the module-level pin
    above has already set to the test database.
    """
    cfg = AlembicConfig(str(Path(__file__).parent.parent / "alembic.ini"))
    alembic_command.upgrade(cfg, "head")


@pytest.fixture(autouse=True)
def httpx2_wire(monkeypatch) -> Httpx2Wire:
    """httpx2's network for this test: planted routes only, anything else fails (#519, #520).

    Power Map's and Notifier's SDKs run on httpx2, which respx can't see; see
    ``tests/httpx2_wire.py``. Request it by name to plant routes or read ``calls``.
    """
    wire = Httpx2Wire()

    async def send(transport: httpx2.AsyncHTTPTransport, request: httpx2.Request):
        return await wire.send(request)

    def send_sync(transport: httpx2.HTTPTransport, request: httpx2.Request):
        return wire.send_sync(request)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", send_sync)
    return wire


@pytest.fixture(scope="session")
def anyio_backend():
    return "asyncio"


@pytest.fixture(scope="session")
async def test_engine():
    # Run the full migration chain in a thread — alembic calls asyncio.run()
    # internally, which requires a thread with no existing event loop.
    # Migrations handle: information schema creation, pg_trgm extension,
    # all table DDL, constraints, and indexes.
    loop = asyncio.get_running_loop()
    await loop.run_in_executor(None, _run_alembic_upgrade)

    engine = create_async_engine(TEST_DATABASE_URL)

    # Seed a test API key so require_api_key DB lookup succeeds for all
    # tests that send X-API-Key: test-secret-key. It is ``admin``, so it reaches
    # every route; tests/api/test_key_scopes.py mints the narrower ones (#381).
    async with engine.begin() as conn:
        user_id = str(ULID())
        key_id = str(ULID())
        await conn.execute(
            text(
                "INSERT INTO information.app_users"
                " (id, external_id, email, created_at, updated_at)"
                " VALUES (:id, :ext_id, :email, now(), now())"
            ),
            {"id": user_id, "ext_id": "test-api-user", "email": "api-test@system.internal"},
        )
        await conn.execute(
            text(
                "INSERT INTO information.api_keys"
                " (id, user_id, label, key_prefix, key_hash, scope, created_at)"
                " VALUES (:id, :user_id, :label, :key_prefix, :key_hash, 'admin', now())"
            ),
            {
                "id": key_id,
                "user_id": user_id,
                "label": "Test key (seeded by conftest)",
                "key_prefix": _TEST_API_KEY_RAW[:8],
                "key_hash": _TEST_API_KEY_HASH,
            },
        )

    yield engine

    async with engine.begin() as conn:
        # The Watcher test conftest may have created ``public.watches`` with
        # an FK to ``information.info_items``; ``DROP SCHEMA ... CASCADE``
        # drops the FK constraint along with the InfoItem tables.
        await conn.execute(text("DROP SCHEMA IF EXISTS information CASCADE"))
    await engine.dispose()


@pytest.fixture
async def session(test_engine) -> AsyncGenerator[AsyncSession]:
    # Use a nested (SAVEPOINT) transaction so that handler-level commits are
    # contained and the whole test rolls back on teardown.
    async with test_engine.connect() as conn:
        await conn.begin()
        await conn.begin_nested()  # SAVEPOINT
        factory = async_sessionmaker(
            bind=conn, expire_on_commit=False, join_transaction_mode="create_savepoint"
        )
        async with factory() as s:
            yield s
        await conn.rollback()


@pytest.fixture
async def client(test_engine, session) -> AsyncGenerator[AsyncClient]:
    async def _override_session():
        yield session

    app.dependency_overrides[get_db_session] = _override_session
    # Run the FastAPI lifespan so app.state.fetch_driver is populated for tool
    # routes whose dependency injects it (even when the route itself short-
    # circuits before fetching — FastAPI resolves the dep before the handler).
    async with app.router.lifespan_context(app):
        transport = ASGITransport(app=app)
        async with AsyncClient(transport=transport, base_url="http://test") as c:
            yield c
    app.dependency_overrides.clear()


@pytest.fixture
async def committed_rows(test_engine) -> AsyncGenerator[list]:
    """Track rows a test really COMMITs, and delete them on teardown.

    Nearly every test runs inside the SAVEPOINT-scoped ``session`` fixture and
    rolls back automatically. A few can't — row-lock behaviour is only
    observable across independent connections, which means real commits. Those
    rows are visible to every other test in the run, and several assert exact
    page sizes over global listings (see tests/api/test_rep_specs.py pagination
    tests), so a leak surfaces as a confusing failure in an unrelated module.

    Usage: append ``(Model, primary_key)`` pairs as you commit them. Deletion is
    LIFO so children go before parents.
    """
    tracked: list = []
    yield tracked

    if not tracked:
        return
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        for model, pk in reversed(tracked):
            obj = await s.get(model, pk)
            if obj is not None:
                await s.delete(obj)
        await s.commit()
