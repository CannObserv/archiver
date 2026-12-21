"""Media preservation over the API (archiver#662 slice B).

``POST /info-items/{id}/media-preservations`` asks Archiver to preserve an item's
media: **202** with a new preservation, **200** with an existing one that already
answers the request. ``GET …/media-preservations/{preservation_id}`` reads it back,
one entry per requested output.
"""

from datetime import UTC, datetime
from typing import get_args

import pytest
from co_core.pure.models.changes import MediaStoredEvent
from sqlalchemy import func, select
from ulid import ULID

from src.api.schemas.media_preservation import MediaOutputName
from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    RepSpec,
)
from src.core.models.domain import Domain
from src.core.services import media_preservation as mp

HEADERS = {"X-API-Key": "test-secret-key"}
SHA = "a" * 64

MEDIA_DOC = {
    "provider": "gcs",
    "credentials_alias": "gcs-publication",
    "purpose": "media",
    "path_template": "media/{event.date_slug}/{media.kind}-tvw/{event.date_slug}-{media.label}-tvw",
    "required_fields": ["event.date_slug"],
}


@pytest.fixture(autouse=True)
def _issuance_off(monkeypatch):
    """Off unless a test turns it on: the deploy default."""
    monkeypatch.delenv(mp.ISSUANCE_ENV, raising=False)


async def _item(session, *, bound: bool = True) -> tuple[InfoItem, InfoSource]:
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    item = InfoItem(name="hearing", rep_fields={"event": {"date_slug": "2026_12_01"}})
    session.add_all([source, item])
    await session.flush()
    if bound:
        session.add(
            InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
        )
        await session.flush()
    return item, source


async def _assign(session, item: InfoItem) -> InfoItemRepSpec:
    spec = RepSpec(provider="gcs", name=f"spec-{ULID()}", schema_version=1, document=MEDIA_DOC)
    session.add(spec)
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime.now(UTC),
    )
    session.add(assignment)
    await session.flush()
    return assignment


def _url(item_id) -> str:
    return f"/api/v1/info-items/{item_id}/media-preservations"


async def _post(client, item_id, **body):
    body.setdefault("outputs", ["analysis-audio/1"])
    return await client.post(_url(item_id), headers=HEADERS, json=body)


def _codes(resp) -> list[str]:
    return [e.get("code") for e in resp.json()["detail"].get("errors", [])]


def _paths(resp) -> list[str]:
    return [e.get("path") for e in resp.json()["detail"].get("errors", [])]


async def _media_commands(session) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(ChangesOutboxRow)
        .where(ChangesOutboxRow.topic == "content.media")
    )


def test_the_body_takes_exactly_the_services_outputs():
    """Two lists of one vocabulary: this pins them together (CR 5)."""
    assert get_args(MediaOutputName) == mp.OUTPUTS


# ---------------------------------------------------------------------------
# POST
# ---------------------------------------------------------------------------


async def test_a_new_request_is_accepted_and_queued_while_issuance_is_off(client, session):
    item, source = await _item(session)

    resp = await _post(client, item.info_item_id)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert ULID.from_str(body["preservation_id"])
    assert body["info_item_id"] == str(item.info_item_id)
    assert body["info_source_id"] == str(source.info_source_id)
    assert body["url"] == source.url
    assert body["state"] == "queued"
    assert body["command_id"] is None
    assert body["issued_at"] is None
    assert body["destination"] is None
    assert body["outputs"] == [
        {
            "output": "analysis-audio/1",
            "status": None,
            "content_fingerprint": None,
            "uri": None,
            "public_url": None,
            "media_type": None,
            "size_bytes": None,
            "source_sha256": None,
            "method": None,
            "reason": None,
            "detail": None,
            "kept_uri": None,
        }
    ]
    assert await _media_commands(session) == 0


async def test_with_issuance_on_the_command_is_sent(client, session, monkeypatch):
    monkeypatch.setenv(mp.ISSUANCE_ENV, "1")
    item, _ = await _item(session)

    resp = await _post(client, item.info_item_id)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["state"] == "requested"
    assert body["command_id"]
    assert body["issued_at"]
    assert await _media_commands(session) == 1


