"""A source's fetch render mode (archiver#379).

The policy is Archiver's; Watcher puts it on ``content.fetch`` (watcher#414) and
Replicator carries it out (replicator#63). Covers:

1. The vocabulary is co-core's ``RenderMode``, held by the column's CHECK.
2. The wire: ``http`` announces ``null`` (today's frame, byte for byte),
   ``browser`` announces ``"browser"``, and neither touches ``source_specs``.
3. ``set_render``: a save that keeps the mode is a no-op; a change is a
   fingerprint discontinuity, refused without the acknowledgement and, with it,
   stored, re-announced (each item's generation bumped) and logged at WARNING.
4. The change names the latest revision's media type when it is not HTML,
   since Replicator closes a non-HTML document ``not_fetchable`` under browser.
5. The browser wait condition (archiver#615): stored canonical beside
   ``render``, only under ``browser`` (a CHECK), announced, gated and recorded
   like a flip, and cleared by a flip to ``http``.
"""

import logging
from datetime import UTC, datetime, timedelta
from typing import get_args

import pytest
from co_core.pure.adapters.bus.envelope import payload_from_dict
from co_core.pure.models.changes import RenderMode
from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from ulid import ULID

from src.core.models import (
    ApiKey,
    AppUser,
    ChangesOutboxRow,
    FetchDiscontinuityRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    SourceRevision,
)
from src.core.services.fetch_discontinuity import Actor
from src.core.services.registry_announcement import INFO_REGISTRY_TOPIC, wire_render
from src.core.services.render_mode import (
    DEFAULT_RENDER,
    RENDER_MODES,
    RenderDiscontinuity,
    WaitNeedsBrowser,
    non_html_media_type,
    set_render,
)

_SPECS = [{"schema_version": 1, "extraction": {"algorithm": "css", "selector": "body"}}]

ACTOR = Actor.dashboard(None)


async def _bound_source(session, *, items: int = 1, render: str | None = None) -> InfoSource:
    source = InfoSource(url="https://example.test/spa", source_specs=_SPECS)
    if render is not None:
        source.render = render
    session.add(source)
    await session.flush()
    for i in range(items):
        item = InfoItem(name=f"Item {i}")
        session.add(item)
        await session.flush()
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
    await session.flush()
    return source


async def _registry_payloads(session) -> list[dict]:
    rows = await session.execute(
        select(ChangesOutboxRow.payload).where(ChangesOutboxRow.topic == INFO_REGISTRY_TOPIC)
    )
    return list(rows.scalars())


async def _discontinuities(session) -> list[FetchDiscontinuityRow]:
    return list((await session.execute(select(FetchDiscontinuityRow))).scalars())


async def _generations(session, source: InfoSource) -> list[int]:
    rows = await session.execute(
        select(InfoItem.announcement_generation)
        .join(InfoItemSource, InfoItemSource.info_item_id == InfoItem.info_item_id)
        .where(InfoItemSource.info_source_id == source.info_source_id)
    )
    return sorted(rows.scalars())


def _revision(source: InfoSource, media_type: str | None, *, at: datetime) -> SourceRevision:
    return SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + format(int(at.timestamp() * 1e6), "064x"),
        captured_at=at,
        source_media_type=media_type,
    )


# --- 1. The vocabulary ------------------------------------------------------


def test_the_modes_are_co_cores_render_mode():
    assert RENDER_MODES == get_args(RenderMode)
    assert DEFAULT_RENDER == "http"


@pytest.mark.asyncio
async def test_a_new_source_fetches_over_http(session):
    source = InfoSource(url="https://example.test/new", source_specs=_SPECS)
    session.add(source)
    await session.flush()
    await session.refresh(source)

    assert source.render == "http"


@pytest.mark.asyncio
async def test_a_row_written_without_the_column_defaults_to_http(session):
    """The previous release's ORM names no render: the server default fills it."""
    source_id = str(ULID())
    await session.execute(
        text(
            "INSERT INTO information.info_sources (info_source_id, url, source_specs) "
            "VALUES (:id, 'https://example.test/old', '[]'::jsonb)"
        ),
        {"id": source_id},
    )
    stored = await session.execute(
        text("SELECT render FROM information.info_sources WHERE info_source_id = :id"),
        {"id": source_id},
    )
    assert stored.scalar_one() == "http"


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", ["HTTP", "", "chrome"])
async def test_the_column_refuses_a_mode_outside_the_vocabulary(session, bad):
    source = InfoSource(url="https://example.test/bad", source_specs=_SPECS, render=bad)
    session.add(source)
    with pytest.raises(IntegrityError, match="ck_info_sources_render"):
        await session.flush()
    await session.rollback()


