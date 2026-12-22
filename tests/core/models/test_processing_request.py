"""ProcessingRequest and ProcessingCommand column contracts (archiver#662 slice C)."""

from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, select, text
from sqlalchemy.exc import IntegrityError
from ulid import ULID

from src.core.models import InfoSource, ProcessingCommand, ProcessingRequest

T0 = datetime(2026, 12, 19, 12, 0, tzinfo=UTC)
HEX = "a" * 64


async def _request(session, **overrides) -> ProcessingRequest:
    source = InfoSource(url=f"https://tvw.org/watch/{ULID()}", source_specs=[])
    session.add(source)
    await session.flush()
    values = dict(
        processor="audio_features",
        info_source_id=source.info_source_id,
        input_digests=[HEX],
        inputs=[{"uri": f"gs://co-gcs-replicator/blobs/{HEX}.bin", "digest": HEX}],
        spec={"algorithm_version": 1},
        spec_fingerprint="spec1:sha256:" + "b" * 64,
        media_type="audio/ogg",
        state="queued",
        created_at=T0,
    )
    values.update(overrides)
    request = ProcessingRequest(**values)
    session.add(request)
    await session.flush()
    return request


@pytest.mark.parametrize("state", ["queued", "requested", "stored", "failed", "abandoned"])
async def test_known_request_states_are_accepted(session, state):
    await _request(session, state=state)


async def test_an_unknown_request_state_is_refused(session):
    with pytest.raises(IntegrityError):
        await _request(session, state="issued")


async def test_the_processor_is_one_archiver_issues(session):
    await _request(session, processor="align", media_type=None, input_digests=[HEX, "c" * 64])
    with pytest.raises(IntegrityError):
        await _request(session, processor="extract")


async def test_a_new_request_gets_an_id_and_no_outcome(session):
    request = await _request(session)
    assert isinstance(request.request_id, ULID)
    assert request.output_digest is None
    assert request.empty is None
    assert request.closed_at is None


async def test_a_command_belongs_to_its_request(session):
    request = await _request(session, state="requested")
    command = ProcessingCommand(
        command_id=str(ULID()), request_id=request.request_id, issued_at=T0, state="requested"
    )
    session.add(command)
    await session.flush()
    assert command.attempt == 1

    await session.execute(
        delete(ProcessingRequest).where(ProcessingRequest.request_id == request.request_id)
    )
    await session.flush()
    session.expunge_all()
    gone = await session.execute(
        select(ProcessingCommand).where(ProcessingCommand.command_id == command.command_id)
    )
    assert gone.scalar_one_or_none() is None


async def test_an_unknown_command_state_is_refused(session):
    request = await _request(session)
    session.add(
        ProcessingCommand(
            command_id=str(ULID()), request_id=request.request_id, issued_at=T0, state="queued"
        )
    )
    with pytest.raises(IntegrityError):
        await session.flush()


async def test_the_cache_index_leads_with_what_every_cache_branch_filters_on(session):
    """``_cached`` filters on processor and input_digests in all three branches.

    ``spec_fingerprint`` is only the open and failed branches' match; a stored
    hit matches ``fact_spec_fingerprint``. The migration builds the test schema,
    so this reads the index the migration made.
    """
    definition = await session.scalar(
        text(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'information' "
            "AND indexname = 'ix_processing_requests_key'"
        )
    )
    assert definition is not None
    assert definition.endswith("(processor, input_digests)")


async def test_requests_are_indexed_by_their_source(session):
    """``source_views``' page and count, and the ``info_sources`` cascade, look up by it.

    ``info_source_id`` alone (archiver#690): a source holds a handful of requests,
    so the page's sort needs no index.
    """
    definition = await session.scalar(
        text(
            "SELECT indexdef FROM pg_indexes WHERE schemaname = 'information' "
            "AND indexname = 'ix_processing_requests_info_source'"
        )
    )
    assert definition is not None
    assert definition.endswith("(info_source_id)")
