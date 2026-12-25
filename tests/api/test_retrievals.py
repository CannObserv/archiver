"""Retrievals over the API (archiver#714 slice C).

``POST /info-items/{id}/retrievals`` asks for one fetch of the item's active source:
**202** when one was queued, **200** when an open, fetched or kept one already answers.
The two GETs read them back, each with the kept ``file`` once there is one.
"""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PersistCommand,
    Retrieval,
    SourceRevision,
    WatchStatus,
)
from src.core.models.domain import Domain
from src.core.services import retrievals as rt

pytestmark = pytest.mark.asyncio

HEADERS = {"X-API-Key": "test-secret-key"}
SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
DIGEST = "d" * 64
T0 = datetime(2026, 12, 1, tzinfo=UTC)


async def _item(session, *, specs: list | None = None, bound: bool = True, **values):
    """An item bound to a fetchable source by hand, so nothing is queued yet."""
    source = InfoSource(
        url=f"https://a.example/{ULID()}.pdf",
        source_specs=[SPEC] if specs is None else specs,
        domain_name="a.example",
    )
    item = InfoItem(name="A filing", **values)
    session.add_all([source, item])
    await session.flush()
    if bound:
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
        await session.flush()
    return item, source


async def _kept_revision(
    session, source, *, digest: str = DIGEST, captured=T0, last_fetched=None
) -> SourceRevision:
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint=f"sha256:{digest}",
        captured_at=captured,
        blob_fingerprint=digest,
        source_media_type="application/pdf",
        persisted_at=captured,
        content_cache_expires_at=(last_fetched or captured) + timedelta(days=7),
    )
    session.add(revision)
    await session.flush()
    session.add(
        PersistCommand(
            command_id=str(ULID()),
            source_revision_id=revision.source_revision_id,
            content_fingerprint=digest,
            blob_uri=f"gs://co-gcs-blobs/blobs/{digest}.bin",
            media_type="application/pdf",
            state="persisted",
            size_bytes=4321,
        )
    )
    await session.flush()
    return revision


async def _retrieval(session, item, source, state: str, **values) -> Retrieval:
    row = Retrieval(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        state=state,
        **values,
    )
    session.add(row)
    await session.flush()
    return row


def _url(item_id) -> str:
    return f"/api/v1/info-items/{item_id}/retrievals"


async def _post(client, item, **kwargs):
    return await client.post(_url(item.info_item_id), headers=HEADERS, **kwargs)


async def _get(client, path: str):
    return await client.get(path, headers=HEADERS)


def _codes(resp) -> list[str]:
    return [e["code"] for e in resp.json()["detail"]["errors"]]


async def _count(session, item) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(Retrieval)
        .where(Retrieval.info_item_id == item.info_item_id)
    )


async def _checks_sent(session) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(ChangesOutboxRow)
        .where(ChangesOutboxRow.topic == "info.watch-check")
    )


# --- POST: a new retrieval ---


@pytest.mark.parametrize("body", [{}, {"json": {}}, {"json": {"refresh": False}}])
async def test_a_request_queues_a_retrieval_and_sends_nothing_while_dark(client, session, body):
    item, source = await _item(session)

    resp = await _post(client, item, **body)

    assert resp.status_code == 202, resp.text
    out = resp.json()
    assert ULID.from_str(out.pop("retrieval_id"))
    assert out.pop("created_at")
    assert out == {
        "info_item_id": str(item.info_item_id),
        "info_source_id": str(source.info_source_id),
        "state": "queued",
        "reason": None,
        "detail": None,
        "http_status": None,
        "command_id": None,
        "issued_at": None,
        "next_attempt_at": None,
        "retrieved_at": None,
        "closed_at": None,
        "source_revision_id": None,
        "file": None,
    }
    assert await _checks_sent(session) == 0


async def test_with_the_switch_on_a_request_is_sent_at_once(client, session, monkeypatch):
    monkeypatch.setenv(rt.ISSUANCE_ENV, "1")
    item, _ = await _item(session, announcement_generation=1, announced_at=datetime.now(UTC))
    session.add(
        WatchStatus(
            info_item_id=item.info_item_id,
            applied_generation=1,
            health="ok",
            occurred_at=datetime.now(UTC),
        )
    )
    await session.flush()

    resp = await _post(client, item)

    assert resp.status_code == 202, resp.text
    assert resp.json()["state"] == "requested"
    assert resp.json()["command_id"]
    assert resp.json()["issued_at"]
    assert await _checks_sent(session) == 1


