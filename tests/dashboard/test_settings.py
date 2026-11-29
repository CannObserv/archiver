"""Tests for GET/POST/DELETE/PATCH /dashboard/settings/api-keys."""

import hashlib
from html.parser import HTMLParser

import pytest
from sqlalchemy import select

from src.core.models import ApiKey, AppUser
from src.dashboard.deps import generate_api_key
from tests.dashboard.conftest import read_flash

_HEADERS = {"X-ExeDev-UserID": "ext-settings", "X-ExeDev-Email": "settings@example.com"}
_URL = "/dashboard/settings/api-keys"


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_api_keys_no_auth_redirects(client):
    response = await client.get(_URL, follow_redirects=False)
    assert response.status_code == 307


@pytest.mark.asyncio
async def test_get_api_keys_empty_list_returns_200(client):
    response = await client.get(_URL, headers=_HEADERS)
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


@pytest.mark.asyncio
async def test_get_api_keys_lists_users_keys(client, session):
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    raw_key, key_prefix, key_hash = generate_api_key()
    api_key = ApiKey(
        user_id=user.id, label="My listed key", key_prefix=key_prefix, key_hash=key_hash
    )
    session.add(api_key)
    await session.flush()

    response = await client.get(_URL, headers=_HEADERS)
    assert response.status_code == 200
    assert "My listed key" in response.text
    assert key_prefix in response.text


# ---------------------------------------------------------------------------
# POST (create)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_post_create_key_no_auth_redirects(client):
    response = await client.post(_URL, data={"label": "x"}, follow_redirects=False)
    assert response.status_code == 307


@pytest.mark.asyncio
async def test_post_create_key_returns_200_with_raw_key(client, session):
    response = await client.post(
        _URL,
        data={"label": "New key"},
        headers=_HEADERS,
    )
    assert response.status_code == 200
    assert "co_" in response.text  # raw key in one-time reveal

    result = await session.execute(select(ApiKey).where(ApiKey.label == "New key"))
    api_key = result.scalar_one_or_none()
    assert api_key is not None


class _RevealedKey(HTMLParser):
    """The text of the ``<code>`` inside the one-time reveal region, and every
    attribute name the parser saw there (a stray one means broken quoting)."""

    def __init__(self) -> None:
        super().__init__()
        self._depth = 0
        self._in_code = False
        self.text = ""
        self.attr_names: list[str] = []

    def handle_starttag(self, tag, attrs):
        if self._depth or dict(attrs).get("aria-label") == "New API key":
            self._depth += 1
            self.attr_names += [name for name, _ in attrs]
        self._in_code = self._in_code or (self._depth > 0 and tag == "code")

    def handle_endtag(self, tag):
        if self._depth:
            self._depth -= 1
        if tag == "code":
            self._in_code = False

    def handle_data(self, data):
        if self._in_code:
            self.text += data


@pytest.mark.asyncio
async def test_post_create_key_shows_the_raw_key_as_text(client, session):
    """The reveal box shows the key itself, server-rendered, so copying never
    depends on quoting it into an Alpine expression. ``x-init="rawKey =
    {{ key | tojson }}"`` ended the attribute at the key's opening quote, and
    the box rendered empty from #37 until this fix."""
    response = await client.post(_URL, data={"label": "Shown key"}, headers=_HEADERS)
    assert response.status_code == 200
    stored = (await session.execute(select(ApiKey).where(ApiKey.label == "Shown key"))).scalar_one()

    reveal = _RevealedKey()
    reveal.feed(response.text)
    shown = reveal.text.strip()
    assert hashlib.sha256(shown.encode()).hexdigest() == stored.key_hash
    assert not [n for n in reveal.attr_names if n.startswith("co_")], reveal.attr_names


@pytest.mark.asyncio
async def test_post_create_key_empty_label_flashes_instead_of_422(client):
    """A refusal is a 200 with a flash, not a 4xx (#178, docs/STYLE.md).

    ``required`` on the input stops an *empty* submit, but a label of spaces
    passes it and lands here. As a 422 under `hx-boost` the whole submission was
    silent: htmx refused the swap, no key was created, and the button appeared
    dead. The key is still not created - the operator is now told.
    """
    response = await client.post(
        _URL,
        data={"label": "   "},
        headers=_HEADERS,
    )
    assert response.status_code == 200

    flash = read_flash(response)["showFlash"]
    assert flash["level"] == "error"
    assert "label" in flash["body"].lower()


@pytest.mark.asyncio
async def test_post_create_key_empty_label_creates_nothing(client, session):
    await client.post(_URL, data={"label": "   "}, headers=_HEADERS)

    result = await session.execute(select(ApiKey).where(ApiKey.label.in_(["", "   "])))
    assert result.scalars().all() == []


