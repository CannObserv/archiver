from enum import Enum


class RetrievalOutState(str, Enum):
    ABANDONED = "abandoned"
    FAILED = "failed"
    KEPT = "kept"
    QUEUED = "queued"
    REQUESTED = "requested"
    RETRIEVED = "retrieved"
    SUPERSEDED = "superseded"

    def __str__(self) -> str:
        return str(self.value)