async def test_a_failed_send_does_not_cost_the_request(client, session, monkeypatch):
    """The send takes any item's rows, so its defect may not be this caller's at all."""

    async def _sends_then_breaks(db, *, environ=None):
        row = (await db.execute(select(Retrieval))).scalar_one()
        row.state = "requested"
        await db.flush()
        raise RuntimeError("a defect in sending")

    monkeypatch.setattr(rt, "dispatch", _sends_then_breaks)
    item, _ = await _item(session)

    resp = await _post(client, item)

    assert resp.status_code == 202, resp.text
    assert resp.json()["state"] == "queued"
    assert await _count(session, item) == 1


async def test_an_unwatched_item_is_retrieved_like_any_other(client, session):
    item, _ = await _item(session, watch_active=False)

    assert (await _post(client, item)).status_code == 202


@pytest.mark.parametrize("state", ["failed", "abandoned", "superseded"])
async def test_a_closed_unanswered_retrieval_does_not_answer(client, session, state):
    item, source = await _item(session)
    await _retrieval(session, item, source, state)

    resp = await _post(client, item)

    assert resp.status_code == 202
    assert await _count(session, item) == 2


# --- POST: already answered ---


@pytest.mark.parametrize("state", ["queued", "requested", "retrieved"])
async def test_with_no_file_yet_an_unfinished_retrieval_answers(client, session, state):
    item, source = await _item(session)
    row = await _retrieval(session, item, source, state)

    resp = await _post(client, item)

    assert resp.status_code == 200, resp.text
    assert resp.json()["retrieval_id"] == str(row.retrieval_id)
    assert await _count(session, item) == 1


async def test_a_source_kept_before_retrievals_existed_answers_with_its_newest_file(
    client, session
):
    item, source = await _item(session)
    await _kept_revision(session, source, digest="1" * 64, captured=T0 - timedelta(days=1))
    newest = await _kept_revision(session, source)

    resp = await _post(client, item)

    assert resp.status_code == 200, resp.text
    out = resp.json()
    assert out["state"] == "kept"
    assert out["source_revision_id"] == str(newest.source_revision_id)
    assert out["file"]["content_fingerprint"] == DIGEST
    session.expunge_all()
    assert await _count(session, item) == 1
    again = await _post(client, item)
    assert again.json()["retrieval_id"] == out["retrieval_id"]


async def test_a_file_a_scheduled_check_kept_since_is_the_answer(client, session):
    """A PDF replaced at its own URL: the last retrieval's file is no longer the newest."""
    item, source = await _item(session, watch_active=True)
    first = await _kept_revision(session, source, digest="1" * 64)
    old = await _retrieval(
        session, item, source, "kept", source_revision_id=first.source_revision_id
    )
    newest = await _kept_revision(session, source, captured=T0 + timedelta(days=9))

    out = (await _post(client, item)).json()

    assert out["retrieval_id"] != str(old.retrieval_id)
    assert out["source_revision_id"] == str(newest.source_revision_id)
    assert out["file"]["content_fingerprint"] == DIGEST
    assert (await _post(client, item)).json()["retrieval_id"] == out["retrieval_id"]
    assert await _count(session, item) == 2


async def test_a_file_changed_back_is_the_newest_again(client, session):
    """The revision keeps its first ``captured_at``; its last fetch is the newer one."""
    item, source = await _item(session, watch_active=True)
    back = await _kept_revision(session, source, last_fetched=T0 + timedelta(days=9))
    await _kept_revision(session, source, digest="2" * 64, captured=T0 + timedelta(days=5))

    out = (await _post(client, item)).json()

    assert out["source_revision_id"] == str(back.source_revision_id)


async def test_the_newest_file_still_answers_with_its_cache_cleared(client, session):
    """Its bytes are kept for good; only the temporary copy's expiry is gone (archiver#725)."""
    item, source = await _item(session)
    await _kept_revision(session, source, digest="1" * 64, captured=T0 - timedelta(days=1))
    newest = await _kept_revision(session, source)
    newest.content_cache_expires_at = None
    await session.flush()

    out = (await _post(client, item)).json()

    assert out["source_revision_id"] == str(newest.source_revision_id)


