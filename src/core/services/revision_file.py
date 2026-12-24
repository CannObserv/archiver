"""The raw file behind a SourceRevision, once its bytes are kept (archiver#714 slice A).

A revision's ``content_*`` fields describe the *extracted text*. This is the
file it was extracted from: its digest, where the permanent copy is, its size
and type, and whether that type is what the source's URL promised.

Everything is derived on read; nothing is stored for it. The digest and
``persisted_at`` are on the revision. The URI follows from the digest (the
persist contract: record the digest, never a URL). The size is the persist
command's, because ``source_revisions`` only holds the extracted text's.
"""

from collections.abc import Collection
from dataclasses import dataclass

from co_core.pure.extract import AMBIGUOUS_MEDIA_TYPES, extension_media_type
from co_core.pure.extract.dispatch import EXTRACTOR_BY_ESSENCE
from co_core.pure.util.media_type import media_type_essence_of
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.core.models import InfoSource, PersistCommand, SourceRevision
from src.core.replication.permanent_store import permanent_blob_uri

# Other names servers send for a type ``extension_media_type`` returns. co-core has no
# extractor for these types, so its map can't say they are one kind (cannobserv#914).
_OTHER_NAMES = {
    "application/x-zip-compressed": "application/zip",
    "application/x-zip": "application/zip",
    "application/vnd.ms-word": "application/msword",
    "image/jpg": "image/jpeg",
}
_OOXML_PREFIX = "application/vnd.openxmlformats-officedocument."
# Servers commonly send the old Excel type for these too.
_SPREADSHEETS = frozenset({"text/csv", f"{_OOXML_PREFIX}spreadsheetml.sheet"})


@dataclass(frozen=True, slots=True)
class RevisionFile:
    """A kept raw file. ``content_fingerprint`` is bare hex, over the raw bytes."""

    content_fingerprint: str
    uri: str
    size_bytes: int | None
    media_type: str | None
    media_type_mismatch: str | None


async def load_revision_file(
    session: AsyncSession, revision: SourceRevision
) -> RevisionFile | None:
    """The file kept for ``revision``, or ``None`` while its bytes aren't known to be kept."""
    digest = revision.blob_fingerprint
    if digest is None or revision.persisted_at is None:
        return None
    source = await session.get_one(InfoSource, revision.info_source_id)
    sizes = await _kept_sizes(session, [digest])
    return _file(digest, source.url, revision.source_media_type, sizes.get(digest))


async def load_revision_files(
    session: AsyncSession, revision_ids: Collection[ULID]
) -> dict[ULID, RevisionFile]:
    """:func:`load_revision_file` for many, in two queries. One with no kept file is absent."""
    if not revision_ids:
        return {}
    rows = (
        (
            await session.execute(
                select(
                    SourceRevision.source_revision_id,
                    SourceRevision.blob_fingerprint,
                    InfoSource.url,
                    SourceRevision.source_media_type,
                )
                .join(InfoSource, InfoSource.info_source_id == SourceRevision.info_source_id)
                .where(
                    SourceRevision.source_revision_id.in_(set(revision_ids)),
                    SourceRevision.blob_fingerprint.is_not(None),
                    SourceRevision.persisted_at.is_not(None),
                )
            )
        )
        .tuples()
        .all()
    )
    sizes = await _kept_sizes(session, {digest for _, digest, _, _ in rows})
    return {
        revision_id: _file(digest, url, served, sizes.get(digest))
        for revision_id, digest, url, served in rows
    }


def _file(digest: str, url: str, served: str | None, size_bytes: int | None) -> RevisionFile:
    return RevisionFile(
        content_fingerprint=digest,
        uri=permanent_blob_uri(digest),
        size_bytes=size_bytes,
        media_type=served,
        media_type_mismatch=media_type_mismatch(url, served),
    )


async def _kept_sizes(session: AsyncSession, digests: Collection[str]) -> dict[str, int]:
    """The size a success reported for each digest; one never reported is absent.

    By digest, not by revision: bytes already kept issue no second command, so a
    revision that adopted ``persisted_at`` has none of its own.
    """
    rows = await session.execute(
        select(PersistCommand.content_fingerprint, func.max(PersistCommand.size_bytes))
        .where(
            PersistCommand.content_fingerprint.in_(digests),
            PersistCommand.size_bytes.is_not(None),
        )
        .group_by(PersistCommand.content_fingerprint)
    )
    return dict(rows.tuples().all())


def media_type_mismatch(url: str, served: str | None) -> str | None:
    """How ``served`` contradicts the kind of file ``url``'s extension names, or ``None``.

    Two types one extractor reads are one kind (``text/xml`` and RSS), and so are two
    names of one type (``image/jpg``). A ``.docx``, ``.pptx`` or ``.xlsx`` served as a
    zip is one, so it passes; a different zip at that address passes too. So does a
    ``.csv`` or ``.xlsx`` served as ``application/vnd.ms-excel``, and with it an old
    ``.xls`` file at that address. A type that
    names no kind (absent, ``application/octet-stream``, ``text/plain``) and a URL
    whose extension implies none contradict nothing.

    Looked up in the extractor map rather than through ``extractor_for_essence``,
    whose HTML default would read an image at a ``.html`` URL as HTML. Two types
    missing from the map share nothing, so they are not one kind.
    """
    expected = extension_media_type(url)
    essence = media_type_essence_of(served)
    if expected is None or not essence or essence in AMBIGUOUS_MEDIA_TYPES:
        return None
    kind = _OTHER_NAMES.get(essence, essence)
    if kind == expected:
        return None
    if kind == "application/zip" and expected.startswith(_OOXML_PREFIX):
        return None
    if kind == "application/vnd.ms-excel" and expected in _SPREADSHEETS:
        return None
    extractor = EXTRACTOR_BY_ESSENCE.get(expected)
    if extractor is not None and extractor is EXTRACTOR_BY_ESSENCE.get(essence):
        return None
    return f"the URL's extension implies {expected}, but the origin served {essence}"
