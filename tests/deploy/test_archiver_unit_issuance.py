"""``archiver.service`` and the #662 issuance switches.

Media preservation (slice B) and processing requests (slice C) shipped dark: a
request was recorded ``queued`` and nothing was sent. The unit is the only place
either switch may be set, never an env file. They are on since the CannObserv/cli#1562
Gate C go, after broker#185's thresholds, ``replicator.media`` and the alignment
reader (#689). Rollback removes the line and redeploys.

Both throttles stay at their default of 2, which broker's thresholds are sized
for, so neither ``MAX_IN_FLIGHT`` is set here.
"""

import re
from pathlib import Path

import pytest

REPO_UNIT = Path(__file__).resolve().parents[2] / "deploy" / "archiver.service"


def _active(flag: str) -> list[str]:
    return [
        line.strip()
        for line in REPO_UNIT.read_text().splitlines()
        if re.match(rf"\s*Environment=.*\b{flag}=", line)
    ]


@pytest.mark.parametrize("flag", ["ARCHIVER_MEDIA_ISSUANCE", "ARCHIVER_PROCESSING_ISSUANCE"])
def test_the_unit_sets_each_issuance_switch_once(flag: str) -> None:
    assert _active(flag) == [f"Environment={flag}=1"]


@pytest.mark.parametrize(
    "flag", ["ARCHIVER_MEDIA_MAX_IN_FLIGHT", "ARCHIVER_PROCESSING_MAX_IN_FLIGHT"]
)
def test_the_unit_leaves_each_throttle_at_its_default(flag: str) -> None:
    assert flag not in REPO_UNIT.read_text()
