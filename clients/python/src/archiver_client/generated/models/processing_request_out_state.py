from enum import Enum


class ProcessingRequestOutState(str, Enum):
    ABANDONED = "abandoned"
    FAILED = "failed"
    QUEUED = "queued"
    REQUESTED = "requested"
    STORED = "stored"

    def __str__(self) -> str:
        return str(self.value)
