"""Processing requests over the API (archiver#662 slice C).

``POST /processing-requests`` asks Archiver to run ``audio_features`` or ``align``
over inputs it recorded: **202** with a new request, **200** with one that already
answers (the cache). ``GET /processing-requests/{request_id}`` reads it back, with a
stored JSON output (an alignment) inline when the reader can fetch it.
"""

import json
from datetime import UTC, datetime
from typing import get_args

import pytest
from co_core.pure.align.models import (
    ALIGNMENT_MEDIA_TYPE,
    ANALYSIS_AUDIO_MEDIA_TYPE,
    AUDIO_ENVELOPE_MEDIA_TYPE,
)
from co_core.pure.align.spec import AlignSpec, FeaturesSpec
from co_core.pure.models.changes import ProcessingFailedEvent
from co_core.pure.util.hashing import sha256
from sqlalchemy import func, select
from ulid import ULID

from src.api.schemas.processing_request import ProcessorName
from src.core import alignment_reader
from src.core.alignment_reader import AlignmentReader
from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoSource,
    MediaOutput,
    MediaPreservation,
    ProcessingRequest,
)
from src.core.services import processing_requests as pr
from tests.core.test_capture_reader import FakeBlob, FakeStorage

HEADERS = {"X-API-Key": "test-secret-key"}
URL = "/api/v1/processing-requests"
ANALYSIS = "a" * 64
SEGMENTS = {"segments": [{"key": "s1", "start_us": 0, "end_us": 60_000_000}]}
ALIGNMENT = {"segments": [{"key": "s1", "offset_us": 1_250_000}]}
ALIGNMENT_BYTES = json.dumps(ALIGNMENT).encode()
ALIGNMENT_HEX = sha256(ALIGNMENT_BYTES)


@pytest.fixture(autouse=True)
def _issuance_off(monkeypatch):
    """Off unless a test turns it on: the deploy default."""
    monkeypatch.delenv(pr.ISSUANCE_ENV, raising=False)


@pytest.fixture(autouse=True)
def _no_reader():
    alignment_reader.bind(None)
    yield
    alignment_reader.bind(None)


async def _analysis_copy(session, digest: str = ANALYSIS) -> InfoSource:
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    item = InfoItem(name="hearing", rep_fields={})
    session.add_all([source, item])
    await session.flush()
    preservation = MediaPreservation(
        info_item_id=item.info_item_id,
        info_source_id=source.info_source_id,
        url=source.url,
        outputs=["analysis-audio/1"],
        state="stored",
    )
    session.add(preservation)
    await session.flush()
    session.add(
        MediaOutput(
            preservation_id=preservation.preservation_id,
            output="analysis-audio/1",
            status="stored",
            content_fingerprint=digest,
            # Where Replicator reported it: the input is sent as this URI (archiver#698).
            uri=f"gs://co-gcs-replicator/blobs/{digest}.bin",
            media_type=ANALYSIS_AUDIO_MEDIA_TYPE,
        )
    )
    await session.flush()
    return source


async def _stored(
    session,
    *,
    processor: str = "align",
    digest: str = ALIGNMENT_HEX,
    media_type: str = ALIGNMENT_MEDIA_TYPE,
    size: int = len(ALIGNMENT_BYTES),
    empty: bool = False,
) -> ProcessingRequest:
    """A request whose output is stored, as the fact path leaves it."""
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    session.add(source)
    await session.flush()
    request = ProcessingRequest(
        processor=processor,
        info_source_id=source.info_source_id,
        input_digests=["c" * 64, "d" * 64],
        inputs=[],
        spec=AlignSpec.model_validate(SEGMENTS).to_spec(),
        spec_fingerprint=AlignSpec.model_validate(SEGMENTS).fingerprint(),
        state="stored",
        empty=empty,
        output_digest=None if empty else f"sha256:{digest}",
        output_uri=None if empty else f"gs://co-gcs-processor/blobs/{digest}.bin",
        output_size_bytes=0 if empty else size,
        output_media_type=media_type,
        processor_version="0.54.10+1",
        fact_spec_fingerprint=AlignSpec.model_validate(SEGMENTS).fingerprint(),
        spec_schema_version=1,
    )
    session.add(request)
    await session.flush()
    return request


