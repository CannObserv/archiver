"""``archiver.service`` and the processing output reader's credential (archiver#662 slice C).

Archiver reads a stored JSON output from ``co-gcs-processor`` as its own principal,
``archiver-alignment-reader`` (``objectViewer`` on that bucket), never as the
processor-text reader. The key is a systemd credential with the empty
``SetCredential=`` fallback, the capture reader's shape.

**Flipped** (2026-12-19): the account, the grant and the key exist
(CannObserv/cli#1558), and this release's ``check_alignment_reader`` read as the
unit's identity first (``ok 41 not-json``, cli#1558 issuecomment-7870233817).
Rollback re-comments both lines and redeploys.
"""

import re
from pathlib import Path

import pytest

from src.core.alignment_reader import CREDENTIAL_FILE, CREDENTIAL_NAME

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
REPO_UNIT = DEPLOY / "archiver.service"
OTHER_UNITS = sorted(p for p in DEPLOY.glob("*.service") if p.name != "archiver.service")


def _lines(pattern: str) -> list[str]:
    return [
        line.strip()
        for line in REPO_UNIT.read_text().splitlines()
        if re.match(pattern, line) and f"{CREDENTIAL_NAME}:" in line
    ]


def test_the_credential_is_loaded_with_the_empty_fallback() -> None:
    assert _lines(r"\s*(LoadCredential|SetCredential)=") == [
        f"LoadCredential={CREDENTIAL_NAME}:{CREDENTIAL_FILE}",
        f"SetCredential={CREDENTIAL_NAME}:\\n",
    ]


def test_no_commented_copy_is_left_behind() -> None:
    assert _lines(r"\s*#\s*(LoadCredential|SetCredential)=") == []


@pytest.mark.parametrize("unit", OTHER_UNITS, ids=[p.name for p in OTHER_UNITS])
def test_no_other_unit_names_it(unit: Path) -> None:
    assert CREDENTIAL_NAME not in unit.read_text()
