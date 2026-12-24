"""``archiver.service`` and the retrieval switch (archiver#714).

Shipped dark in slice B: a registration queued a retrieval and none was sent.
Slice F turned it on, after Watcher dropped its ``paused`` refusal
(CannObserv/watcher#540) and adopted the co-core release (CannObserv/watcher#541).
The unit is the only place it may be set, never an env file. Rollback removes the
line and redeploys.
"""

import re
from pathlib import Path

REPO_UNIT = Path(__file__).resolve().parents[2] / "deploy" / "archiver.service"


def test_the_unit_sends_retrievals() -> None:
    lines = [
        line.strip()
        for line in REPO_UNIT.read_text().splitlines()
        if re.match(r"\s*Environment=.*\bARCHIVER_RETRIEVAL_ISSUANCE=", line)
    ]
    assert lines == ["Environment=ARCHIVER_RETRIEVAL_ISSUANCE=1"]


def test_the_unit_leaves_the_limits_at_their_defaults() -> None:
    assert "ARCHIVER_RETRIEVAL_MAX" not in REPO_UNIT.read_text()
