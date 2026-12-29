from enum import Enum


class ReplicationCommandOutState(str, Enum):
    ABANDONED = "abandoned"
    COMPLETE = "complete"
    FAILED = "failed"
    REQUESTED = "requested"
    SKIPPED = "skipped"

    def __str__(self) -> str:
        return str(self.value)
