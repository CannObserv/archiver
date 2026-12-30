"""API key scopes on ``/api/v1`` (archiver#381): ``read`` < ``create`` < ``admin``.

Four layers:

1. **The census.** Every ``/api/v1`` route declares exactly one scope, as
   ``openapi_extra["x-api-key-scope"]``, and none carries a ``require_api_key``
   of its own beside the router's. A second test pins the whole table, so a
   route that moves scope is a visible diff (the table is ``docs/API_KEYS.md``'s).
2. **Enforcement.** A key below the route's scope is a 403 ``auth`` whose
   ``data`` names both scopes. A missing key keeps its bare 403 and an unknown
   key its 401, so a caller can tell the three apart.
3. **The default.** A route with no declaration needs ``admin``.
4. **The principal.** A route that asks ``get_api_principal`` for its caller
   gets it from the same lookup: one ``SELECT`` per request.
"""

import hashlib

import pytest
from fastapi import APIRouter, Depends, FastAPI
from fastapi.routing import APIRoute
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select
from ulid import ULID

from src.api.deps import ApiPrincipal, get_api_principal, get_db_session, require_api_key
from src.api.main import app
from src.api.scopes import SCOPE_EXTENSION, requires
from src.core.key_scope import KEY_SCOPES
from src.core.models import ApiKey, AppUser

ADMIN_HEADERS = {"X-API-Key": "test-secret-key"}  # conftest's seeded key is admin

# --- 1. the census ---------------------------------------------------------

READ = "read"
CREATE = "create"
ADMIN = "admin"

_I = "/api/v1/info-items/{info_item_id}"
_S = "/api/v1/info-sources/{info_source_id}"
_N = "/api/v1/notification-subscriptions"
_T = "/api/v1/tools"