# --- 2. The wire ------------------------------------------------------------


def test_http_announces_null_and_browser_announces_itself():
    assert wire_render("http") is None
    assert wire_render("browser") == "browser"


# --- 3. set_render ----------------------------------------------------------


@pytest.mark.asyncio
async def test_saving_the_current_mode_is_a_no_op(session):
    source = await _bound_source(session)

    result = await set_render(
        session, source.info_source_id, "http", acknowledge_discontinuity=False, actor=ACTOR
    )

    assert result.change is None
    assert result.announced == 0
    assert await _registry_payloads(session) == []
    assert await _generations(session, source) == [0]


@pytest.mark.asyncio
async def test_a_change_without_the_acknowledgement_is_refused_and_stores_nothing(session):
    source = await _bound_source(session, items=2)

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
        )

    change = caught.value.change
    assert (change.before, change.after) == ("http", "browser")
    assert change.info_source_id == source.info_source_id
    assert len(change.info_item_ids) == 2
    await session.refresh(source)
    assert source.render == "http"
    assert await _registry_payloads(session) == []


@pytest.mark.asyncio
async def test_an_acknowledged_change_stores_and_reannounces_every_item(session):
    source = await _bound_source(session, items=2)

    result = await set_render(
        session, source.info_source_id, "browser", acknowledge_discontinuity=True, actor=ACTOR
    )

    assert result.source.render == "browser"
    assert result.announced == 2
    assert result.change is not None and result.change.after == "browser"
    payloads = await _registry_payloads(session)
    assert len(payloads) == 2
    for payload in payloads:
        assert payload["render"] == "browser"
        assert payload["source_specs"] == _SPECS  # never inside a spec (co-core)
        assert payload["generation"] == 1
        payload_from_dict(payload)  # the outbox build phase accepts it
    assert await _generations(session, source) == [1, 1]


@pytest.mark.asyncio
async def test_a_flip_back_to_http_announces_todays_null(session):
    source = await _bound_source(session, render="browser")

    await set_render(
        session, source.info_source_id, "http", acknowledge_discontinuity=True, actor=ACTOR
    )

    (payload,) = await _registry_payloads(session)
    assert payload["render"] is None


@pytest.mark.asyncio
async def test_an_unbound_source_changes_with_nothing_to_announce(session):
    source = await _bound_source(session, items=0)

    result = await set_render(
        session, source.info_source_id, "browser", acknowledge_discontinuity=True, actor=ACTOR
    )

    assert result.source.render == "browser"
    assert result.announced == 0
    assert result.change is not None and result.change.info_item_ids == ()


@pytest.mark.asyncio
async def test_an_acknowledged_change_logs_a_warning_naming_the_source(session, caplog):
    source = await _bound_source(session)
    caplog.set_level(logging.WARNING, logger="src.core.services.render_mode")

    await set_render(
        session, source.info_source_id, "browser", acknowledge_discontinuity=True, actor=ACTOR
    )

    (record,) = [r for r in caplog.records if r.getMessage() == "fetch render mode changed"]
    assert record.levelno == logging.WARNING
    assert record.info_source_id == str(source.info_source_id)
    assert (record.render_before, record.render_after) == ("http", "browser")
    assert len(record.info_item_ids) == 1


@pytest.mark.asyncio
async def test_a_refused_change_logs_nothing(session, caplog):
    source = await _bound_source(session)
    caplog.set_level(logging.WARNING, logger="src.core.services.render_mode")

    with pytest.raises(RenderDiscontinuity):
        await set_render(
            session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
        )

    assert not [r for r in caplog.records if r.getMessage() == "fetch render mode changed"]


@pytest.mark.asyncio
async def test_an_acknowledged_change_records_the_discontinuity_with_its_actor(session):
    source = await _bound_source(session)
    user = AppUser(external_id="ext-567-render", email="op@example.com")
    session.add(user)
    await session.flush()

    result = await set_render(
        session,
        source.info_source_id,
        "browser",
        acknowledge_discontinuity=True,
        actor=Actor.dashboard(user.id),
    )

    (row,) = await _discontinuities(session)
    assert result.discontinuity is row
    assert row.info_source_id == source.info_source_id
    assert (row.field, row.before_value, row.after_value) == ("render", "http", "browser")
    assert (row.surface, row.changed_by, row.changed_by_key) == ("dashboard", user.id, None)
    assert row.domain_name is None