@pytest.mark.parametrize("state", ["queued", "requested", "retrieved"])
async def test_a_kept_file_answers_while_a_refresh_is_unfinished(client, session, state):
    item, source = await _item(session)
    await _kept_revision(session, source)
    unfinished = await _retrieval(session, item, source, state)

    resp = await _post(client, item)

    assert resp.status_code == 200, resp.text
    assert resp.json()["retrieval_id"] != str(unfinished.retrieval_id)
    assert resp.json()["file"]["content_fingerprint"] == DIGEST


async def test_a_kept_retrieval_whose_revision_is_gone_does_not_answer(client, session):
    item, source = await _item(session)
    await _retrieval(session, item, source, "kept")

    assert (await _post(client, item)).status_code == 202


# --- POST: refresh ---


@pytest.mark.parametrize("state", ["retrieved", "kept"])
async def test_refresh_fetches_again_past_an_answered_one(client, session, state):
    item, source = await _item(session)
    await _kept_revision(session, source)
    old = await _retrieval(session, item, source, state)

    resp = await _post(client, item, json={"refresh": True})

    assert resp.status_code == 202, resp.text
    assert resp.json()["state"] == "queued"
    assert resp.json()["retrieval_id"] != str(old.retrieval_id)


@pytest.mark.parametrize("state", ["queued", "requested"])
async def test_refresh_returns_an_open_one(client, session, state):
    item, source = await _item(session)
    row = await _retrieval(session, item, source, state)

    resp = await _post(client, item, json={"refresh": True})

    assert resp.status_code == 200
    assert resp.json()["retrieval_id"] == str(row.retrieval_id)


# --- POST: refusals ---


async def test_an_item_with_no_source_is_refused(client, session):
    item, _ = await _item(session, bound=False)

    resp = await _post(client, item)

    assert resp.status_code == 422
    assert _codes(resp) == ["no_source"]
    assert resp.json()["detail"]["kind"] == "domain"


async def test_a_source_that_is_never_extracted_is_refused(client, session):
    item, _ = await _item(session, specs=[])

    resp = await _post(client, item)

    assert resp.status_code == 422
    assert _codes(resp) == ["not_extracted"]


async def test_an_archived_item_is_refused(client, session):
    item, _ = await _item(session, archived_at=T0)

    resp = await _post(client, item)

    assert resp.status_code == 422
    assert _codes(resp) == ["item_archived"]


@pytest.mark.parametrize("values", [{"is_active": False}, {"archived_at": T0}])
async def test_a_suspended_host_is_refused(client, session, values):
    item, _ = await _item(session)
    session.add(Domain(name="a.example", **values))
    await session.flush()

    resp = await _post(client, item)

    assert resp.status_code == 422
    assert _codes(resp) == ["domain_suspended"]
    assert await _count(session, item) == 0


async def test_a_kept_file_answers_even_where_a_fetch_would_be_refused(client, session):
    item, source = await _item(session, archived_at=T0)
    session.add(Domain(name="a.example", is_active=False))
    await _kept_revision(session, source)

    assert (await _post(client, item)).status_code == 200
    refused = await _post(client, item, json={"refresh": True})
    assert _codes(refused) == ["item_archived"]


async def test_a_missing_item_is_a_404(client):
    resp = await client.post(_url(ULID()), headers=HEADERS)

    assert resp.status_code == 404
    assert resp.json()["detail"]["kind"] == "lookup"


async def test_an_unknown_field_is_a_422(client, session):
    item, _ = await _item(session)

    assert (await _post(client, item, json={"info_source_id": "x"})).status_code == 422


# --- GET one ---


async def test_a_kept_retrieval_shows_its_file(client, session):
    item, source = await _item(session)
    revision = await _kept_revision(session, source)
    row = await _retrieval(
        session, item, source, "kept", source_revision_id=revision.source_revision_id
    )

    resp = await _get(client, f"{_url(item.info_item_id)}/{row.retrieval_id}")

    assert resp.status_code == 200, resp.text
    assert resp.json()["source_revision_id"] == str(revision.source_revision_id)
    file = resp.json()["file"]
    assert file.pop("uri").endswith(f"/blobs/{DIGEST}.bin")
    assert file == {
        "content_fingerprint": DIGEST,
        "size_bytes": 4321,
        "media_type": "application/pdf",
        "media_type_mismatch": None,
    }