@pytest.mark.asyncio
async def test_patch_empty_label_flashes_and_keeps_the_old_label(client, session):
    """The rename target is one table row, so the refusal re-renders that row.

    Returning the row unchanged at 200 is what makes the swap happen at all: a
    422 here left the row exactly as it was with nothing said, which is
    indistinguishable from a rename that worked.
    """
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, key_prefix, key_hash = generate_api_key()
    api_key = ApiKey(user_id=user.id, label="Keep me", key_prefix=key_prefix, key_hash=key_hash)
    session.add(api_key)
    await session.flush()

    response = await client.patch(
        f"{_URL}/{str(api_key.id)}",
        data={"label": "  "},
        headers=_HEADERS,
    )
    assert response.status_code == 200
    assert "Keep me" in response.text
    assert read_flash(response)["showFlash"]["level"] == "error"

    await session.refresh(api_key)
    assert api_key.label == "Keep me"


# ---------------------------------------------------------------------------
# DELETE
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_delete_key_removes_it(client, session):
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, key_prefix, key_hash = generate_api_key()
    api_key = ApiKey(user_id=user.id, label="To delete", key_prefix=key_prefix, key_hash=key_hash)
    session.add(api_key)
    await session.flush()
    key_id = str(api_key.id)

    response = await client.delete(f"{_URL}/{key_id}", headers=_HEADERS)
    assert response.status_code == 200

    # Re-query to confirm the row is gone (deleted instance can't be refreshed).
    result = await session.execute(
        select(ApiKey).where(ApiKey.id == api_key.id).execution_options(populate_existing=True)
    )
    assert result.scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_delete_other_users_key_returns_404(client, session):
    other = AppUser(external_id="ext-other", email="other@example.com")
    session.add(other)
    await session.flush()
    _, key_prefix, key_hash = generate_api_key()
    api_key = ApiKey(
        user_id=other.id, label="Other's key", key_prefix=key_prefix, key_hash=key_hash
    )
    session.add(api_key)
    await session.flush()

    # Request as _HEADERS user (different user)
    response = await client.delete(f"{_URL}/{str(api_key.id)}", headers=_HEADERS)
    assert response.status_code == 404
    assert "text/html" in response.headers["content-type"]


# ---------------------------------------------------------------------------
# PATCH (rename)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_patch_renames_label(client, session):
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, key_prefix, key_hash = generate_api_key()
    api_key = ApiKey(user_id=user.id, label="Old label", key_prefix=key_prefix, key_hash=key_hash)
    session.add(api_key)
    await session.flush()

    response = await client.patch(
        f"{_URL}/{str(api_key.id)}",
        data={"label": "New label"},
        headers=_HEADERS,
    )
    assert response.status_code == 200
    assert "New label" in response.text

    await session.refresh(api_key)
    assert api_key.label == "New label"


@pytest.mark.asyncio
async def test_patch_other_users_key_returns_404(client, session):
    other = AppUser(external_id="ext-other", email="other@example.com")
    session.add(other)
    await session.flush()
    _, key_prefix, key_hash = generate_api_key()
    api_key = ApiKey(
        user_id=other.id, label="Other's key", key_prefix=key_prefix, key_hash=key_hash
    )
    session.add(api_key)
    await session.flush()

    response = await client.patch(
        f"{_URL}/{str(api_key.id)}",
        data={"label": "Hijacked"},
        headers=_HEADERS,
    )
    assert response.status_code == 404
    assert "text/html" in response.headers["content-type"]


# ---------------------------------------------------------------------------
# Issue #37 - UX improvements
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_get_keys_header_has_add_key_button(client):
    """Header shows toggle button; create form is not always open."""
    response = await client.get(_URL, headers=_HEADERS)
    assert response.status_code == 200
    assert "Add key" in response.text
    # The form is inside a toggleable container driven by apiKeyCreate
    assert 'x-data="apiKeyCreate"' in response.text


@pytest.mark.asyncio
async def test_thead_label_column_before_prefix(client, session):
    """Column order is Label, Prefix, Scope, Last Used, Actions."""
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, prefix, key_hash = generate_api_key()
    session.add(ApiKey(user_id=user.id, label="Order test", key_prefix=prefix, key_hash=key_hash))
    await session.flush()

    response = await client.get(_URL, headers=_HEADERS)
    thead = response.text[response.text.index("<thead>") : response.text.index("</thead>")]
    assert thead.index("Label") < thead.index("Prefix")


@pytest.mark.asyncio
async def test_row_uses_api_key_row_component(client, session):
    """Each key row uses the apiKeyRow Alpine component (starts in view mode)."""
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, prefix, key_hash = generate_api_key()
    session.add(
        ApiKey(user_id=user.id, label="Row component test", key_prefix=prefix, key_hash=key_hash)
    )
    await session.flush()

    response = await client.get(_URL, headers=_HEADERS)
    assert 'x-data="apiKeyRow"' in response.text
    # Cancel resets the label input to its server-rendered value via this x-ref
    # (cancelEdit reads $refs.labelInput.defaultValue, issue #100 CR 1).
    assert 'x-ref="labelInput"' in response.text
    assert '@click="cancelEdit()"' in response.text


