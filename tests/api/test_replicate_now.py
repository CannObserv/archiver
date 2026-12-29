"""Save an item's current version now, over the API (archiver#748).

``POST …/rep-spec-assignments/{id}/replicate`` asks for one copy: **202** when a command
was issued, **200** when this version's copy is stored or on its way, **422** with the
refusal's code. ``GET …/rep-spec-assignments/{id}`` follows it, and ``replicate_now`` on
the assign does both in one call. Contract: ``docs/REPLICATE_NOW.md``.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select
from ulid import ULID

from src.core.models import (
    ApiKey,
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.services import replication_issuance as ri

pytestmark = pytest.mark.asyncio

HEADERS = {"X-API-Key": "test-secret-key"}
T0 = datetime(2026, 11, 9, 12, 0, tzinfo=UTC)
DOCUMENT = {
    "provider": "gcs",
    "credentials_alias": "gcs-publication",
    "path_template": "rosters/{info_item.slug}/{source_revision.id}.html",
    "required_fields": ["info_item.slug"],
}
MEDIA = {**DOCUMENT, "purpose": "media", "path_template": "m/{info_item.slug}/{media.label}"}


async def _item(session, *, slug: str = "roster", captured: bool = True, source=None):
    """An item bound to a source, with one stored version unless ``captured`` is off."""
    item = InfoItem(name=f"Board {slug}", rep_fields={"info_item": {"slug": slug}})
    session.add(item)
    if source is None:
        source = InfoSource(url=f"https://a.example/{ULID()}", source_specs=[])
        session.add(source)
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    if captured:
        await _revision(session, source)
    await session.flush()
    return item, source


async def _revision(session, source, *, digit: str = "a", at=T0, **values) -> SourceRevision:
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + digit * 64,
        captured_at=at,
        content_cache_uri=values.pop("content_cache_uri", f"gs://temp/{digit * 64}.bin"),
        source_media_type="text/html",
        **values,
    )
    session.add(revision)
    await session.flush()
    return revision


async def _spec(session, document: dict | None = None) -> RepSpec:
    doc = document or DOCUMENT
    spec = RepSpec(provider=doc["provider"], name=f"s-{ULID()}", schema_version=1, document=doc)
    session.add(spec)
    await session.flush()
    return spec


async def _assigned(session, item, document: dict | None = None) -> InfoItemRepSpec:
    row = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=(await _spec(session, document)).rep_spec_id,
        activated_at=T0,
    )
    session.add(row)
    await session.flush()
    return row


def _url(item, assignment=None) -> str:
    base = f"/api/v1/info-items/{item.info_item_id}/rep-spec-assignments"
    return base if assignment is None else f"{base}/{assignment.id}"


async def _replicate(client, item, assignment, **kwargs):
    return await client.post(f"{_url(item, assignment)}/replicate", headers=HEADERS, **kwargs)


async def _read(client, item, assignment, **params):
    return await client.get(_url(item, assignment), headers=HEADERS, params=params)


async def _assign(client, item, spec, **body):
    return await client.post(
        _url(item), headers=HEADERS, json={"rep_spec_id": str(spec.rep_spec_id), **body}
    )


async def _commands(session) -> list[ReplicationCommand]:
    rows = await session.execute(select(ReplicationCommand).order_by(ReplicationCommand.command_id))
    return list(rows.scalars())


async def _sent(session) -> list[str]:
    rows = await session.execute(
        select(ChangesOutboxRow.payload).where(ChangesOutboxRow.topic == ri.CONTENT_REPLICATE_TOPIC)
    )
    return [payload["command_id"] for payload in rows.scalars()]


async def _stored(session, command_id: str, url: str = "https://pub.example/a.html") -> None:
    command = await session.get(ReplicationCommand, command_id)
    command.state, command.public_url, command.closed_at = "complete", url, datetime.now(UTC)
    await session.flush()


def _refusal(resp) -> tuple[int, str, str]:
    detail = resp.json()["detail"]
    [error] = detail["errors"]
    assert error["message"] == detail["message"]
    return resp.status_code, detail["kind"], error["code"]


# --- POST …/replicate: a new command ---


@pytest.mark.parametrize("body", [{}, {"json": {}}, {"json": {"refresh": False}}])
async def test_it_issues_a_command_for_the_version_already_stored(client, session, body):
    item, source = await _item(session)
    assignment = await _assigned(session, item)

    resp = await _replicate(client, item, assignment, **body)

    assert resp.status_code == 202, resp.text
    out = resp.json()
    [command] = await _commands(session)
    assert await _sent(session) == [command.command_id]
    assert out.pop("issued_at")
    assert datetime.fromisoformat(out.pop("captured_at")) == T0
    assert out == {
        "command_id": command.command_id,
        "state": "requested",
        "reason": None,
        "detail": None,
        "source_revision_id": str(command.source_revision_id),
        "destination": f"rosters/roster/{command.source_revision_id}.html",
        "public_url": None,
        "closed_at": None,
    }


async def test_the_command_names_the_key_and_its_owner(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)

    await _replicate(client, item, assignment)

    [command] = await _commands(session)
    key = await session.get(ApiKey, command.requested_by_key)
    assert key is not None
    assert (command.trigger, command.requested_by) == ("manual", key.user_id)


# --- POST …/replicate: an answer that writes nothing ---


async def test_a_repeat_returns_the_open_command(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)
    first = await _replicate(client, item, assignment)

    again = await _replicate(client, item, assignment)

    assert (first.status_code, again.status_code) == (202, 200)
    assert again.json() == first.json()
    assert len(await _sent(session)) == 1


async def test_a_version_already_copied_returns_its_copy(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)
    first = (await _replicate(client, item, assignment)).json()
    await _stored(session, first["command_id"])

    again = await _replicate(client, item, assignment)

    assert again.status_code == 200
    out = again.json()
    assert (out["command_id"], out["state"]) == (first["command_id"], "complete")
    assert out["public_url"] == "https://pub.example/a.html"
    assert out["closed_at"]
    assert len(await _commands(session)) == 1


async def test_refresh_copies_a_stored_version_again(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)
    first = (await _replicate(client, item, assignment)).json()
    await _stored(session, first["command_id"])

    again = await _replicate(client, item, assignment, json={"refresh": True})
    repeated = await _replicate(client, item, assignment, json={"refresh": True})

    assert again.status_code == 202
    assert again.json()["command_id"] != first["command_id"]
    assert (repeated.status_code, repeated.json()) == (200, again.json())


# --- POST …/replicate: refusals ---


async def _inactive(session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)
    assignment.deactivated_at = T0
    await session.flush()
    return item, assignment


async def _media(session):
    item, _ = await _item(session)
    return item, await _assigned(session, item, MEDIA)


async def _no_source(session):
    item, source = await _item(session)
    binding = await session.scalar(
        select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
    )
    binding.deactivated_at = T0
    await session.flush()
    return item, await _assigned(session, item)


async def _no_revision(session):
    item, _ = await _item(session, captured=False)
    return item, await _assigned(session, item)


@pytest.mark.parametrize(
    ("setup", "code"),
    [
        (_inactive, "not_active"),
        (_media, "media_assignment"),
        (_no_source, "no_active_source"),
        (_no_revision, "no_revision"),
    ],
)
async def test_a_refusal_with_nothing_to_copy_writes_nothing(client, session, setup, code):
    item, assignment = await setup(session)

    resp = await _replicate(client, item, assignment)

    assert _refusal(resp) == (422, "domain", code)
    assert resp.json()["detail"].get("data") is None
    assert await _commands(session) == []


async def test_an_unreachable_assignment_is_a_refusal(client, session, monkeypatch):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)

    async def nothing(*_args) -> list:
        return []

    monkeypatch.setattr(ri, "_active_targets", nothing)

    resp = await _replicate(client, item, assignment)

    assert _refusal(resp) == (422, "domain", "assignment_unreachable")


async def _absent(session):
    item, source = await _item(session, captured=False)
    await _revision(session, source, content_cache_uri=None)
    return item, await _assigned(session, item)


async def _expired(session):
    item, source = await _item(session, captured=False)
    await _revision(session, source, content_cache_expires_at=T0 + timedelta(days=7))
    return item, await _assigned(session, item)


async def _unrenderable(session):
    item, _ = await _item(session, slug="not a segment")
    return item, await _assigned(session, item)


async def _colliding(session):
    fixed = {
        **DOCUMENT,
        "path_template": "rosters/{source_revision.id}.html",
        "required_fields": [],
    }
    item, source = await _item(session)
    sibling, _ = await _item(session, slug="sibling", captured=False, source=source)
    await _assigned(session, sibling, fixed)
    return item, await _assigned(session, item, fixed)


async def _unsupported(session):
    item, _ = await _item(session)
    return item, await _assigned(session, item, {**DOCUMENT, "provider": "s3"})


SKIPS = [
    (_absent, "blob_absent"),
    (_expired, "blob_expired_locally"),
    (_unrenderable, "unrenderable"),
    (_colliding, "destination_collision"),
    (_unsupported, "unsupported_command"),
]


@pytest.mark.parametrize(("setup", "code"), SKIPS)
async def test_a_recorded_refusal_names_its_row(client, session, setup, code):
    item, assignment = await setup(session)

    resp = await _replicate(client, item, assignment)

    assert _refusal(resp) == (422, "domain", code)
    [row] = await _commands(session)
    assert (row.state, row.reason) == ("skipped", code)
    assert resp.json()["detail"]["data"] == {
        "command_id": row.command_id,
        "source_revision_id": str(row.source_revision_id),
        "detail": row.detail,
    }
    assert await _sent(session) == []
    latest = (await _read(client, item, assignment)).json()["command"]
    assert (latest["command_id"], latest["state"]) == (row.command_id, "skipped")


async def test_a_cleared_cache_is_not_called_never_stored(client, session):
    """``blob_absent`` covers a version never stored and one whose link was cleared."""
    item, assignment = await _absent(session)

    resp = await _replicate(client, item, assignment)

    assert resp.json()["detail"]["message"] == (
        "No stored file is recorded for this version; there is nothing to copy"
    )


@pytest.mark.parametrize("which", ["unknown", "another_items"])
async def test_an_assignment_the_item_does_not_have_is_404(client, session, which):
    item, _ = await _item(session)
    other, _ = await _item(session, slug="other")
    assignment = await _assigned(session, other)
    if which == "unknown":
        assignment = type("Gone", (), {"id": ULID()})

    for resp in (
        await _replicate(client, item, assignment),
        await _read(client, item, assignment),
    ):
        assert resp.status_code == 404
        assert resp.json()["detail"]["kind"] == "lookup"
    assert await _commands(session) == []


async def test_an_unknown_body_field_is_refused(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)

    resp = await _replicate(client, item, assignment, json={"refesh": True})

    assert resp.status_code == 422
    assert await _commands(session) == []


# --- GET …/rep-spec-assignments/{id} ---


async def test_an_assignment_never_copied_reads_with_no_command(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)

    resp = await _read(client, item, assignment)

    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["id"] == str(assignment.id)
    assert out["rep_spec_id"] == str(assignment.rep_spec_id)
    assert (out["deactivated_at"], out["public_url"], out["command"]) == (None, None, None)


async def test_the_read_follows_a_request_to_its_copy(client, session):
    item, _ = await _item(session)
    assignment = await _assigned(session, item)
    requested = (await _replicate(client, item, assignment)).json()
    assert (await _read(client, item, assignment)).json()["command"] == requested

    await _stored(session, requested["command_id"])

    command = (await _read(client, item, assignment)).json()["command"]
    assert (command["state"], command["public_url"]) == ("complete", "https://pub.example/a.html")


async def test_a_request_can_be_followed_past_a_newer_version(client, session):
    """The new version's own command is the latest; the caller's is read by its id."""
    item, source = await _item(session)
    assignment = await _assigned(session, item)
    mine = (await _replicate(client, item, assignment)).json()["command_id"]
    newer = await _revision(session, source, digit="b", at=T0 + timedelta(days=1))
    [automatic] = await ri.issue_for_revision(session, newer)
    await session.flush()

    latest = (await _read(client, item, assignment)).json()["command"]
    named = (await _read(client, item, assignment, command_id=mine)).json()["command"]

    assert latest["command_id"] == automatic.command_id
    assert named["command_id"] == mine
    assert named["source_revision_id"] != latest["source_revision_id"]


async def test_another_assignments_command_is_404(client, session):
    item, _ = await _item(session)
    mine = await _assigned(session, item)
    other_item, _ = await _item(session, slug="other")
    other = await _assigned(session, other_item)
    theirs = (await _replicate(client, other_item, other)).json()["command_id"]

    for command_id in (theirs, "never-issued"):
        resp = await _read(client, item, mine, command_id=command_id)
        assert resp.status_code == 404
        assert resp.json()["detail"]["kind"] == "lookup"


async def test_a_deactivated_assignment_can_still_be_read(client, session):
    item, assignment = await _inactive(session)

    assert (await _read(client, item, assignment)).json()["deactivated_at"]


# --- replicate_now on the assign ---


async def test_assigning_alone_copies_nothing(client, session):
    item, _ = await _item(session)

    resp = await _assign(client, item, await _spec(session))

    assert resp.status_code == 201
    assert resp.json()["replicate_now"] is None
    assert await _commands(session) == []


async def test_assigning_with_replicate_now_copies_the_stored_version(client, session):
    item, _ = await _item(session)

    resp = await _assign(client, item, await _spec(session), replicate_now=True)

    assert resp.status_code == 201, resp.text
    out = resp.json()
    [command] = await _commands(session)
    assert str(command.info_item_rep_spec_id) == out["id"]
    assert command.requested_by_key is not None
    assert await _sent(session) == [command.command_id]
    copy = out["replicate_now"]
    assert (copy["outcome"], copy["code"], copy["message"]) == ("requested", None, None)
    assert copy["command"]["command_id"] == command.command_id


@pytest.mark.parametrize(
    ("document", "captured", "code"),
    [(None, False, "no_revision"), (MEDIA, True, "media_assignment")],
)
async def test_a_refused_copy_leaves_the_assignment_standing(
    client, session, document, captured, code
):
    item, _ = await _item(session, captured=captured)

    resp = await _assign(client, item, await _spec(session, document), replicate_now=True)

    assert resp.status_code == 201, resp.text
    copy = resp.json()["replicate_now"]
    assert (copy["outcome"], copy["code"], copy["command"]) == ("refused", code, None)
    assert copy["message"]
    assert await session.scalar(select(InfoItemRepSpec.deactivated_at)) is None
    assert await _commands(session) == []


async def test_a_skipped_copy_leaves_the_assignment_and_its_row(client, session):
    item, source = await _item(session, captured=False)
    await _revision(session, source, content_cache_uri=None)

    resp = await _assign(client, item, await _spec(session), replicate_now=True)

    assert resp.status_code == 201
    copy = resp.json()["replicate_now"]
    [row] = await _commands(session)
    assert (copy["outcome"], copy["code"]) == ("refused", "blob_absent")
    assert copy["command"]["command_id"] == row.command_id


async def test_a_refused_assign_copies_nothing(client, session):
    item, _ = await _item(session)
    spec = await _spec(session)
    first = (await _assign(client, item, spec)).json()

    resp = await _assign(client, item, spec, replicate_now=True)

    assert resp.status_code == 409
    assert resp.json()["detail"]["data"]["existing_assignment_id"] == first["id"]
    assert await _commands(session) == []
