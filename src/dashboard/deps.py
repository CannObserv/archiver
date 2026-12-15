"""Dashboard-specific FastAPI dependencies."""

import hashlib
import secrets
from datetime import UTC, datetime
from urllib.parse import quote, urlsplit

from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.datastructures import URL, Headers

from src.api.deps import get_db_session
from src.api.errors import raise_envelope
from src.core.logging import get_logger
from src.core.models import AppUser

logger = get_logger(__name__)

_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS", "TRACE"})
_DEFAULT_PORTS = {"http": 80, "https": 443}
_REFUSED_MESSAGE = (
    "This change was refused because it did not come from a dashboard page at this "
    "same origin (address and port). Nothing was changed. Reload the page and try again."
)

Origin = tuple[str, str, int]


def _origin(scheme: str, netloc: str) -> Origin | None:
    """``(scheme, host, port)`` with the default port filled in; ``None`` if unparseable."""
    try:
        parts = urlsplit(f"{scheme.strip().lower()}://{netloc.strip()}")
        port = parts.port
    except ValueError:
        return None
    if parts.scheme not in _DEFAULT_PORTS or not parts.hostname:
        return None
    return parts.scheme, parts.hostname, port or _DEFAULT_PORTS[parts.scheme]


def _parse_origin_header(value: str) -> Origin | None:
    """An ``Origin`` header as an origin; ``"null"`` and anything malformed is ``None``.

    A serialized origin is ``scheme://host[:port]`` and nothing else, so a path,
    userinfo, query or fragment marks a value no browser sent - refused rather
    than handed to ``urlsplit``, which would read our host out of
    ``https://x@<ours>``.
    """
    scheme, sep, netloc = value.strip().partition("://")
    if not sep or any(c in netloc for c in "/@?#"):
        return None
    return _origin(scheme, netloc)


def _our_origin(headers: Headers, url: URL) -> Origin | None:
    """The origin the browser asked for.

    The exe.dev proxy names it in ``X-Forwarded-Proto`` + ``X-Forwarded-Host``
    (port included, measured 2026-11-16 on #404), and uvicorn never applies the
    latter. Without them, the request's own URL - which starlette builds from
    ``Host``, or from ``scope["server"]`` when ``Host`` is invalid, never from
    the poisoned authority (#420's note).
    """
    forwarded_host = headers.get("x-forwarded-host")
    if forwarded_host:
        proto = headers.get("x-forwarded-proto") or url.scheme
        return _origin(proto.split(",")[0], forwarded_host.split(",")[0])
    return _origin(url.scheme, url.netloc)


def same_origin_refusal(method: str, headers: Headers, url: URL) -> str | None:
    """Why an unsafe request is not same-origin, or ``None`` when it may proceed (#404).

    Same-*origin* (scheme, host and port), never same-*site*: the proxy forwards
    every port of this VM under one registrable domain, so a page on any other
    port is ``same-site`` and the login cookie rides along with it.

    * Safe methods pass: no dashboard ``GET`` changes state beyond the login's
      own ``AppUser`` row.
    * ``Sec-Fetch-Site`` decides alone when present. The browser sets it, from
      the URL it requested, so nothing here has to reconstruct our origin.
      Only ``same-origin`` passes; ``none`` (typed or bookmarked) is refused.
    * Without it, ``Origin`` must equal ours (``"null"`` never does).
    * With neither, the request passes - curl, scripts and tests send neither,
      and no browser that carries the cookie omits both (operator decision,
      2026-11-16).
    """
    if method.upper() in _SAFE_METHODS:
        return None
    site = headers.get("sec-fetch-site")
    if site is not None:
        return None if site.strip().lower() == "same-origin" else f"sec-fetch-site={site}"
    origin = headers.get("origin")
    if origin is None:
        return None
    theirs = _parse_origin_header(origin)
    if theirs is None or theirs != _our_origin(headers, url):
        return "origin-mismatch"
    return None


async def require_same_origin(request: Request) -> None:
    """Refuse an unsafe dashboard request that is not same-origin: a 403 page, logged.

    Mounted on every dashboard router by ``register_dashboard``, so it resolves
    before each route's own dependencies - a refused request opens no session
    and reaches no auth upsert. Pinned by ``tests/dashboard/test_same_origin_guard.py``.
    """
    reason = same_origin_refusal(request.method, request.headers, request.url)
    if reason is None:
        return
    logger.warning(
        "Dashboard write refused: not same-origin",
        extra={
            "method": request.method,
            "path": request.url.path,
            "reason": reason,
            "sec_fetch_site": request.headers.get("sec-fetch-site"),
            "origin": request.headers.get("origin"),
            "forwarded_host": request.headers.get("x-forwarded-host"),
        },
    )
    raise_envelope(403, "auth", _REFUSED_MESSAGE)