@pytest.mark.asyncio
async def test_an_api_save_records_its_key(session):
    source = await _bound_source(session)
    user = AppUser(external_id="ext-567-api", email="api@example.com")
    session.add(user)
    await session.flush()
    key = ApiKey(user_id=user.id, label="567", key_prefix="co_567cd", key_hash="k" * 64)
    session.add(key)
    await session.flush()

    await set_render(
        session,
        source.info_source_id,
        "browser",
        acknowledge_discontinuity=True,
        actor=Actor.api(user.id, key.id),
    )

    (row,) = await _discontinuities(session)
    assert (row.surface, row.changed_by, row.changed_by_key) == ("api", user.id, key.id)


@pytest.mark.asyncio
async def test_a_refused_change_and_a_no_op_record_nothing(session):
    source = await _bound_source(session)

    with pytest.raises(RenderDiscontinuity):
        await set_render(
            session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
        )
    result = await set_render(
        session, source.info_source_id, "http", acknowledge_discontinuity=True, actor=ACTOR
    )

    assert result.discontinuity is None
    assert await _discontinuities(session) == []


@pytest.mark.asyncio
async def test_the_warning_names_the_record_and_its_actor(session, caplog):
    source = await _bound_source(session)
    user = AppUser(external_id="ext-567-warn", email="warn@example.com")
    session.add(user)
    await session.flush()
    caplog.set_level(logging.WARNING, logger="src.core.services.render_mode")

    result = await set_render(
        session,
        source.info_source_id,
        "browser",
        acknowledge_discontinuity=True,
        actor=Actor.dashboard(user.id),
    )

    (record,) = [r for r in caplog.records if r.getMessage() == "fetch render mode changed"]
    assert record.fetch_discontinuity_id == str(result.discontinuity.fetch_discontinuity_id)
    assert record.surface == "dashboard"
    assert record.changed_by == str(user.id)


@pytest.mark.asyncio
async def test_a_missing_source_is_a_lookup_error(session):
    with pytest.raises(LookupError):
        await set_render(session, ULID(), "browser", acknowledge_discontinuity=True, actor=ACTOR)


# --- 4. Only HTML renders ---------------------------------------------------


@pytest.mark.parametrize(
    ("media_type", "flagged"),
    [
        ("text/html", None),
        ("TEXT/HTML; charset=utf-8", None),
        ("application/xhtml+xml", None),
        (None, None),  # nothing observed yet: no claim either way
        ("text/xml", "text/xml"),
        ("application/pdf", "application/pdf"),
        ("application/json; charset=utf-8", "application/json"),
    ],
)
def test_non_html_media_type(media_type, flagged):
    assert non_html_media_type(media_type) == flagged


@pytest.mark.asyncio
async def test_a_change_to_browser_names_a_non_html_latest_revision(session):
    source = await _bound_source(session)
    now = datetime.now(UTC)
    session.add(_revision(source, "text/html", at=now - timedelta(days=1)))
    session.add(_revision(source, "text/xml", at=now))
    await session.flush()

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
        )

    change = caught.value.change
    assert change.latest_source_media_type == "text/xml"
    assert change.not_fetchable_media_type == "text/xml"


@pytest.mark.asyncio
async def test_a_change_to_browser_reads_the_revision_fetched_last(session):
    """A page that became a PDF and changed back is a page again (archiver#725)."""
    source = await _bound_source(session)
    now = datetime.now(UTC)
    page = _revision(source, "text/html", at=now - timedelta(days=2))
    page.content_cache_expires_at = now + timedelta(days=7)
    document = _revision(source, "application/pdf", at=now - timedelta(days=1))
    document.content_cache_expires_at = now + timedelta(days=6)
    session.add_all([page, document])
    await session.flush()

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
        )

    assert caught.value.change.latest_source_media_type == "text/html"


@pytest.mark.asyncio
async def test_an_html_latest_revision_raises_no_media_type_flag(session):
    source = await _bound_source(session)
    session.add(_revision(source, "text/html", at=datetime.now(UTC)))
    await session.flush()

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
        )

    assert caught.value.change.not_fetchable_media_type is None


