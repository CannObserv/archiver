"""Reading a processing output inline from the processor bucket (archiver#662 slice C).

``GET /api/v1/processing-requests/{id}`` returns a stored JSON output (``align``'s
alignment, ``application/vnd.cannobserv.alignment+json``) in its body, so a client
needs no bucket access of its own. The capture reader's guards
(``src.core.capture_reader``), for that one object:

- **The output's own address only**: ``gs://co-gcs-processor/blobs/<hex>.bin``
  for its ``output_digest``, compared whole. Archiver's ``content.blobs``
  boundary is unqualified, so anything else is unavailable without a request.
- **Capped at 1 MiB** (``MAX_INLINE_BYTES``): the object's ``size`` is checked
  first and the download is ranged. Larger outputs are described, not inlined.
- **Hash-checked** against ``output_digest``, then parsed as JSON.
- **Off the loop**: the SDK is synchronous; ``read_output`` runs it in a thread.

**The identity** is its own unit credential, ``alignment-reader``
(``LoadCredential=`` with an empty ``SetCredential=`` fallback), the service
account ``archiver-alignment-reader`` holding ``objectViewer`` on
``co-gcs-processor``. Never the processor-text reader's: one key per reader, so
either can be revoked alone. No credential file is dormant; an empty or unusable
one is a WARNING. Either way the response describes the output: degrade, don't
refuse.
"""

import asyncio
import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from co_core.pure.util.blobstore import gcs_uri
from co_core.pure.util.hashing import bare_sha256, sha256
from google.api_core.exceptions import NotFound
from google.cloud import storage
from google.oauth2 import service_account

from src.core.logging import get_logger

logger = get_logger(__name__)

#: Processor's output store.
PROCESSOR_BUCKET = "co-gcs-processor"
#: The largest output returned inline.
MAX_INLINE_BYTES = 1024 * 1024
#: The ``LoadCredential=`` name ``deploy/archiver.service`` gives the key.
CREDENTIAL_NAME = "alignment-reader"
#: Where the unit loads it from.
CREDENTIAL_FILE = "/etc/archiver/alignment-reader.json"
#: Seconds for one metadata read or one download.
TIMEOUT_SECONDS = 30.0

_bound: "AlignmentReader | None" = None


class OutputUnavailable(Exception):
    """An output that can't be returned inline, with the reason."""


def output_address(digest: str) -> str | None:
    """Where Processor stores the output ``digest`` (``sha256:<hex>``), or ``None``."""
    try:
        return gcs_uri(PROCESSOR_BUCKET, bare_sha256(digest))
    except (TypeError, ValueError):
        return None


@dataclass
class AlignmentReader:
    """One process's read access to processing outputs. Built by the lifespan, closed by it."""

    client: Any  # google.cloud.storage.Client
    max_bytes: int = MAX_INLINE_BYTES

    def __repr__(self) -> str:
        return f"AlignmentReader(bucket={PROCESSOR_BUCKET!r}, max_bytes={self.max_bytes})"

    def read(self, uri: str | None, digest: str) -> Any:
        """One output: address-checked, size-checked, read, hash-checked, parsed. Blocking."""
        data = self.read_bytes(uri, digest)
        try:
            return json.loads(data)
        except ValueError as e:
            raise OutputUnavailable("output is not JSON") from e

    def read_bytes(self, uri: str | None, digest: str) -> bytes:
        """One output's bytes: address-checked, size-checked, read, hash-checked. Blocking."""
        address = output_address(digest)
        if address is None or uri != address:
            raise OutputUnavailable("not the output's address")
        name = address.removeprefix(f"gs://{PROCESSOR_BUCKET}/")
        try:
            blob = self.client.bucket(PROCESSOR_BUCKET).get_blob(name, timeout=TIMEOUT_SECONDS)
            if blob is not None and blob.size is not None and blob.size > self.max_bytes:
                raise OutputUnavailable("output too large to inline")
            data = (
                blob.download_as_bytes(end=self.max_bytes, checksum=None, timeout=TIMEOUT_SECONDS)
                if blob is not None
                else None
            )
        except OutputUnavailable:
            raise
        except NotFound:
            data = None
        except Exception as e:  # google.auth and google.api_core raise their own trees
            logger.warning(
                "processing output unreadable",
                extra={"uri": uri, "error_type": type(e).__name__},
            )
            raise OutputUnavailable("output unreadable") from e
        if data is None:
            logger.info("processing output not found", extra={"uri": uri})
            raise OutputUnavailable("output not found")
        if len(data) > self.max_bytes:
            raise OutputUnavailable("output too large to inline")
        if sha256(data) != bare_sha256(digest):
            logger.warning("processing output failed its hash check", extra={"uri": uri})
            raise OutputUnavailable("output failed its hash check")
        return data

    def close(self) -> None:
        self.client.close()


def _storage_client(*, info: dict[str, Any]) -> Any:
    """A client authenticated as the key's service account and nothing else."""
    credentials = service_account.Credentials.from_service_account_info(info)
    return storage.Client(project=info.get("project_id"), credentials=credentials)


def _credential_path(environ: Mapping[str, str]) -> Path | None:
    directory = environ.get("CREDENTIALS_DIRECTORY", "").strip()
    return Path(directory) / CREDENTIAL_NAME if directory else None


def alignment_reader_from_environ(
    environ: Mapping[str, str] = os.environ,
) -> tuple[AlignmentReader | None, str | None]:
    """The reader, or ``None`` and why. Never raises; the why never quotes the key.

    Builds a client but makes no request: an outage must not stop a start.
    """
    path = _credential_path(environ)
    if path is None or not path.exists():
        return None, f"no {CREDENTIAL_NAME} credential"
    try:
        raw = path.read_text().strip()
    except (OSError, ValueError):
        raw = ""
    if not raw:
        return None, f"empty {CREDENTIAL_NAME} credential"
    try:
        client = _storage_client(info=json.loads(raw))
    except Exception as e:
        return None, f"unusable {CREDENTIAL_NAME} credential ({type(e).__name__})"
    return AlignmentReader(client), None


def announced_alignment_reader(
    environ: Mapping[str, str] = os.environ,
) -> AlignmentReader | None:
    """The process's reader, or ``None``, saying which once: the lifespan's call."""
    reader, reason = alignment_reader_from_environ(environ)
    if reader is not None:
        logger.info("processing output reader configured (bucket %s)", PROCESSOR_BUCKET)
    elif reason == f"no {CREDENTIAL_NAME} credential":
        logger.info("processing output reader not configured: %s", reason)
    else:
        logger.warning(
            "processing output reader not configured: %s; outputs are described only", reason
        )
    return reader


async def read_output(reader: AlignmentReader, uri: str | None, digest: str) -> Any:
    """The output, parsed, read off the loop. Raises :class:`OutputUnavailable`."""
    return await asyncio.to_thread(reader.read, uri, digest)


def bind(reader: AlignmentReader | None) -> None:
    """The lifespan's reader, for the processing-request route."""
    global _bound
    _bound = reader


def bound() -> AlignmentReader | None:
    """The reader the lifespan bound, or ``None`` (dormant, or between lifespans)."""
    return _bound