EXPECTED_SCOPES: dict[tuple[str, str], str] = {
    # domains
    ("GET", "/api/v1/domains"): READ,
    ("GET", "/api/v1/domains/{name}"): READ,
    ("PATCH", "/api/v1/domains/{name}"): CREATE,
    ("DELETE", "/api/v1/domains/{name}"): ADMIN,
    ("POST", "/api/v1/domains/{name}/archive"): CREATE,
    ("POST", "/api/v1/domains/{name}/restore"): CREATE,
    # info-items
    ("POST", "/api/v1/info-items"): CREATE,
    ("GET", "/api/v1/info-items"): READ,
    ("GET", _I): READ,
    ("DELETE", _I): ADMIN,
    ("POST", f"{_I}/info-sources"): CREATE,
    ("DELETE", f"{_I}/info-sources/{{info_source_id}}"): CREATE,
    ("PUT", f"{_I}/primary-source"): CREATE,
    ("POST", f"{_I}/rep-spec-assignments"): CREATE,
    ("DELETE", f"{_I}/rep-spec-assignments/{{assignment_id}}"): CREATE,
    ("PATCH", f"{_I}/rep-spec-assignments/{{assignment_id}}"): CREATE,
    # a copy of the current version (archiver#748): asking is create, reading back is read
    ("POST", f"{_I}/rep-spec-assignments/{{assignment_id}}/replicate"): CREATE,
    ("GET", f"{_I}/rep-spec-assignments/{{assignment_id}}"): READ,
    ("PUT", f"{_I}/watch-spec"): CREATE,
    ("PUT", f"{_I}/watch-active"): CREATE,
    ("PUT", f"{_I}/tags"): CREATE,
    ("POST", f"{_I}/archive"): CREATE,
    ("POST", f"{_I}/restore"): CREATE,
    ("PUT", f"{_I}/rep-fields"): CREATE,
    ("PUT", f"{_I}/org"): CREATE,
    ("POST", f"{_I}/identifiers"): CREATE,
    ("DELETE", f"{_I}/identifiers/{{identifier_id}}"): CREATE,
    # media preservation (archiver#662): asking is create, reading back is read
    ("POST", f"{_I}/media-preservations"): CREATE,
    ("GET", f"{_I}/media-preservations/{{preservation_id}}"): READ,
    # retrievals (archiver#714): asking is create, reading back is read
    ("POST", f"{_I}/retrievals"): CREATE,
    ("GET", f"{_I}/retrievals"): READ,
    ("GET", f"{_I}/retrievals/{{retrieval_id}}"): READ,
    # processing requests (archiver#662): asking is create, reading back is read
    ("POST", "/api/v1/processing-requests"): CREATE,
    ("GET", "/api/v1/processing-requests/{request_id}"): READ,
    # identifier types: reading the catalog is read, growing it is admin (archiver#661)
    ("GET", "/api/v1/identifier-types"): READ,
    ("POST", "/api/v1/identifier-types"): ADMIN,
    # temporal profiles
    ("GET", f"{_I}/temporal-profile"): READ,
    ("PUT", f"{_I}/temporal-profile"): CREATE,
    ("DELETE", f"{_I}/temporal-profile"): CREATE,
    # info-sources
    ("POST", "/api/v1/info-sources"): CREATE,
    ("GET", "/api/v1/info-sources"): READ,
    ("GET", _S): READ,
    ("PATCH", f"{_S}/source-specs"): CREATE,
    ("PATCH", f"{_S}/capture-policy"): CREATE,
    ("PATCH", f"{_S}/render"): CREATE,
    ("GET", f"{_S}/fetch-discontinuities"): READ,
    ("GET", f"{_S}/revisions"): READ,
    # notification subscriptions
    ("GET", _N): READ,
    ("POST", _N): CREATE,
    ("GET", f"{_N}/{{subscription_id}}"): READ,
    ("PATCH", f"{_N}/{{subscription_id}}"): CREATE,
    ("DELETE", f"{_N}/{{subscription_id}}"): CREATE,
    # rep-specs
    ("POST", "/api/v1/rep-specs"): CREATE,
    ("GET", "/api/v1/rep-specs"): READ,
    ("GET", "/api/v1/rep-specs/{rep_spec_id}"): READ,
    ("PATCH", "/api/v1/rep-specs/{rep_spec_id}"): CREATE,
    # source revisions
    ("POST", "/api/v1/source-revisions"): CREATE,
    ("GET", "/api/v1/source-revisions/{source_revision_id}"): READ,
    ("PATCH", "/api/v1/source-revisions/{source_revision_id}"): CREATE,
    # tools: pure (store nothing, call nothing)
    ("POST", f"{_T}/validate-source-spec"): READ,
    ("POST", f"{_T}/validate-rep-spec"): READ,
    ("POST", f"{_T}/validate-rep-fields"): READ,
    ("POST", f"{_T}/validate-watch-spec"): READ,
    ("POST", f"{_T}/resolve-rep-fields"): READ,
    ("GET", f"{_T}/find-info-items"): READ,
    # tools: fetch any URL the caller names
    ("POST", f"{_T}/fetch-and-render"): CREATE,
    ("POST", f"{_T}/preview-extraction"): CREATE,
    ("POST", f"{_T}/propose-selectors"): CREATE,
    # tools: the bus
    ("POST", f"{_T}/republish-registry-announcements"): ADMIN,
    ("GET", f"{_T}/dead-letters/{{dlq}}"): ADMIN,
    ("POST", f"{_T}/dead-letters/{{dlq}}/discard"): ADMIN,
    ("POST", f"{_T}/dead-letters/{{dlq}}/reprocess"): ADMIN,
    ("GET", f"{_T}/outbox/dead-lettered"): ADMIN,
    ("POST", f"{_T}/outbox/dead-lettered/discard"): ADMIN,
    ("POST", f"{_T}/outbox/dead-lettered/rearm"): ADMIN,
}