async def test_a_kept_output_renders_its_stem_from_the_media_assignment(client, session):
    item, _ = await _item(session)
    assignment = await _assign(session, item)

    resp = await _post(client, item.info_item_id, outputs=["full", "audio_track"], kind="video")

    assert resp.status_code == 202, resp.text
    destination = resp.json()["destination"]
    assert destination["info_item_rep_spec_id"] == str(assignment.id)
    assert destination["stems"] == {
        "full": "media/2026_12_01/video-tvw/2026_12_01-video-tvw",
        "audio_track": "media/2026_12_01/video-tvw/2026_12_01-audio-tvw",
    }
    assert resp.json()["kind"] == "video"


async def test_a_covered_request_returns_the_existing_preservation_with_200(client, session):
    item, _ = await _item(session)
    first = await _post(client, item.info_item_id)

    again = await _post(client, item.info_item_id)

    assert again.status_code == 200, again.text
    assert again.json()["preservation_id"] == first.json()["preservation_id"]


async def test_a_missing_item_is_a_404(client):
    resp = await _post(client, ULID())

    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["kind"] == "lookup"


@pytest.mark.parametrize(
    ("body", "code", "path"),
    [
        ({"outputs": ["full"]}, "kind_required", "/kind"),
        ({"outputs": ["analysis-audio/1", "analysis-audio/1"]}, "invalid_outputs", "/outputs"),
        ({"outputs": ["audio_track"]}, "no_media_assignment", "/outputs"),
    ],
)
async def test_a_refused_request_is_a_422_naming_its_code(client, session, body, code, path):
    item, _ = await _item(session)

    resp = await _post(client, item.info_item_id, **body)

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == [code]
    assert _paths(resp) == [path]
    assert await _media_commands(session) == 0


async def test_an_item_with_no_active_source_is_a_422(client, session):
    item, _ = await _item(session, bound=False)

    resp = await _post(client, item.info_item_id)

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["no_source"]
    assert _paths(resp) == ["/info_source_id"]


async def test_a_source_on_a_suspended_host_is_a_422(client, session):
    """archiver#697: a paused or archived Domain refuses the request; nothing is written."""
    item, source = await _item(session)
    host = f"h{ULID()}.example".lower()
    session.add(Domain(name=host, is_active=False))
    source.domain_name = host
    await session.flush()

    resp = await _post(client, item.info_item_id)

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["domain_suspended"]
    assert _paths(resp) == ["/info_source_id"]
    assert host in resp.json()["detail"]["message"]
    assert await _media_commands(session) == 0


async def test_a_source_the_item_never_bound_is_a_422(client, session):
    item, _ = await _item(session)
    _, stranger = await _item(session)

    resp = await _post(client, item.info_item_id, info_source_id=str(stranger.info_source_id))

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == ["source_not_bound"]


@pytest.mark.parametrize(
    "body",
    [
        {"outputs": []},
        {"outputs": ["thumbnail"]},
        {"outputs": ["full"], "kind": "podcast"},
        {"outputs": ["analysis-audio/1"], "info_source_id": "not-a-ulid"},
        {"outputs": ["analysis-audio/1"], "surprise": True},
    ],
)
async def test_a_malformed_body_is_a_422(client, session, body):
    item, _ = await _item(session)

    resp = await client.post(_url(item.info_item_id), headers=HEADERS, json=body)

    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# GET
# ---------------------------------------------------------------------------


