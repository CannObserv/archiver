"""The archiver#709 ``media_outputs.kept_uri`` backfill (``709c4e8a1d36``).

Six kept outputs were stored before option D (archiver#700), so no fact named
their permanent copies. Replicator made the copies (replicator#406) and reported
each in a manifest; the migration records them. It fills a null on a kept output
with a listed fingerprint, and nothing else: a recorded ``kept_uri``, an
``analysis-audio/1`` row and an unlisted fingerprint stay as they are.

Drives the migration module's ``upgrade()`` under a real ``MigrationContext``
rather than re-typing its SQL, as the archiver#293 backfill test does.
"""

import importlib.util
import logging
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker

from src.core.models import InfoItem, InfoSource, MediaOutput, MediaPreservation

_MIGRATION = (
    Path(__file__).parent.parent.parent
    / "alembic"
    / "versions"
    / "709c4e8a1d36_backfill_media_kept_uri_709.py"
)

# Two of the manifest's lines, typed here so the test does not take its
# expectation from the migration.
_VIDEO = "6c4f3c8e52a43d31353179b7b45e61df2ba4f812c52a8fcc48c909c5a4aa614c"
_VIDEO_KEPT = (
    "gs://co-gcs-replicator/blobs/"
    "6c4f3c8e52a43d31353179b7b45e61df2ba4f812c52a8fcc48c909c5a4aa614c.bin"
)
_TRACK = "584ce9048fca812ecbf5396fe757add836d239e75ab04adc482e52b87f45a036"
_TRACK_KEPT = (
    "gs://co-gcs-replicator/blobs/"
    "584ce9048fca812ecbf5396fe757add836d239e75ab04adc482e52b87f45a036.bin"
)
_UNLISTED = "0" * 64


def _load_migration():
    spec = importlib.util.spec_from_file_location("_backfill_media_kept_uri", _MIGRATION)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def session_factory(test_engine):
    return async_sessionmaker(bind=test_engine, expire_on_commit=False)


@pytest.fixture(autouse=True)
async def clean_media(test_engine):
    async def _clean():
        async with test_engine.begin() as conn:
            # Cascades to media_preservations, media_commands and media_outputs.
            await conn.execute(text("DELETE FROM information.info_items"))
            await conn.execute(text("DELETE FROM information.info_sources"))

    await _clean()
    yield
    await _clean()


async def _run(test_engine, step: str = "upgrade") -> None:
    module = _load_migration()

    def _apply(sync_conn):
        context = MigrationContext.configure(sync_conn)
        with Operations.context(context):
            getattr(module, step)()

    async with test_engine.begin() as conn:
        await conn.run_sync(_apply)


async def _store(session_factory, *outputs: tuple[str, str, str | None]) -> None:
    """One stored preservation per ``(output, content_fingerprint, kept_uri)``."""
    async with session_factory() as s:
        item = InfoItem(name="hearing")
        source = InfoSource(url="https://example.test/hearing", source_specs=[])
        s.add_all([item, source])
        await s.flush()
        for output, fingerprint, kept_uri in outputs:
            preservation = MediaPreservation(
                info_item_id=item.info_item_id,
                info_source_id=source.info_source_id,
                url=source.url,
                outputs=[output],
                state="stored",
            )
            s.add(preservation)
            await s.flush()
            s.add(
                MediaOutput(
                    preservation_id=preservation.preservation_id,
                    output=output,
                    status="stored",
                    content_fingerprint=fingerprint,
                    kept_uri=kept_uri,
                )
            )
        await s.commit()


async def _kept(session_factory) -> dict[tuple[str, str], str | None]:
    async with session_factory() as s:
        rows = await s.execute(
            text("SELECT output, content_fingerprint, kept_uri FROM information.media_outputs")
        )
        return {(output, fingerprint): kept for output, fingerprint, kept in rows}


def test_the_six_pairs_are_the_permanent_stores_layout():
    """Each URI was copied from the manifest; a slip in one half shows here."""
    pairs = _load_migration().KEPT_URIS

    assert len(pairs) == len({fingerprint for fingerprint, _ in pairs}) == 6
    for fingerprint, kept_uri in pairs:
        assert len(fingerprint) == 64
        assert kept_uri == f"gs://co-gcs-replicator/blobs/{fingerprint}.bin"


@pytest.mark.asyncio
async def test_a_listed_kept_output_gets_its_copy(test_engine, session_factory):
    await _store(session_factory, ("full", _VIDEO, None), ("audio_track", _TRACK, None))

    await _run(test_engine)

    assert await _kept(session_factory) == {
        ("full", _VIDEO): _VIDEO_KEPT,
        ("audio_track", _TRACK): _TRACK_KEPT,
    }


@pytest.mark.asyncio
async def test_every_listed_fingerprint_is_filled_and_counted(test_engine, session_factory, caplog):
    """Production's shape: all six, and the count the deploy's output shows."""
    pairs = _load_migration().KEPT_URIS
    await _store(session_factory, *(("audio_rendition", fp, None) for fp, _ in pairs))

    with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
        await _run(test_engine)

    assert await _kept(session_factory) == {("audio_rendition", fp): uri for fp, uri in pairs}
    assert "archiver#709: recorded kept_uri on 6 media output(s)" in caplog.text


@pytest.mark.asyncio
async def test_nothing_else_is_touched(test_engine, session_factory):
    """A recorded URI, ``analysis-audio/1``, and a fingerprint not in the manifest."""
    before = {
        ("full", _VIDEO): "gs://elsewhere/blobs/reported.bin",
        ("analysis-audio/1", _TRACK): None,
        ("full", _UNLISTED): None,
    }
    await _store(session_factory, *((o, fp, kept) for (o, fp), kept in before.items()))

    await _run(test_engine)

    assert await _kept(session_factory) == before


@pytest.mark.asyncio
async def test_a_second_run_and_a_downgrade_change_nothing(test_engine, session_factory, caplog):
    await _store(session_factory, ("full", _VIDEO, None))
    await _run(test_engine)
    first = await _kept(session_factory)

    with caplog.at_level(logging.INFO, logger="alembic.runtime.migration"):
        await _run(test_engine)
    await _run(test_engine, "downgrade")

    assert "recorded kept_uri on 0 media output(s)" in caplog.text
    assert await _kept(session_factory) == first == {("full", _VIDEO): _VIDEO_KEPT}