async def test_a_failed_retrieval_says_why(client, session):
    item, source = await _item(session)
    row = await _retrieval(
        session, item, source, "failed", reason="http_error", detail="gone", http_status=404
    )

    out = (await _get(client, f"{_url(item.info_item_id)}/{row.retrieval_id}")).json()

    assert (out["state"], out["reason"], out["detail"], out["http_status"], out["file"]) == (
        "failed",
        "http_error",
        "gone",
        404,
        None,
    )


async def test_file_is_null_until_kept(client, session):
    """The bytes can be known kept a moment before the row says so."""
    item, source = await _item(session)
    revision = await _kept_revision(session, source)
    row = await _retrieval(
        session, item, source, "retrieved", source_revision_id=revision.source_revision_id
    )

    out = (await _get(client, f"{_url(item.info_item_id)}/{row.retrieval_id}")).json()

    assert out["source_revision_id"] == str(revision.source_revision_id)
    assert out["file"] is None


async def test_another_items_retrieval_is_a_404(client, session):
    item, source = await _item(session)
    other, _ = await _item(session)
    row = await _retrieval(session, item, source, "queued")

    resp = await _get(client, f"{_url(other.info_item_id)}/{row.retrieval_id}")

    assert resp.status_code == 404
    assert (await _get(client, f"{_url(item.info_item_id)}/{ULID()}")).status_code == 404


@pytest.mark.parametrize("path", ["nope", f"{ULID()}/retrievals/nope"])
async def test_a_malformed_id_is_a_422(client, path):
    suffix = "" if "/" in path else "/retrievals"

    assert (await _get(client, f"/api/v1/info-items/{path}{suffix}")).status_code == 422


# --- GET the list ---


async def test_the_list_is_newest_first_and_paged(client, session):
    item, source = await _item(session)
    other, other_source = await _item(session)
    await _retrieval(session, other, other_source, "kept")
    rows = [
        await _retrieval(session, item, source, "failed", created_at=T0 + timedelta(hours=n))
        for n in range(3)
    ]
    newest_first = [str(r.retrieval_id) for r in reversed(rows)]

    first = (await _get(client, f"{_url(item.info_item_id)}?limit=2")).json()
    rest = (await _get(client, f"{_url(item.info_item_id)}?limit=2&offset=2")).json()

    assert [r["retrieval_id"] for r in first["items"]] == newest_first[:2]
    assert (first["has_more"], first["limit"], first["offset"]) == (True, 2, 0)
    assert [r["retrieval_id"] for r in rest["items"]] == newest_first[2:]
    assert (rest["has_more"], rest["offset"]) == (False, 2)


async def test_each_listed_retrieval_shows_its_own_file(client, session):
    item, source = await _item(session)
    a = await _kept_revision(session, source, digest="a" * 64)
    b = await _kept_revision(session, source, digest="b" * 64)
    for n, revision in enumerate([a, b]):
        await _retrieval(
            session,
            item,
            source,
            "kept",
            created_at=T0 + timedelta(hours=n),
            source_revision_id=revision.source_revision_id,
        )
    await _retrieval(session, item, source, "queued")

    items = (await _get(client, _url(item.info_item_id))).json()["items"]

    files = [r["file"] and r["file"]["content_fingerprint"] for r in items]
    assert files == [None, "b" * 64, "a" * 64]


async def test_an_item_never_retrieved_lists_nothing(client, session):
    item, _ = await _item(session)

    resp = await _get(client, _url(item.info_item_id))

    assert resp.json() == {"items": [], "has_more": False, "limit": 100, "offset": 0}


async def test_the_list_of_a_missing_item_is_a_404(client):
    assert (await _get(client, _url(ULID()))).status_code == 404


@pytest.mark.parametrize("query", ["limit=501", "limit=0", f"offset={2**63}"])
async def test_an_out_of_range_page_is_a_422(client, session, query):
    item, _ = await _item(session)

    assert (await _get(client, f"{_url(item.info_item_id)}?{query}")).status_code == 422