async def test_get_reads_back_what_the_stored_fact_reported(client, session, monkeypatch):
    monkeypatch.setenv(mp.ISSUANCE_ENV, "1")
    item, _ = await _item(session)
    created = (await _post(client, item.info_item_id)).json()
    fingerprint = "b" * 64
    await mp.apply_media_stored(
        session,
        MediaStoredEvent(
            occurred_at=datetime(2026, 12, 19, 12, 0, tzinfo=UTC),
            command_id=created["command_id"],
            url=created["url"],
            info_source_id=created["info_source_id"],
            tools={"ffmpeg": "7.1"},
            fetched=[
                {
                    "url": "https://m-download.invintus.com/x_audio.mp3",
                    "via": "invintus",
                    "sha256": SHA,
                    "size_bytes": 4096,
                    "media_type": "audio/mpeg",
                    "container_start_us": 0,
                    "duration_us": 3_600_000_000,
                    "fetched_at": datetime(2026, 12, 19, 11, 59, tzinfo=UTC),
                }
            ],
            outputs=[
                {
                    "output": "analysis-audio/1",
                    "status": "stored",
                    "content_fingerprint": fingerprint,
                    "uri": f"gs://co-gcs-replicator/blobs/{fingerprint}.bin",
                    "media_type": "audio/ogg",
                    "size_bytes": 1024,
                    "source_sha256": SHA,
                    "method": "encoded",
                }
            ],
        ),
        environ={mp.ISSUANCE_ENV: "1"},
    )
    await session.commit()

    resp = await client.get(
        f"{_url(item.info_item_id)}/{created['preservation_id']}", headers=HEADERS
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "stored"
    assert body["closed_at"]
    assert body["tools"] == {"ffmpeg": "7.1"}
    assert body["fetched"][0]["duration_us"] == 3_600_000_000
    [output] = body["outputs"]
    assert output["status"] == "stored"
    assert output["content_fingerprint"] == fingerprint
    assert output["media_type"] == "audio/ogg"
    assert output["size_bytes"] == 1024
    assert body["kind_mismatch"] is None


async def test_get_reads_back_each_outputs_kept_copy(client, session, monkeypatch):
    """archiver#700: the permanent copy's URI, as Replicator reported it."""
    monkeypatch.setenv(mp.ISSUANCE_ENV, "1")
    item, _ = await _item(session)
    await _assign(session, item)
    created = (await _post(client, item.info_item_id, outputs=["full"], kind="video")).json()
    kept = f"gs://co-gcs-replicator/blobs/{SHA}.bin"
    await mp.apply_media_stored(
        session,
        MediaStoredEvent(
            occurred_at=datetime(2026, 12, 19, 12, 0, tzinfo=UTC),
            command_id=created["command_id"],
            url=created["url"],
            info_source_id=created["info_source_id"],
            tools={},
            fetched=[],
            outputs=[
                {
                    "output": "full",
                    "status": "stored",
                    "content_fingerprint": SHA,
                    "media_type": "video/mp4",
                    "kept_uri": kept,
                }
            ],
        ),
        environ={mp.ISSUANCE_ENV: "1"},
    )
    await session.commit()

    resp = await client.get(
        f"{_url(item.info_item_id)}/{created['preservation_id']}", headers=HEADERS
    )

    assert resp.status_code == 200, resp.text
    [output] = resp.json()["outputs"]
    assert output["kept_uri"] == kept


async def test_get_names_a_kind_the_stored_bytes_contradict(client, session, monkeypatch):
    """archiver#699: flagged on read, never refused: `full` is already filed."""
    monkeypatch.setenv(mp.ISSUANCE_ENV, "1")
    item, _ = await _item(session)
    await _assign(session, item)
    created = (await _post(client, item.info_item_id, outputs=["full"], kind="video")).json()
    await mp.apply_media_stored(
        session,
        MediaStoredEvent(
            occurred_at=datetime(2026, 12, 19, 12, 0, tzinfo=UTC),
            command_id=created["command_id"],
            url=created["url"],
            info_source_id=created["info_source_id"],
            tools={},
            fetched=[],
            outputs=[{"output": "full", "status": "stored", "media_type": "audio/mpeg"}],
        ),
        environ={mp.ISSUANCE_ENV: "1"},
    )
    await session.commit()

    resp = await client.get(
        f"{_url(item.info_item_id)}/{created['preservation_id']}", headers=HEADERS
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "stored"
    assert "audio/mpeg" in body["kind_mismatch"]


async def test_get_of_a_missing_preservation_is_a_404(client, session):
    item, _ = await _item(session)

    resp = await client.get(f"{_url(item.info_item_id)}/{ULID()}", headers=HEADERS)

    assert resp.status_code == 404, resp.text
    assert resp.json()["detail"]["kind"] == "lookup"


async def test_get_of_another_items_preservation_is_a_404(client, session):
    item, _ = await _item(session)
    other, _ = await _item(session)
    created = (await _post(client, item.info_item_id)).json()

    resp = await client.get(
        f"{_url(other.info_item_id)}/{created['preservation_id']}", headers=HEADERS
    )

    assert resp.status_code == 404, resp.text
