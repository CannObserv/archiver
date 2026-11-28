"""ApiKey.scope (archiver#381): NOT NULL, defaulted to ``read``, held to three values."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from ulid import ULID

from src.core.key_scope import KEY_SCOPES
from src.core.models import ApiKey, AppUser


async def _user(session) -> AppUser:
    user = AppUser(external_id=f"scope-{ULID()}", email="scope@example.com")
    session.add(user)
    await session.flush()
    return user


@pytest.mark.asyncio
async def test_a_new_key_defaults_to_read(session):
    user = await _user(session)
    key = ApiKey(user_id=user.id, label="k", key_prefix="co_aaaaa", key_hash=str(ULID()))
    session.add(key)
    await session.flush()
    await session.refresh(key)

    assert key.scope == "read"


@pytest.mark.asyncio
async def test_an_insert_that_omits_scope_gets_read(session):
    """The previous release inserts without the column (expand-only, archiver#330 D3)."""
    user = await _user(session)
    await session.execute(
        text(
            "INSERT INTO information.api_keys (id, user_id, label, key_prefix, key_hash)"
            " VALUES (:id, :uid, 'old', 'co_bbbbb', :h)"
        ),
        {"id": str(ULID()), "uid": str(user.id), "h": str(ULID())},
    )
    scope = await session.scalar(
        text("SELECT scope FROM information.api_keys WHERE label = 'old' AND user_id = :uid"),
        {"uid": str(user.id)},
    )
    assert scope == "read"


@pytest.mark.asyncio
async def test_a_scope_outside_the_three_is_refused(session):
    user = await _user(session)
    session.add(
        ApiKey(
            user_id=user.id,
            label="k",
            key_prefix="co_ccccc",
            key_hash=str(ULID()),
            scope="root",
        )
    )
    with pytest.raises(IntegrityError, match="ck_api_keys_scope"):
        await session.flush()


def test_the_check_names_exactly_the_three_scopes():
    """The model's CHECK, and so the migration's, against ``KEY_SCOPES``."""
    (check,) = [
        c for c in ApiKey.__table__.constraints if getattr(c, "name", None) == "ck_api_keys_scope"
    ]
    quoted = ", ".join(f"'{s}'" for s in KEY_SCOPES)
    assert str(check.sqltext) == f"scope IN ({quoted})"
