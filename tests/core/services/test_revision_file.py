"""The file behind a revision: what was kept, where, and is it the right kind (archiver#714)."""

from datetime import UTC, datetime

import pytest

from src.core.models import InfoSource, PersistCommand, SourceRevision
from src.core.services.revision_file import (
    load_revision_file,
    load_revision_files,
    media_type_mismatch,
)

DIGEST = "d" * 64
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
PERSISTED_AT = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


async def _revision(
    session,
    *,
    url: str = "https://example.com/agenda.pdf",
    served: str | None = "application/pdf",
    digest: str | None = DIGEST,
    persisted_at: datetime | None = PERSISTED_AT,
    fp: str = "a",
) -> SourceRevision:
    source = InfoSource(url=url, source_specs=[])
    session.add(source)
    await session.flush()
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + fp * 64,
        captured_at=datetime.now(UTC),
        content_size_bytes=11,
        content_media_type="text/plain; charset=utf-8",
        source_media_type=served,
        blob_fingerprint=digest,
        persisted_at=persisted_at,
    )
    session.add(revision)
    await session.flush()
    return revision


async def _persist_command(session, revision, *, state="persisted", size_bytes=2048, cid="p-1"):
    session.add(
        PersistCommand(
            command_id=cid,
            source_revision_id=revision.source_revision_id,
            content_fingerprint=revision.blob_fingerprint,
            blob_uri=f"gs://co-gcs-blobs/blobs/{revision.blob_fingerprint}.bin",
            media_type="application/pdf",
            state=state,
            size_bytes=size_bytes,
        )
    )
    await session.flush()


# --- load_revision_file ---


@pytest.mark.asyncio
async def test_a_kept_revision_names_the_raw_file_not_the_extracted_text(session):
    revision = await _revision(session)
    await _persist_command(session, revision)

    file = await load_revision_file(session, revision)

    assert file.content_fingerprint == DIGEST
    assert file.uri == f"gs://co-gcs-replicator/blobs/{DIGEST}.bin"
    assert file.size_bytes == 2048  # the revision's own 11 is the extracted text's
    assert file.media_type == "application/pdf"
    assert file.media_type_mismatch is None


@pytest.mark.asyncio
async def test_many_revisions_load_as_each_would_alone(session):
    kept = await _revision(session, fp="1")
    await _persist_command(session, kept)
    unsized = await _revision(session, fp="2", digest="e" * 64, served="text/html")
    unkept = await _revision(session, fp="3", digest="f" * 64, persisted_at=None)
    ids = [r.source_revision_id for r in (kept, unsized, unkept)]

    files = await load_revision_files(session, [*ids, ids[0]])

    assert files == {
        kept.source_revision_id: await load_revision_file(session, kept),
        unsized.source_revision_id: await load_revision_file(session, unsized),
    }
    assert files[unsized.source_revision_id].media_type_mismatch
    assert await load_revision_files(session, []) == {}


@pytest.mark.asyncio
async def test_no_file_until_the_bytes_are_kept(session):
    revision = await _revision(session, persisted_at=None)
    await _persist_command(session, revision, state="requested", size_bytes=None)

    assert await load_revision_file(session, revision) is None


@pytest.mark.asyncio
async def test_no_file_without_a_raw_digest(session):
    revision = await _revision(session, digest=None, persisted_at=None)

    assert await load_revision_file(session, revision) is None


@pytest.mark.asyncio
async def test_size_is_the_digests_whichever_revision_occasioned_the_persist(session):
    """Bytes already kept issue no second command, so this revision has none of its own."""
    first = await _revision(session)
    await _persist_command(session, first)
    second = await _revision(session, url="https://example.com/copy.pdf", fp="b")

    assert (await load_revision_file(session, second)).size_bytes == 2048


@pytest.mark.asyncio
async def test_a_failed_command_beside_the_success_does_not_hide_the_size(session):
    revision = await _revision(session)
    await _persist_command(session, revision, state="failed", size_bytes=None, cid="p-0")
    await _persist_command(session, revision)

    assert (await load_revision_file(session, revision)).size_bytes == 2048


