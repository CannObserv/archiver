from enum import Enum


class MediaOutputOutStatusType0(str, Enum):
    FAILED = "failed"
    NOT_APPLICABLE = "not_applicable"
    STORED = "stored"

    def __str__(self) -> str:
        return str(self.value)
