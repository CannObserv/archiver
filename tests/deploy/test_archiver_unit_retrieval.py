"""``archiver.service`` and the retrieval switch (archiver#714 slice B).

Shipped dark: every registration queues a retrieval, and none is sent. Slice F
sets ``ARCHIVER_RETRIEVAL_ISSUANCE`` here, and nowhere else, once Watcher has
dropped its ``paused`` refusal (CannObserv/watcher#540) and adopted the co-core
release (CannObserv/watcher#541).
"""

from pathlib import Path

REPO_UNIT = Path(__file__).resolve().parents[2] / "deploy" / "archiver.service"


def test_the_unit_does_not_send_retrievals_yet() -> None:
    assert "ARCHIVER_RETRIEVAL_" not in REPO_UNIT.read_text()
