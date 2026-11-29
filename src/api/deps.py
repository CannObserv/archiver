"""FastAPI dependencies for the Archiver service."""

import hashlib
from collections.abc import AsyncGenerator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from co_core_aio.fetch import AsyncFetchDriver
from fastapi import Depends, Request
from fastapi.security import APIKeyHeader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from ulid import ULID

from src.api.errors import raise_envelope
from src.api.scopes import SCOPE_EXTENSION
from src.core.database import get_session_factory
from src.core.key_scope import STRICTEST_KEY_SCOPE, KeyScope, scope_allows
from src.core.models import ApiKey
from src.core.notifier.client import Notifier
from src.core.power_map import PowerMapClient

if TYPE_CHECKING:
    from redis.asyncio import Redis as RedisAsync


async def get_db_session() -> AsyncGenerator[AsyncSession]:
    async with get_session_factory()() as session:
        yield session


async def get_db_session_factory() -> async_sessionmaker[AsyncSession]:
    """The session factory itself, for code that opens its own transactions.

    DLQ reprocess (archiver#238) runs a consumer's handler, which commits in
    sessions it opens, exactly as the consumer loop does - a request-scoped
    ``get_db_session`` would not match that contract.
    """
    return get_session_factory()


async def get_redis_client(request: Request) -> "RedisAsync | None":
    """Return the lifespan-scoped Redis client, or None when not configured."""
    return getattr(request.app.state, "redis_client", None)


async def get_fetch_driver(request: Request) -> AsyncFetchDriver:
    """Provide the lifespan-scoped ``AsyncFetchDriver`` for tool routes.

    The driver is constructed once at app startup (see ``main.lifespan``) so
    its ``httpx.AsyncClient`` connection pool is shared across requests and
    closed cleanly on shutdown.

    Tests override this dependency with a no-arg callable, e.g.
    ``app.dependency_overrides[get_fetch_driver] = lambda: stub``. FastAPI
    invokes the override directly without re-resolving sub-deps, so the
    ``request: Request`` parameter is intentionally absent from the override
    signature — that's expected, not a mistake.
    """
    return request.app.state.fetch_driver


async def get_power_map(request: Request) -> PowerMapClient | None:
    """The lifespan-scoped Power Map client, or ``None`` when not configured (archiver#304).

    Tests override it with a fake (``tests/core/power_map/fake.py``) or
    ``lambda: None``; CI never calls live Power Map.
    """
    return getattr(request.app.state, "power_map", None)


async def get_notifier(request: Request) -> Notifier | None:
    """The lifespan-scoped Notifier client, or ``None`` when dormant (archiver#368).

    Tests override it with a fake (``tests/core/notifier/fake.py``) or
    ``lambda: None``; CI never calls live Notifier.
    """
    return getattr(request.app.state, "notifier", None)


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


@dataclass(frozen=True)
class ApiPrincipal:
    """The key that called (archiver#381), as ``require_api_key`` found it.

    A route that needs its caller declares ``Depends(get_api_principal)``, which
    reads what the router's check left on ``request.state``: still one lookup
    per request, and still one check, since a route-level ``require_api_key``
    fails the census (``tests/api/test_key_scopes.py``).
    """

    key_id: ULID
    user_id: ULID
    scope: KeyScope
    """One of the three: ``ck_api_keys_scope`` holds the stored value to them."""


async def resolve_api_key(raw_key: str | None, session: AsyncSession) -> ApiKey:
    """Look up ``raw_key`` by SHA-256 hash against ``information.api_keys``.

    Raises 403 when the header is absent and 401 when no matching key is found.
    Updates ``last_used_at`` on the matched row.

    **The write commits here, so every route body starts with no transaction
    open (#521).** This resolves before every ``/api/v1`` route, through the
    router's dependencies, on the request's own session. A flushed, uncommitted
    ``UPDATE`` held the key's row lock and ``ROW EXCLUSIVE`` on ``api_keys`` for
    the whole request: across every Power Map, fetch and broker wait, with a
    second request on the same key queued behind it. And a route that never
    committed rolled the write back at session close, so ``last_used_at`` never
    moved on a read. It is a commit, never a rollback: the factory's
    ``expire_on_commit=False`` keeps loaded attributes. A route that reads and
    then waits ends its read the same way. No other dependency takes the
    session. Pinned by ``tests/api/test_transaction_scope.py``.
    """
    if raw_key is None:
        raise_envelope(403, "auth", "Not authenticated")
    result = await session.execute(
        select(ApiKey).where(ApiKey.key_hash == hashlib.sha256(raw_key.encode()).hexdigest())
    )
    api_key = result.scalar_one_or_none()
    if api_key is None:
        raise_envelope(401, "auth", "Invalid API key")
    api_key.last_used_at = datetime.now(UTC)
    await session.commit()  # end the write before the route body waits (#521)
    return api_key


def _required_scope(request: Request) -> str:
    """The matched route's declared scope (``src/api/scopes.py``), else ``admin``."""
    route = request.scope.get("route")
    extra = getattr(route, "openapi_extra", None) or {}
    return extra.get(SCOPE_EXTENSION, STRICTEST_KEY_SCOPE)


async def require_api_key(
    request: Request,
    raw_key: str | None = Depends(api_key_header),
    session: AsyncSession = Depends(get_db_session),
) -> ApiPrincipal:
    """The ``/api/v1`` router's one key check: who called, and may they (archiver#381).

    ``resolve_api_key`` authenticates and stamps ``last_used_at``, committed, so
    a refused call still counts as a use: the key was presented and is live.
    Then the key's scope is compared, in memory, with the route's declared one.
    A route that declares none needs ``admin``. Too narrow a scope is a 403
    ``auth`` whose ``data`` names both, which is how a caller tells it from a
    missing key's bare 403.
    """
    api_key = await resolve_api_key(raw_key, session)
    required = _required_scope(request)
    if not scope_allows(api_key.scope, required):
        raise_envelope(
            403,
            "auth",
            f"API key scope {api_key.scope!r} does not allow this route; it needs {required!r}",
            data={"required_scope": required, "key_scope": api_key.scope},
        )
    principal = ApiPrincipal(key_id=api_key.id, user_id=api_key.user_id, scope=api_key.scope)
    request.state.api_principal = principal
    return principal


async def get_api_principal(request: Request) -> ApiPrincipal:
    """The caller ``require_api_key`` resolved for this request.

    Only under a router whose dependencies include ``require_api_key``, which
    FastAPI resolves first. Anywhere else there is no caller, and asking for one
    is a programming error, not a request to refuse.
    """
    principal = getattr(request.state, "api_principal", None)
    if principal is None:
        raise RuntimeError("get_api_principal used on a route without require_api_key")
    return principal