def _v1_routes() -> list[APIRoute]:
    return [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/api/v1")]


def _declared(route: APIRoute) -> str | None:
    return (route.openapi_extra or {}).get(SCOPE_EXTENSION)


def test_every_v1_route_declares_exactly_one_known_scope():
    routes = _v1_routes()
    # Non-vacuity: a walk that finds no routes is broken, not passing.
    assert len(routes) >= 58, f"only {len(routes)} /api/v1 routes found - is the walk broken?"

    undeclared = sorted(f"{sorted(r.methods)} {r.path}" for r in routes if _declared(r) is None)
    assert not undeclared, "no x-api-key-scope (so it needs admin):\n  " + "\n  ".join(undeclared)

    unknown = sorted(
        f"{r.path}: {_declared(r)!r}" for r in routes if _declared(r) not in KEY_SCOPES
    )
    assert not unknown, "a scope outside read/create/admin:\n  " + "\n  ".join(unknown)


def test_no_v1_route_carries_a_key_check_of_its_own():
    """The router's ``require_api_key`` is the one check; a second copy, in the
    decorator or as a parameter, is a second place a scope could be decided. A
    route that needs its caller asks ``get_api_principal``."""
    doubled = sorted(
        r.path
        for r in _v1_routes()
        if sum(d.call is require_api_key for d in r.dependant.dependencies) != 1
    )
    assert not doubled, "require_api_key declared more than once:\n  " + "\n  ".join(doubled)


def test_the_scope_table_is_exactly_the_approved_one():
    actual = {
        (method, r.path): _declared(r)
        for r in _v1_routes()
        for method in r.methods
        if method not in ("HEAD", "OPTIONS")
    }
    assert actual == EXPECTED_SCOPES


def test_the_scope_is_published_on_every_operation_in_the_openapi():
    """#3's MCP server reads a route's scope off ``/openapi.json``."""
    spec = app.openapi()
    published = {
        (method.upper(), path): op.get(SCOPE_EXTENSION)
        for path, ops in spec["paths"].items()
        if path.startswith("/api/v1")
        for method, op in ops.items()
    }
    assert published == EXPECTED_SCOPES


def test_requires_refuses_a_scope_outside_the_three():
    with pytest.raises(ValueError, match="root"):
        requires("root")  # type: ignore[arg-type]


# --- 2. enforcement --------------------------------------------------------


async def _mint(session, scope: str) -> dict[str, str]:
    """A committed-to-the-savepoint key of ``scope``; its headers."""
    raw = f"co_{ULID()}"
    user = AppUser(external_id=f"scope-test-{ULID()}", email="scope-test@example.com")
    session.add(user)
    await session.flush()
    session.add(
        ApiKey(
            user_id=user.id,
            label=f"{scope} key",
            key_prefix=raw[:8],
            key_hash=hashlib.sha256(raw.encode()).hexdigest(),
            scope=scope,
        )
    )
    await session.flush()
    return {"X-API-Key": raw}


_FETCH_501 = ("POST", f"{_T}/fetch-and-render", {"url": "https://example.com", "render": True})
_REPUBLISH = ("POST", f"{_T}/republish-registry-announcements", None)
_LIST = ("GET", "/api/v1/domains", None)
_VALIDATE = ("POST", f"{_T}/validate-watch-spec", {"document": {}})


@pytest.mark.parametrize(
    ("scope", "call", "status"),
    [
        (READ, _LIST, 200),
        (READ, _VALIDATE, 200),
        (READ, _FETCH_501, 403),
        (READ, _REPUBLISH, 403),
        (CREATE, _LIST, 200),
        (CREATE, _FETCH_501, 501),  # past the scope check; render=True stops before a fetch
        (CREATE, _REPUBLISH, 403),
        (ADMIN, _FETCH_501, 501),
        (ADMIN, _REPUBLISH, 409),  # past the scope check; no snapshot loop in tests
    ],
)
async def test_each_scope_reaches_its_class_and_no_higher(client, session, scope, call, status):
    method, url, body = call
    headers = await _mint(session, scope)
    before = getattr(app.state, "registry_snapshot_trigger", None)
    app.state.registry_snapshot_trigger = None  # the republish's 409: past the check
    try:
        r = await client.request(method, url, headers=headers, json=body)
    finally:
        app.state.registry_snapshot_trigger = before

    assert r.status_code == status, r.text


async def test_a_refusal_names_the_scope_needed_and_the_scope_held(client, session):
    headers = await _mint(session, READ)

    r = await client.post(f"{_T}/fetch-and-render", headers=headers, json=_FETCH_501[2])

    assert r.status_code == 403
    assert r.json()["detail"] == {
        "kind": "auth",
        "message": "API key scope 'read' does not allow this route; it needs 'create'",
        "errors": [],
        "data": {"required_scope": "create", "key_scope": "read"},
    }


async def test_a_missing_key_keeps_its_bare_403_and_an_unknown_key_its_401(client):
    missing = await client.get("/api/v1/domains")
    unknown = await client.get("/api/v1/domains", headers={"X-API-Key": "co_not_a_key"})

    assert missing.status_code == 403
    assert missing.json()["detail"] == {
        "kind": "auth",
        "message": "Not authenticated",
        "errors": [],
    }
    assert unknown.status_code == 401
    assert "data" not in unknown.json()["detail"]


async def test_a_refused_call_still_advances_last_used_at(client, session):
    """The key was presented and authenticated: "is anything still using it?" is
    what an operator asks before deleting one."""
    headers = await _mint(session, READ)
    key_hash = hashlib.sha256(headers["X-API-Key"].encode()).hexdigest()

    r = await client.post(f"{_T}/republish-registry-announcements", headers=headers)

    assert r.status_code == 403
    stamped = await session.scalar(select(ApiKey.last_used_at).where(ApiKey.key_hash == key_hash))
    assert stamped is not None


# --- 3. the default, and 4. the principal ----------------------------------


def _seeded_app(session) -> FastAPI:
    """An app with one undeclared route and one that asks for the caller."""
    seeded = FastAPI()
    router = APIRouter(prefix="/api/v1/seeded", dependencies=[Depends(require_api_key)])

    @router.get("/undeclared")
    async def _undeclared() -> dict:
        return {}

    @router.get("/whoami", openapi_extra=requires(READ))
    async def _whoami(principal: ApiPrincipal = Depends(get_api_principal)) -> dict:
        return {"scope": principal.scope, "key_id": str(principal.key_id)}

    seeded.include_router(router)

    async def _override():
        yield session

    seeded.dependency_overrides[get_db_session] = _override
    return seeded


async def test_a_route_with_no_declaration_needs_admin(session):
    read_headers = await _mint(session, READ)
    create_headers = await _mint(session, CREATE)
    async with AsyncClient(
        transport=ASGITransport(app=_seeded_app(session)), base_url="http://test"
    ) as c:
        as_read = await c.get("/api/v1/seeded/undeclared", headers=read_headers)
        as_create = await c.get("/api/v1/seeded/undeclared", headers=create_headers)
        as_admin = await c.get("/api/v1/seeded/undeclared", headers=ADMIN_HEADERS)

    assert as_read.status_code == 403
    assert as_read.json()["detail"]["data"] == {"required_scope": "admin", "key_scope": "read"}
    assert as_create.status_code == 403
    assert as_admin.status_code == 200


async def test_a_route_gets_the_caller_from_the_one_lookup(session):
    headers = await _mint(session, CREATE)
    key_id = await session.scalar(
        select(ApiKey.id).where(
            ApiKey.key_hash == hashlib.sha256(headers["X-API-Key"].encode()).hexdigest()
        )
    )
    lookups: list[str] = []

    def _count(conn, cursor, statement, *args) -> None:
        if "FROM information.api_keys" in statement and statement.lstrip().startswith("SELECT"):
            lookups.append(statement)

    sync_conn = (await session.connection()).sync_connection
    event.listen(sync_conn, "before_cursor_execute", _count)
    try:
        async with AsyncClient(
            transport=ASGITransport(app=_seeded_app(session)), base_url="http://test"
        ) as c:
            r = await c.get("/api/v1/seeded/whoami", headers=headers)
    finally:
        event.remove(sync_conn, "before_cursor_execute", _count)

    assert r.status_code == 200
    assert r.json() == {"scope": "create", "key_id": str(key_id)}
    assert len(lookups) == 1, lookups
