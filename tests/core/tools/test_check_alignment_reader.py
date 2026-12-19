"""The slice C proof CLI (archiver#662): one read from the processor bucket, as the unit reads.

It reads one output by its digest through the reader the service builds (the
``alignment-reader`` credential), and prints ``ok <bytes> <json|not-json>`` or the
reason. **Never the bytes.** Any stored object proves the identity, the key and the
grant: production had no alignment yet when the key was placed, only texts.
"""

import io
import json

from co_core.pure.util.hashing import sha256

from src.core import alignment_reader
from src.core.alignment_reader import CREDENTIAL_NAME
from src.core.tools.check_alignment_reader import main
from tests.core.test_capture_reader import FakeBlob, FakeStorage

ALIGNMENT = json.dumps({"segments": []}).encode()
TEXT = b"Hearing Schedule\nsecret-ish page text"


def _uri(data: bytes) -> str:
    return f"gs://co-gcs-processor/blobs/{sha256(data)}.bin"


def _run(argv, environ):
    out, err = io.StringIO(), io.StringIO()
    code = main(argv, stdout=out, stderr=err, environ=environ)
    return code, out.getvalue(), err.getvalue()


def _environ(tmp_path, monkeypatch, *objects: bytes):
    storage = FakeStorage({_uri(o): FakeBlob(o) for o in objects})
    monkeypatch.setattr(alignment_reader, "_storage_client", lambda *, info: storage)
    (tmp_path / CREDENTIAL_NAME).write_text(json.dumps({"type": "service_account"}))
    return {"CREDENTIALS_DIRECTORY": str(tmp_path)}


def test_an_alignment_prints_its_size_and_json(tmp_path, monkeypatch):
    environ = _environ(tmp_path, monkeypatch, ALIGNMENT)
    code, out, _ = _run([f"sha256:{sha256(ALIGNMENT)}"], environ)
    assert code == 0
    assert out == f"ok {len(ALIGNMENT)} json\n"


def test_any_stored_object_proves_the_read_never_printing_it(tmp_path, monkeypatch):
    environ = _environ(tmp_path, monkeypatch, TEXT)
    code, out, err = _run([f"sha256:{sha256(TEXT)}"], environ)
    assert code == 0
    assert out == f"ok {len(TEXT)} not-json\n"
    assert "secret-ish" not in out + err


def test_a_missing_object_prints_the_reason(tmp_path, monkeypatch):
    environ = _environ(tmp_path, monkeypatch)
    code, out, _ = _run(["sha256:" + "0" * 64], environ)
    assert code == 1
    assert out == "unavailable: output not found\n"


def test_no_reader_is_an_error(tmp_path):
    code, _, err = _run(["sha256:" + "0" * 64], {})
    assert code == 2
    assert f"no {CREDENTIAL_NAME} credential" in err