@pytest.mark.asyncio
async def test_reveal_copy_button_is_secondary_not_ghost(client):
    """Copy button in the new-key reveal uses btn--secondary (visible on light bg)."""
    response = await client.post(_URL, data={"label": "Copy style test"}, headers=_HEADERS)
    assert response.status_code == 200
    # Locate the reveal alert block and check button class within it
    start = response.text.index("alert--success")
    snippet = response.text[start : start + 600]
    assert "btn--secondary" in snippet
    assert "btn--ghost" not in snippet


# ---------------------------------------------------------------------------
# Issue #381 - a key's scope: chosen at minting, shown in the list, never edited
# ---------------------------------------------------------------------------


class _ScopeSelect(HTMLParser):
    """The create form's ``<select name="scope">``: its options, and which is selected."""

    def __init__(self) -> None:
        super().__init__()
        self.inside = False
        self.options: list[str] = []
        self.selected: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "select" and a.get("name") == "scope":
            self.inside = True
        elif tag == "option" and self.inside:
            self.options.append(a["value"])
            if "selected" in a:
                self.selected.append(a["value"])

    def handle_endtag(self, tag):
        if tag == "select":
            self.inside = False


@pytest.mark.asyncio
async def test_the_create_form_offers_the_three_scopes_with_read_preselected(client):
    response = await client.get(_URL, headers=_HEADERS)
    select_ = _ScopeSelect()
    select_.feed(response.text)

    assert select_.options == ["read", "create", "admin"]
    assert select_.selected == ["read"]


@pytest.mark.asyncio
@pytest.mark.parametrize("scope", ["read", "create", "admin"])
async def test_post_create_key_stores_the_chosen_scope(client, session, scope):
    label = f"Scoped {scope}"
    response = await client.post(_URL, data={"label": label, "scope": scope}, headers=_HEADERS)
    assert response.status_code == 200

    stored = await session.scalar(select(ApiKey).where(ApiKey.label == label))
    assert stored.scope == scope


@pytest.mark.asyncio
async def test_post_create_key_without_a_scope_mints_read(client, session):
    await client.post(_URL, data={"label": "No scope named"}, headers=_HEADERS)

    stored = await session.scalar(select(ApiKey).where(ApiKey.label == "No scope named"))
    assert stored.scope == "read"


@pytest.mark.asyncio
async def test_post_create_key_with_an_unknown_scope_flashes_and_creates_nothing(client, session):
    """A refusal is a 200 with a flash, never a 4xx (#178, docs/STYLE.md)."""
    response = await client.post(
        _URL, data={"label": "Bad scope", "scope": "root"}, headers=_HEADERS
    )
    assert response.status_code == 200
    flash = read_flash(response)["showFlash"]
    assert flash["level"] == "error"
    assert "scope" in flash["body"].lower()

    assert await session.scalar(select(ApiKey).where(ApiKey.label == "Bad scope")) is None


@pytest.mark.asyncio
async def test_the_list_shows_each_keys_scope_after_its_prefix(client, session):
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, prefix, key_hash = generate_api_key()
    session.add(
        ApiKey(
            user_id=user.id,
            label="Listed scope",
            key_prefix=prefix,
            key_hash=key_hash,
            scope="create",
        )
    )
    await session.flush()

    response = await client.get(_URL, headers=_HEADERS)
    thead = response.text[response.text.index("<thead>") : response.text.index("</thead>")]
    assert thead.index("Prefix") < thead.index("Scope") < thead.index("Last used")
    row = response.text[response.text.index("Listed scope") :]
    row = row[: row.index("</tr>")]
    assert '<span class="badge badge--info">create</span>' in row


@pytest.mark.asyncio
async def test_patch_renames_but_never_changes_the_scope(client, session):
    """The scope is fixed at minting: a different scope is a new key (#381 D2)."""
    user = AppUser(external_id="ext-settings", email="settings@example.com")
    session.add(user)
    await session.flush()
    _, prefix, key_hash = generate_api_key()
    api_key = ApiKey(user_id=user.id, label="Fixed", key_prefix=prefix, key_hash=key_hash)
    session.add(api_key)
    await session.flush()

    response = await client.patch(
        f"{_URL}/{api_key.id}", data={"label": "Renamed", "scope": "admin"}, headers=_HEADERS
    )
    assert response.status_code == 200

    await session.refresh(api_key)
    assert (api_key.label, api_key.scope) == ("Renamed", "read")
