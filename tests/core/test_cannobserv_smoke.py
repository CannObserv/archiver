"""Phase-0 adoption smoke test for the cannobserv substrate (archiver#72).

Proves the ``co-core`` dependency resolves, imports, and is behaviourally
correct against archiver's own code — the end-to-end toolchain check that
Phase 0 exists to validate (#72 sequencing table). ``co_core.pure.util.hashing``
is the chosen trivial pure util: it sits squarely on archiver's fingerprint
path (``SourceRevision`` identity is ``sha256:<hex>``), so this doubles as the
Phase-1 anchor — when fingerprint logic moves into co-core, this parity is the
contract it must keep.

It also pins the co-core floor archiver#662 builds on: the media and processing
surface cannobserv#861 released in 0.54.10. A relock below it fails here, at
import, before any slice that issues ``content.media`` or ``content.process``.
"""

import hashlib
import typing

from co_core.pure.adapters.bus import streams
from co_core.pure.align.spec import AlignSpec, FeaturesSpec
from co_core.pure.models import changes
from co_core.pure.util.hashing import sha256


def test_co_core_sha256_matches_stdlib_hexdigest() -> None:
    """co-core's sha256 returns a bare hex digest identical to hashlib's."""
    data = b"cannabis observer"
    assert sha256(data) == hashlib.sha256(data).hexdigest()


def test_co_core_sha256_matches_archiver_fingerprint_body() -> None:
    """The digest co-core computes is the body archiver prefixes with ``sha256:``.

    Mirrors ``src/core/tools/preview_extraction._compute_fingerprint`` and
    ``src/core/extractors/base`` (both ``hashlib.sha256(text.encode()).hexdigest()``),
    so a future swap to the co-core impl is a no-op on the wire.
    """
    text = "Some extracted content.\n"
    assert f"sha256:{sha256(text.encode('utf-8'))}" == (
        f"sha256:{hashlib.sha256(text.encode('utf-8')).hexdigest()}"
    )


def test_co_core_carries_the_media_and_processing_contract() -> None:
    """co-core holds cannobserv#861's surface, which archiver#662's slices build on.

    0.54.10 is the first release with the ``content.media`` command and its facts,
    and ``content.process``'s ``audio_features`` / ``align`` processors. A whole
    spec names ``algorithm_version``: the processing cache keys on the fingerprint
    of the dict as sent, so a spec without it would ignore a version bump
    (processor#197).
    """
    assert streams.CONTENT_MEDIA == "content.media"
    for name in ("ContentMediaCommandEmit", "MediaStoredEvent", "MediaFailedEvent"):
        assert hasattr(changes, name), name
    processors = changes.ContentProcessCommandEmit.model_fields["processor"].annotation
    assert {"audio_features", "align"} <= set(typing.get_args(processors))
    assert "algorithm_version" in FeaturesSpec().to_spec()
    assert "algorithm_version" in AlignSpec().to_spec()


def test_co_core_carries_the_kept_originals_fields() -> None:
    """archiver#700 builds on cannobserv#884 (0.54.12): the command's opt-in and the
    fact's ``kept_uri``. 0.54.13 adds ``attempts_exhausted`` (cannobserv#887, #704)."""
    command = changes.ContentMediaCommandEmit.model_fields
    assert {"keep_originals", "kept_storage_class"} <= set(command)
    assert "kept_uri" in changes.MediaOutputResult.model_fields
    assert "processor_version" in changes.ProcessingFailedEvent.model_fields
