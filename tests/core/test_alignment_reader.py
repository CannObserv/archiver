"""Reading a processing output inline from the processor bucket (archiver#662 slice C).

``GET /api/v1/processing-requests/{id}`` returns a stored JSON output (``align``'s
alignment) in the body. The capture reader's guards, for that one object: the
output's own content address in ``co-gcs-processor`` and nothing else, capped at
1 MiB, hash-checked against ``output_digest``, and read as its own identity
(``alignment-reader``), never the processor-text reader's.
"""

import json
import logging

import pytest
from co_core.pure.util.hashing import sha256
from google.api_core.exceptions import Forbidden, NotFound

from src.core import alignment_reader
from src.core.alignment_reader import (
    CREDENTIAL_NAME,
    MAX_INLINE_BYTES,
    AlignmentReader,
    OutputUnavailable,
    alignment_reader_from_environ,
    announced_alignment_reader,
    read_output,
)
from tests.core.test_capture_reader import FakeBlob, FakeStorage

DOCUMENT = {"segments": [{"key": "s1", "offset_us": 1_250_000}]}
DATA = json.dumps(DOCUMENT).encode()
HEX = sha256(DATA)
DIGEST = f"sha256:{HEX}"
URI = f"gs://co-gcs-processor/blobs/{HEX}.bin"


def reader(storage: FakeStorage, cap: int = MAX_INLINE_BYTES) -> AlignmentReader:
    return AlignmentReader(storage, max_bytes=cap)


def test_the_inline_cap_is_a_mebibyte():
    assert MAX_INLINE_BYTES == 1024 * 1024


def test_its_own_credential_never_the_text_readers():
    assert CREDENTIAL_NAME == "alignment-reader"


class TestRead:
    async def test_an_output_is_read_and_parsed(self):
        storage = FakeStorage({URI: FakeBlob(DATA)})
        assert await read_output(reader(storage), URI, DIGEST) == DOCUMENT
        assert storage.gets == [("co-gcs-processor", f"blobs/{HEX}.bin")]

    @pytest.mark.parametrize(
        "bad",
        [
            f"gs://co-gcs-replicator/blobs/{HEX}.bin",
            f"gs://co-gcs-blobs/blobs/{HEX}.bin",
            f"gs://co-gcs-processor/blobs/{'0' * 64}.bin",  # not this digest's address
            f"gs://co-gcs-processor/texts/{HEX}.bin",
            f"file:///var/blobs/{HEX}.bin",
            None,
        ],
    )
    async def test_only_the_outputs_own_address_is_read(self, bad):
        storage = FakeStorage({bad: FakeBlob(DATA)} if bad and bad.startswith("gs://") else {})
        with pytest.raises(OutputUnavailable, match="not the output's address"):
            await read_output(reader(storage), bad, DIGEST)
        assert storage.gets == []

    async def test_a_malformed_digest_reads_nothing(self):
        storage = FakeStorage({URI: FakeBlob(DATA)})
        with pytest.raises(OutputUnavailable, match="not the output's address"):
            await read_output(reader(storage), URI, HEX)
        assert storage.gets == []

    async def test_a_missing_object_is_unavailable(self):
        with pytest.raises(OutputUnavailable, match="not found"):
            await read_output(reader(FakeStorage()), URI, DIGEST)

    async def test_a_404_raised_by_the_client_is_the_same(self):
        storage = FakeStorage({URI: FakeBlob(DATA)})
        storage.error = NotFound("gone")
        with pytest.raises(OutputUnavailable, match="not found"):
            await read_output(reader(storage), URI, DIGEST)

    async def test_a_refused_read_warns(self, caplog):
        storage = FakeStorage({URI: FakeBlob(DATA)})
        storage.error = Forbidden("no")
        with pytest.raises(OutputUnavailable, match="unreadable"):
            await read_output(reader(storage), URI, DIGEST)
        assert any(r.levelno == logging.WARNING for r in caplog.records)

    async def test_an_object_over_the_cap_is_not_downloaded(self):
        blob = FakeBlob(DATA)
        storage = FakeStorage({URI: blob})
        with pytest.raises(OutputUnavailable, match="too large"):
            await read_output(reader(storage, cap=10), URI, DIGEST)
        assert blob.ranges == []

    async def test_the_download_itself_is_capped(self):
        blob = FakeBlob(DATA, size=5)
        storage = FakeStorage({URI: blob})
        with pytest.raises(OutputUnavailable):
            await read_output(reader(storage, cap=10), URI, DIGEST)
        assert blob.ranges == [10]

    async def test_a_hash_mismatch_is_unavailable(self, caplog):
        storage = FakeStorage({URI: FakeBlob(b'{"not": "the output"}')})
        with pytest.raises(OutputUnavailable, match="hash check"):
            await read_output(reader(storage), URI, DIGEST)
        assert any(r.levelno == logging.WARNING for r in caplog.records)

    async def test_bytes_that_are_not_json_are_unavailable(self):
        data = b"\xff not json"
        uri = f"gs://co-gcs-processor/blobs/{sha256(data)}.bin"
        storage = FakeStorage({uri: FakeBlob(data)})
        with pytest.raises(OutputUnavailable, match="not JSON"):
            await read_output(reader(storage), uri, f"sha256:{sha256(data)}")


class TestFromEnviron:
    def test_no_credentials_directory_is_dormant(self):
        assert alignment_reader_from_environ({}) == (None, f"no {CREDENTIAL_NAME} credential")

    def test_the_empty_fallback_is_none(self, tmp_path):
        (tmp_path / CREDENTIAL_NAME).write_text("\n")
        r, why = alignment_reader_from_environ({"CREDENTIALS_DIRECTORY": str(tmp_path)})
        assert r is None
        assert why == f"empty {CREDENTIAL_NAME} credential"

    def test_an_unreadable_key_names_no_content(self, tmp_path):
        (tmp_path / CREDENTIAL_NAME).write_text("{not json secret-ish")
        r, why = alignment_reader_from_environ({"CREDENTIALS_DIRECTORY": str(tmp_path)})
        assert r is None
        assert "secret" not in why

    def test_the_client_is_built_from_the_credential_explicitly(self, tmp_path, monkeypatch):
        info = {"type": "service_account", "project_id": "p"}
        (tmp_path / CREDENTIAL_NAME).write_text(json.dumps(info))
        built = []
        monkeypatch.setattr(
            alignment_reader, "_storage_client", lambda *, info: built.append(info) or FakeStorage()
        )
        r, why = alignment_reader_from_environ({"CREDENTIALS_DIRECTORY": str(tmp_path)})
        assert why is None
        assert isinstance(r, AlignmentReader)
        assert built == [info]

    def test_close_closes_the_client(self):
        storage = FakeStorage()
        reader(storage).close()
        assert storage.closed


class TestAnnounced:
    def test_dormant_is_info(self, caplog):
        caplog.set_level(logging.INFO)
        assert announced_alignment_reader({}) is None
        assert [r.levelno for r in caplog.records] == [logging.INFO]

    def test_a_loaded_but_empty_credential_warns(self, tmp_path, caplog):
        (tmp_path / CREDENTIAL_NAME).write_text("")
        assert announced_alignment_reader({"CREDENTIALS_DIRECTORY": str(tmp_path)}) is None
        assert [r.levelno for r in caplog.records] == [logging.WARNING]

    def test_bind_and_bound(self):
        r = reader(FakeStorage())
        alignment_reader.bind(r)
        try:
            assert alignment_reader.bound() is r
        finally:
            alignment_reader.bind(None)
        assert alignment_reader.bound() is None
