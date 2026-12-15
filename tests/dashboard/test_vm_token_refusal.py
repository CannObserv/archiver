"""The dashboard refuses an exe.dev VM-token caller (archiver#665, option 2).

A request the proxy authenticated by token carries the same ``X-ExeDev-UserID``
/ ``X-ExeDev-Email`` pair a browser does, so without this rule the token would
hold every dashboard write. A token minted with a signed ``ctx`` arrives with
``X-ExeDev-Token-Ctx``; ``get_dashboard_user`` refuses any request carrying it,
whatever its value, before the ``app_users`` read. The API ignores the header and
authorizes by ``X-API-Key`` as before.
"""

import logging

import pytest
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute
from sqlalchemy import select

from src.api.main import app
from src.core.models import ApiKey, AppUser
from src.dashboard.deps import generate_api_key, get_dashboard_user

_CTX = "X-ExeDev-Token-Ctx"
_PAIR = {"X-ExeDev-UserID": "ext-token", "X-ExeDev-Email": "token@example.com"}
_REFUSAL_LOG = "Dashboard request refused: exe.dev VM token"


@pytest.mark.asyncio
@pytest.mark.parametrize("ctx", ['{"caller":"co-cli"}', "{}"])
async def test_a_token_caller_is_refused_with_an_html_403(client, session, caplog, ctx):
    caplog.set_level(logging.WARNING)

    response = await client.get("/dashboard/", headers={**_PAIR, _CTX: ctx})

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert "token" in response.text.lower()
    [record] = [r for r in caplog.records if r.getMessage() == _REFUSAL_LOG]
    assert record.levelno == logging.WARNING
    assert record.path == "/dashboard/"
    assert record.method == "GET"
    assert ctx not in repr(record.__dict__)
    user = await session.scalar(select(AppUser).where(AppUser.external_id == "ext-token"))
    assert user is None


@pytest.mark.asyncio
async def test_a_token_caller_cannot_write(client):
    response = await client.post(
        "/dashboard/settings/api-keys",
        data={"label": "minted by a token"},
        headers={
            **_PAIR,
            _CTX: '{"caller":"co-cli"}',
            "origin": "http://test",
            "sec-fetch-site": "same-origin",
        },
    )

    assert response.status_code == 403


@pytest.mark.asyncio
async def test_without_the_header_the_pair_is_still_an_operator(client):
    response = await client.get("/dashboard/", headers=_PAIR)

    assert response.status_code == 200


@pytest.mark.asyncio
async def test_the_api_ignores_the_header_and_reads_the_key(client, session):
    user = AppUser(external_id="ext-token-api", email="api@example.com")
    session.add(user)
    await session.flush()
    raw_key, key_prefix, key_hash = generate_api_key()
    session.add(ApiKey(user_id=user.id, label="token", key_prefix=key_prefix, key_hash=key_hash))
    await session.flush()

    response = await client.get(
        "/api/v1/identifier-types",
        headers={**_PAIR, _CTX: '{"caller":"co-cli"}', "X-API-Key": raw_key},
    )

    assert response.status_code == 200


def _calls(dependant: Dependant) -> list:
    return [dependant.call, *(c for d in dependant.dependencies for c in _calls(d))]


def test_every_dashboard_route_resolves_the_identity_dependency():
    """The refusal sits in get_dashboard_user, so every dashboard route must reach it."""
    routes = [r for r in app.routes if isinstance(r, APIRoute) and r.path.startswith("/dashboard")]
    # Non-vacuity: 93 dashboard routes at #665 (2026-12-15).
    assert len(routes) >= 90, f"only {len(routes)} dashboard routes found - is the walk broken?"

    missing = [
        f"{sorted(r.methods)} {r.path}"
        for r in routes
        if get_dashboard_user not in _calls(r.dependant)
    ]

    assert missing == []