async def _post(client, **body):
    body.setdefault("processor", "audio_features")
    body.setdefault("inputs", [ANALYSIS])
    return await client.post(URL, headers=HEADERS, json=body)


def _codes(resp) -> list[str]:
    return [e.get("code") for e in resp.json()["detail"].get("errors", [])]


def _paths(resp) -> list[str]:
    return [e.get("path") for e in resp.json()["detail"].get("errors", [])]


async def _process_commands(session) -> int:
    return await session.scalar(
        select(func.count())
        .select_from(ChangesOutboxRow)
        .where(ChangesOutboxRow.topic == "content.process")
    )


def test_the_body_takes_exactly_the_services_processors():
    assert get_args(ProcessorName) == pr.PROCESSORS


# --- POST ---


async def test_a_new_request_is_accepted_and_queued_while_issuance_is_off(client, session):
    source = await _analysis_copy(session)

    resp = await _post(client)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert ULID.from_str(body["request_id"])
    assert body["processor"] == "audio_features"
    assert body["info_source_id"] == str(source.info_source_id)
    assert body["inputs"] == [
        {"uri": f"gs://co-gcs-replicator/blobs/{ANALYSIS}.bin", "digest": ANALYSIS}
    ]
    assert body["spec"] == FeaturesSpec().to_spec()
    assert body["spec_fingerprint"] == FeaturesSpec().fingerprint()
    assert body["media_type"] == ANALYSIS_AUDIO_MEDIA_TYPE
    assert body["state"] == "queued"
    assert body["command_id"] is None
    assert body["attempt"] is None
    assert body["output"] is None
    assert body["output_inline"] is None
    assert body["output_inline_reason"] is None
    assert await _process_commands(session) == 0


async def test_with_issuance_on_the_command_is_sent(client, session, monkeypatch):
    monkeypatch.setenv(pr.ISSUANCE_ENV, "1")
    await _analysis_copy(session)

    resp = await _post(client)

    assert resp.status_code == 202, resp.text
    body = resp.json()
    assert body["state"] == "requested"
    assert body["command_id"]
    assert body["attempt"] == 1
    assert await _process_commands(session) == 1


async def test_a_repeat_is_answered_by_the_same_request(client, session):
    await _analysis_copy(session)
    first = await _post(client)

    again = await _post(client, spec={"algorithm_version": 1})

    assert again.status_code == 200, again.text
    assert again.json()["request_id"] == first.json()["request_id"]


@pytest.mark.parametrize(
    ("reason", "processor_version", "status"),
    [
        ("extraction_error", "0.54.13+1", 200),  # a verdict (archiver#704)
        ("attempts_exhausted", "0.54.13+1", 202),  # a give-up
        ("extraction_error", None, 202),  # pre-split: may be a give-up (archiver#694)
    ],
)
async def test_a_repeat_after_a_failure_is_answered_only_by_a_verdict(
    client, session, monkeypatch, reason, processor_version, status
):
    monkeypatch.setenv(pr.ISSUANCE_ENV, "1")
    await _analysis_copy(session)
    first = (await _post(client)).json()
    await pr.apply_processing_failed(
        session,
        ProcessingFailedEvent(
            occurred_at=datetime(2026, 12, 21, 12, 0, tzinfo=UTC),
            command_id=first["command_id"],
            info_source_id=str(ULID()),
            reason=reason,
            terminal=True,
            processor_version=processor_version,
        ),
        environ={pr.ISSUANCE_ENV: "1"},
    )
    await session.commit()

    again = await _post(client)

    assert again.status_code == status, again.text
    assert (again.json()["request_id"] == first["request_id"]) is (status == 200)


@pytest.mark.parametrize(
    ("body", "code", "path"),
    [
        ({"inputs": ["f" * 64]}, "unknown_input", "/inputs"),
        ({"inputs": [ANALYSIS, ANALYSIS]}, "invalid_inputs", "/inputs"),
        ({"inputs": ["nope"]}, "invalid_inputs", "/inputs"),
        ({"spec": {"knob": 1}}, "invalid_spec", "/spec"),
        ({"processor": "align", "inputs": [ANALYSIS]}, "invalid_inputs", "/inputs"),
    ],
)
async def test_a_refusal_names_its_code_and_field(client, session, body, code, path):
    await _analysis_copy(session)

    resp = await _post(client, **body)

    assert resp.status_code == 422, resp.text
    assert _codes(resp) == [code]
    assert _paths(resp) == [path]


