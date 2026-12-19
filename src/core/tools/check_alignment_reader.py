"""Prove the processing output read before the unit relies on it (archiver#662 slice C).

    python -m src.core.tools.check_alignment_reader <sha256:hex>

Reads one stored output, by its digest, through the reader the service builds: the
``alignment-reader`` credential from ``$CREDENTIALS_DIRECTORY``, the output's own
address in ``co-gcs-processor``, size-capped and hash-checked. Prints
``ok <bytes> json`` or ``ok <bytes> not-json`` (exit 0), ``unavailable: <reason>``
(exit 1), or why there is no reader (exit 2). **Never the bytes.** Any stored object
proves the identity, the key and the grant; read-only, and no database.

On the host it runs under ``systemd-run`` with the credential the unit will load,
as the unit's user, so it proves the unit's path rather than a root read
(docs/PROCESSING.md § Provisioning).
"""

import argparse
import asyncio
import json
import os
import sys
from collections.abc import Mapping

from src.core.alignment_reader import (
    OutputUnavailable,
    alignment_reader_from_environ,
    output_address,
)

EXIT_OK, EXIT_UNAVAILABLE, EXIT_ERROR = 0, 1, 2


def main(
    argv: list[str] | None = None,
    *,
    stdout=None,
    stderr=None,
    environ: Mapping[str, str] | None = None,
) -> int:
    """Read one output; print its size and whether it parses, or the reason."""
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    environ = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(description="Read one processing output (archiver#662).")
    parser.add_argument("digest", help="sha256:<hex>, a stored output's digest")
    args = parser.parse_args(argv)

    reader, reason = alignment_reader_from_environ(environ)
    if reader is None:
        print(f"no processing output reader: {reason}", file=stderr)
        return EXIT_ERROR
    try:
        data = asyncio.run(
            asyncio.to_thread(reader.read_bytes, output_address(args.digest), args.digest)
        )
    except OutputUnavailable as e:
        print(f"unavailable: {e}", file=stdout)
        return EXIT_UNAVAILABLE
    finally:
        reader.close()
    try:
        json.loads(data)
        kind = "json"
    except ValueError:
        kind = "not-json"
    print(f"ok {len(data)} {kind}", file=stdout)
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