@pytest.mark.asyncio
async def test_a_kept_file_of_the_wrong_kind_is_flagged_from_the_source_url(session):
    revision = await _revision(session, served="text/html")

    file = await load_revision_file(session, revision)

    assert file.media_type == "text/html"
    assert "application/pdf" in file.media_type_mismatch
    assert "text/html" in file.media_type_mismatch


# --- media_type_mismatch ---


@pytest.mark.parametrize(
    ("url", "served", "expected"),
    [
        ("https://e.com/a.pdf", "text/html", "application/pdf"),
        ("https://e.com/A.PDF?v=2#p1", "text/html; charset=utf-8", "application/pdf"),
        ("https://e.com/feed.xml", "text/html", "application/xml"),
        ("https://e.com/a.pdf", "image/png", "application/pdf"),
        # An unknown type falls back to the HTML extractor; that isn't HTML.
        ("https://e.com/a.html", "image/png", "text/html"),
        ("https://e.com/a.docx", "text/html", DOCX),
        ("https://e.com/a.docx", "application/pdf", DOCX),
        # Office files are zips; a zip isn't an Office file.
        ("https://e.com/a.zip", DOCX, "application/zip"),
        ("https://e.com/a.doc", "application/zip", "application/msword"),
        ("https://e.com/a.jpg", "image/png", "image/jpeg"),
        ("https://e.com/a.pdf", "application/vnd.ms-excel", "application/pdf"),
        ("https://e.com/a.docx", "application/vnd.ms-excel", DOCX),
    ],
)
def test_mismatch_names_both_types(url, served, expected):
    message = media_type_mismatch(url, served)

    assert expected in message
    assert served.split(";")[0] in message


@pytest.mark.parametrize(
    ("url", "served"),
    [
        ("https://e.com/a.pdf", "application/pdf"),
        ("https://e.com/a.pdf", "Application/PDF; charset=binary"),
        # The same extractor reads both.
        ("https://e.com/feed.xml", "text/xml"),
        ("https://e.com/feed.rss", "application/xml"),
        ("https://e.com/a.html", "application/xhtml+xml"),
        ("https://e.com/a.pdf", "application/x-pdf"),
        ("https://e.com/a.csv", "application/csv"),
        ("https://e.com/a.docx", DOCX),
        # Another name for the same type.
        ("https://e.com/a.zip", "application/x-zip-compressed"),
        ("https://e.com/a.zip", "application/x-zip"),
        ("https://e.com/a.jpg", "image/jpg"),
        ("https://e.com/a.doc", "application/vnd.ms-word"),
        # Office files are zips, and some servers say only that.
        ("https://e.com/a.docx", "application/zip"),
        ("https://e.com/a.pptx", "application/x-zip-compressed"),
        ("https://e.com/a.xlsx", "application/zip"),
        # What servers commonly send for any spreadsheet.
        ("https://e.com/a.csv", "application/vnd.ms-excel"),
        ("https://e.com/a.xlsx", "application/vnd.ms-excel"),
        # Names no kind, so it contradicts none.
        ("https://e.com/a.pdf", "application/force-download"),
        ("https://e.com/a.pdf", "application/octet-stream"),
        ("https://e.com/a.pdf", "text/plain"),
        ("https://e.com/a.pdf", None),
        ("https://e.com/a.pdf", ""),
        # The URL implies nothing.
        ("https://e.com/agenda", "text/html"),
        ("https://e.com/page.aspx", "application/pdf"),
    ],
)
def test_no_mismatch(url, served):
    assert media_type_mismatch(url, served) is None


def test_two_types_with_no_extractor_are_not_one_kind():
    """co-core names these extensions, but no extractor reads the types (cannobserv#914)."""
    message = media_type_mismatch("https://e.com/a.docx", "image/png")

    assert DOCX in message and "image/png" in message
