"""The raw file behind a SourceRevision, once its bytes are kept (archiver#714 slice A).

A revision's ``content_*`` fields describe the *extracted text*. This is the
file it was extracted from: its digest, where the permanent copy is, its size
and type, and whether that type is what the source's URL promised.

Everything is derived on read; nothing is stored for it. The digest and
``persisted_at`` are on the revision. The URI follows from the digest (the
persist contract: record the digest, never a URL). The size is the persist
command's, because ``source_revisions`` only holds the extracted text's.
"""

from dataclasses import dataclass

from co_core.pure.extract import AMBIGUOUS_MEDIA_TYPES, extension_media_type
from co_core.pure.extract.dispatch import EXTRACTOR_BY_ESSENCE
from co_core.pure.util.media_type import media_type_essence_of
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.core.models import InfoSource, PersistCommand, SourceRevision
from src.core.replication.permanent_store import permanent_blob_uri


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
    return RevisionFile(
        content_fingerprint=digest,
        uri=permanent_blob_uri(digest),
        size_bytes=await _kept_size(session, digest),
        media_type=revision.source_media_type,
        media_type_mismatch=media_type_mismatch(source.url, revision.source_media_type),
    )


async def _kept_size(session: AsyncSession, digest: str) -> int | None:
    """The size any success reported for ``digest``.

    By digest, not by revision: bytes already kept issue no second command, so a
    revision that adopted ``persisted_at`` has none of its own.
    """
    return await session.scalar(
        select(PersistCommand.size_bytes)
        .where(
            PersistCommand.content_fingerprint == digest,
            PersistCommand.size_bytes.is_not(None),
        )
        .limit(1)
    )


def media_type_mismatch(url: str, served: str | None) -> str | None:
    """How ``served`` contradicts the kind of file ``url``'s extension names, or ``None``.

    Two types one extractor reads are one kind (``text/xml`` and RSS). A type that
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
    if essence == expected:
        return None
    extractor = EXTRACTOR_BY_ESSENCE.get(expected)
    if extractor is not None and extractor is EXTRACTOR_BY_ESSENCE.get(essence):
        return None
    return f"the URL's extension implies {expected}, but the origin served {essence}"
