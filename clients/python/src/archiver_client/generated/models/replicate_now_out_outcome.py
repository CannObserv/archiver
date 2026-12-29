from enum import Enum


class ReplicateNowOutOutcome(str, Enum):
    REFUSED = "refused"
    REQUESTED = "requested"

    def __str__(self) -> str:
        return str(self.value)