@pytest.mark.parametrize("processor", ["extract", "transcribe"])
async def test_only_the_media_processors_are_accepted(client, session, processor):
    resp = await _post(client, processor=processor)
    assert resp.status_code == 422, resp.text


async def test_an_unknown_body_field_is_refused(client, session):
    resp = await _post(client, input_uri="gs://co-gcs-blobs/blobs/x.bin")
    assert resp.status_code == 422, resp.text


# --- GET ---


async def test_a_stored_alignment_is_returned_inline(client, session):
    request = await _stored(session)
    uri = f"gs://co-gcs-processor/blobs/{ALIGNMENT_HEX}.bin"
    alignment_reader.bind(AlignmentReader(FakeStorage({uri: FakeBlob(ALIGNMENT_BYTES)})))

    resp = await client.get(f"{URL}/{request.request_id}", headers=HEADERS)

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["state"] == "stored"
    assert body["output"] == {
        "empty": False,
        "digest": f"sha256:{ALIGNMENT_HEX}",
        "uri": uri,
        "size_bytes": len(ALIGNMENT_BYTES),
        "media_type": ALIGNMENT_MEDIA_TYPE,
        "processor_version": "0.54.10+1",
        "spec_fingerprint": AlignSpec.model_validate(SEGMENTS).fingerprint(),
        "spec_schema_version": 1,
    }
    assert body["output_inline"] == ALIGNMENT
    assert body["output_inline_reason"] is None


async def test_an_envelope_is_described_not_inlined(client, session):
    request = await _stored(
        session, processor="audio_features", digest="e" * 64, media_type=AUDIO_ENVELOPE_MEDIA_TYPE
    )
    resp = await client.get(f"{URL}/{request.request_id}", headers=HEADERS)
    body = resp.json()
    assert body["output"]["media_type"] == AUDIO_ENVELOPE_MEDIA_TYPE
    assert body["output_inline"] is None
    assert body["output_inline_reason"] == "not_json"


async def test_without_a_reader_the_alignment_is_described(client, session):
    request = await _stored(session)
    resp = await client.get(f"{URL}/{request.request_id}", headers=HEADERS)
    assert resp.json()["output_inline"] is None
    assert resp.json()["output_inline_reason"] == "reader_not_configured"


async def test_a_large_alignment_is_described_without_a_read(client, session):
    request = await _stored(session, size=2 * 1024 * 1024)
    storage = FakeStorage()
    alignment_reader.bind(AlignmentReader(storage))

    resp = await client.get(f"{URL}/{request.request_id}", headers=HEADERS)

    assert resp.json()["output_inline_reason"] == "too_large"
    assert storage.gets == []


async def test_an_unreadable_alignment_is_described(client, session):
    request = await _stored(session)
    alignment_reader.bind(AlignmentReader(FakeStorage()))  # nothing stored there
    resp = await client.get(f"{URL}/{request.request_id}", headers=HEADERS)
    assert resp.status_code == 200
    assert resp.json()["output_inline"] is None
    assert resp.json()["output_inline_reason"] == "unavailable"


async def test_an_empty_outcome_has_nothing_to_inline(client, session):
    request = await _stored(session, empty=True)
    resp = await client.get(f"{URL}/{request.request_id}", headers=HEADERS)
    body = resp.json()
    assert body["output"]["empty"] is True
    assert body["output"]["digest"] is None
    assert body["output_inline"] is None
    assert body["output_inline_reason"] is None


async def test_an_unknown_request_is_404(client, session):
    resp = await client.get(f"{URL}/{ULID()}", headers=HEADERS)
    assert resp.status_code == 404


async def test_a_malformed_id_is_422(client, session):
    resp = await client.get(f"{URL}/not-a-ulid", headers=HEADERS)
    assert resp.status_code == 422
