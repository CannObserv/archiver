from enum import Enum


class MediaPreservationCreateKindType0(str, Enum):
    AUDIO = "audio"
    VIDEO = "video"

    def __str__(self) -> str:
        return str(self.value)