@pytest.mark.asyncio
async def test_a_change_back_to_http_never_flags_the_media_type(session):
    source = await _bound_source(session, render="browser")
    session.add(_revision(source, "application/pdf", at=datetime.now(UTC)))
    await session.flush()

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session, source.info_source_id, "http", acknowledge_discontinuity=False, actor=ACTOR
        )

    assert caught.value.change.not_fetchable_media_type is None


# --- 5. The wait condition (archiver#615) -----------------------------------

PREFILED = {
    "kind": "selector",
    "selector": "#prefiledBillsTable tbody tr, #prefiledBillsTable #no-data",
}
PREFILED_TEXT = (
    '{"kind":"selector","selector":"#prefiledBillsTable tbody tr, #prefiledBillsTable #no-data"}'
)


@pytest.mark.asyncio
async def test_a_new_source_has_no_wait(session):
    source = await _bound_source(session)
    await session.refresh(source)

    assert source.wait is None


@pytest.mark.asyncio
async def test_the_column_refuses_a_wait_beside_http(session):
    """The invariant co-core's Emit enforces: a stored one would fail every announcement."""
    source = InfoSource(url="https://example.test/w", source_specs=_SPECS, wait=PREFILED)
    session.add(source)
    with pytest.raises(IntegrityError, match="ck_info_sources_wait_browser"):
        await session.flush()
    await session.rollback()


@pytest.mark.asyncio
async def test_a_browser_source_stores_a_wait_and_a_cleared_one_is_sql_null(session):
    source = await _bound_source(session, render="browser")
    source.wait = PREFILED
    await session.flush()
    source.wait = None
    await session.flush()

    stored = await session.execute(
        text("SELECT wait IS NULL FROM information.info_sources WHERE info_source_id = :id"),
        {"id": str(source.info_source_id)},
    )
    assert stored.scalar_one() is True


@pytest.mark.asyncio
async def test_a_wait_change_without_the_acknowledgement_is_refused(session):
    source = await _bound_source(session, render="browser")

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session,
            source.info_source_id,
            "browser",
            wait=PREFILED,
            acknowledge_discontinuity=False,
            actor=ACTOR,
        )

    change = caught.value.change
    assert (change.before, change.after) == ("browser", "browser")
    assert (change.wait_before, change.wait_after) == (None, PREFILED)
    assert change.as_data()["wait_after"] == PREFILED
    await session.refresh(source)
    assert source.wait is None
    assert await _registry_payloads(session) == []


@pytest.mark.asyncio
async def test_an_acknowledged_wait_is_stored_announced_and_recorded(session):
    source = await _bound_source(session, items=2, render="browser")

    result = await set_render(
        session,
        source.info_source_id,
        "browser",
        wait={**PREFILED, "seconds": None},
        acknowledge_discontinuity=True,
        actor=ACTOR,
    )

    assert result.source.wait == PREFILED  # canonical: the explicit null is dropped
    assert result.announced == 2
    payloads = await _registry_payloads(session)
    assert len(payloads) == 2
    for payload in payloads:
        assert payload["render"] == "browser"
        assert payload["wait"]["kind"] == "selector"
        assert payload["wait"]["selector"] == PREFILED["selector"]
        assert payload_from_dict(payload).wait["selector"] == PREFILED["selector"]
    (row,) = await _discontinuities(session)
    assert (row.field, row.before_value, row.after_value) == ("wait", None, PREFILED_TEXT)
    assert result.discontinuities == (row,)


@pytest.mark.asyncio
async def test_a_flip_to_browser_with_a_wait_is_one_save_two_records(session):
    source = await _bound_source(session)

    result = await set_render(
        session,
        source.info_source_id,
        "browser",
        wait={"kind": "networkidle"},
        acknowledge_discontinuity=True,
        actor=ACTOR,
    )

    assert result.announced == 1
    assert await _generations(session, source) == [1]
    rows = {r.field: (r.before_value, r.after_value) for r in await _discontinuities(session)}
    assert rows == {
        "render": ("http", "browser"),
        "wait": (None, '{"kind":"networkidle"}'),
    }