_TOKEN_CTX_HEADER = "X-ExeDev-Token-Ctx"
_TOKEN_REFUSED_MESSAGE = (
    "This dashboard does not accept an exe.dev VM token. Tokens are for machine "
    "callers of the API; sign in with a browser to use the dashboard."
)


def _refuse_vm_token(request: Request) -> None:
    """Refuse a request the proxy authenticated by a ``ctx``-signed VM token (#665).

    The proxy gives a token caller the same identity pair a browser gets, so the
    token would otherwise hold every dashboard write. Presence decides, whatever
    the value; the value is not logged. A token minted without ``ctx`` carries no
    such header and cannot be told from a browser (docs/API_KEYS.md § Off-VM callers).
    """
    if _TOKEN_CTX_HEADER not in request.headers:
        return
    logger.warning(
        "Dashboard request refused: exe.dev VM token",
        extra={"method": request.method, "path": request.url.path},
    )
    raise_envelope(403, "auth", _TOKEN_REFUSED_MESSAGE)


class DashboardAuthRequired(Exception):
    """Raised when proxy auth headers are absent; triggers a login redirect."""

    def __init__(self, redirect_to: str) -> None:
        self.redirect_to = redirect_to


async def get_dashboard_user(
    request: Request,
    session: AsyncSession = Depends(get_db_session),
) -> AppUser:
    """Resolve the current operator from exe.dev proxy headers, writing only on change.

    Raises ``DashboardAuthRequired`` (307 redirect) when either header is
    absent.  Email is updated if it changed since the last login.

    **Reads take the read path.** The steady state - a known ``external_id``
    whose email has not moved - is one indexed SELECT and no write. The upsert
    below runs only on first sight or a genuine email change, because running
    it unconditionally cost more than the write (#180): ``ON CONFLICT DO
    UPDATE`` takes a row lock even when its ``WHERE`` skips the update, and
    this dependency resolves before the route body, so the lock was held for
    the whole request and an operator's concurrent partials queued on their
    own ``app_users`` row.

    The write commits here rather than riding the route's transaction.
    ``get_db_session`` does not commit and read-only routes do not either, so
    an identity established on a page view was inserted and then rolled back
    at session close - every visit re-inserting a row that never landed.

    The insert keeps ``ON CONFLICT (external_id) DO UPDATE`` so two concurrent
    first-logins cannot race the unique constraint (#177); the loser of the
    race gets the winner's row back from RETURNING.

    **Every route body starts with no transaction open (#405).** The read path
    commits too. Without that, the SELECT's transaction stayed open for the
    whole request, holding ``ACCESS SHARE`` on ``app_users`` across every
    Power Map, broker, fetch and Notifier wait in the route, which is long
    enough to fail a deploy migration's lock timeout. It is a commit, never a
    rollback: the factory's ``expire_on_commit=False`` keeps ``user``'s
    attributes loaded for the templates, where a rollback expires them and the
    next read raises ``MissingGreenlet``. A route that reads and then waits ends
    its own read the same way. No other dependency takes the session. These
    rules are pinned by ``tests/dashboard/test_transaction_scope.py``.

    **A VM-token caller is refused first** (403, ``_refuse_vm_token``, #665),
    before any read: every dashboard route resolves this dependency, pinned by
    ``tests/dashboard/test_vm_token_refusal.py``.
    """
    _refuse_vm_token(request)
    external_id = request.headers.get("X-ExeDev-UserID")
    email = request.headers.get("X-ExeDev-Email")
    if not external_id or not email:
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise DashboardAuthRequired(redirect_to=f"/__exe.dev/login?redirect={quote(target)}")

    result = await session.execute(select(AppUser).where(AppUser.external_id == external_id))
    user = result.scalar_one_or_none()
    if user is not None and user.email == email:
        await session.commit()  # end the read before the route body waits (#405)
        return user

    stmt = (
        pg_insert(AppUser)
        .values(external_id=external_id, email=email)
        .on_conflict_do_update(
            index_elements=[AppUser.external_id],
            set_={"email": email, "updated_at": datetime.now(UTC)},
        )
        .returning(AppUser)
    )
    orm_stmt = select(AppUser).from_statement(stmt).execution_options(populate_existing=True)
    user = (await session.execute(orm_stmt)).scalar_one()
    await session.commit()

    return user


def generate_api_key() -> tuple[str, str, str]:
    """Generate a new API key.

    Returns:
        (raw_key, key_prefix, key_hash) - raw_key is shown once to the user and
        never stored.  key_prefix is the first 8 chars for display. key_hash is
        SHA-256(raw_key) and is what gets persisted.
    """
    token = secrets.token_hex(16)  # 32 hex chars
    raw_key = f"co_{token}"
    key_prefix = raw_key[:8]
    key_hash = hashlib.sha256(raw_key.encode()).hexdigest()
    return raw_key, key_prefix, key_hash