@pytest.mark.asyncio
async def test_a_flip_to_http_clears_the_wait(session):
    """The kinder default (#615 decision 3): the card owns both fields."""
    source = await _bound_source(session, render="browser")
    source.wait = PREFILED
    await session.flush()

    with pytest.raises(RenderDiscontinuity) as caught:
        await set_render(
            session, source.info_source_id, "http", acknowledge_discontinuity=False, actor=ACTOR
        )
    assert caught.value.change.wait_after is None

    await set_render(
        session, source.info_source_id, "http", acknowledge_discontinuity=True, actor=ACTOR
    )

    await session.refresh(source)
    assert (source.render, source.wait) == ("http", None)
    (payload,) = await _registry_payloads(session)
    assert payload["render"] is None
    assert payload["wait"] is None
    rows = {r.field: (r.before_value, r.after_value) for r in await _discontinuities(session)}
    assert rows == {"render": ("browser", "http"), "wait": (PREFILED_TEXT, None)}


@pytest.mark.asyncio
async def test_a_wait_beside_http_is_refused_before_anything_is_stored(session):
    source = await _bound_source(session)

    with pytest.raises(WaitNeedsBrowser):
        await set_render(
            session,
            source.info_source_id,
            "http",
            wait={"kind": "networkidle"},
            acknowledge_discontinuity=True,
            actor=ACTOR,
        )

    assert await _registry_payloads(session) == []
    assert await _discontinuities(session) == []


@pytest.mark.asyncio
async def test_a_wait_over_replicators_bound_is_refused(session):
    """co-core's registry Emit would announce it; Replicator would refuse every fetch."""
    source = await _bound_source(session, render="browser")

    with pytest.raises(ValidationError):
        await set_render(
            session,
            source.info_source_id,
            "browser",
            wait={"kind": "delay", "seconds": 31},
            acknowledge_discontinuity=True,
            actor=ACTOR,
        )


@pytest.mark.asyncio
async def test_omitting_the_wait_keeps_it_and_saving_it_again_is_a_no_op(session):
    source = await _bound_source(session, render="browser")
    source.wait = PREFILED
    await session.flush()

    kept = await set_render(
        session, source.info_source_id, "browser", acknowledge_discontinuity=False, actor=ACTOR
    )
    same = await set_render(
        session,
        source.info_source_id,
        "browser",
        wait={"selector": PREFILED["selector"], "kind": "selector"},
        acknowledge_discontinuity=False,
        actor=ACTOR,
    )

    assert kept.change is None and same.change is None
    assert kept.source.wait == PREFILED
    assert await _registry_payloads(session) == []


@pytest.mark.asyncio
async def test_clearing_the_wait_records_it(session):
    source = await _bound_source(session, render="browser")
    source.wait = {"kind": "networkidle"}
    await session.flush()

    result = await set_render(
        session,
        source.info_source_id,
        "browser",
        wait=None,
        acknowledge_discontinuity=True,
        actor=ACTOR,
    )

    assert result.source.wait is None
    (row,) = await _discontinuities(session)
    assert (row.field, row.before_value, row.after_value) == (
        "wait",
        '{"kind":"networkidle"}',
        None,
    )
    assert row.summary == "wait networkidle → none"


@pytest.mark.asyncio
async def test_a_wait_change_logs_both_texts(session, caplog):
    source = await _bound_source(session, render="browser")
    caplog.set_level(logging.WARNING, logger="src.core.services.render_mode")

    await set_render(
        session,
        source.info_source_id,
        "browser",
        wait=PREFILED,
        acknowledge_discontinuity=True,
        actor=ACTOR,
    )

    (record,) = [r for r in caplog.records if r.getMessage() == "fetch render mode changed"]
    assert (record.wait_before, record.wait_after) == (None, PREFILED_TEXT)


@pytest.mark.asyncio
async def test_an_invalid_stored_wait_can_be_replaced_and_is_recorded_as_stored(session):
    """CR 1: the audit's remedy for a flagged wait is to set it again. The
    "before" is history, recorded as stored, never re-judged by the grammar."""
    source = await _bound_source(session, render="browser")
    source.wait = {"kind": "delay", "seconds": 45}  # over the bound: hand-written
    await session.flush()

    with pytest.raises(RenderDiscontinuity, match='"seconds":45'):
        await set_render(
            session,
            source.info_source_id,
            "browser",
            wait=PREFILED,
            acknowledge_discontinuity=False,
            actor=ACTOR,
        )
    result = await set_render(
        session,
        source.info_source_id,
        "browser",
        wait=PREFILED,
        acknowledge_discontinuity=True,
        actor=ACTOR,
    )

    assert result.source.wait == PREFILED
    (row,) = await _discontinuities(session)
    assert (row.before_value, row.after_value) == ('{"kind":"delay","seconds":45}', PREFILED_TEXT)
