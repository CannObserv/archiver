from enum import Enum


class ProcessingRequestCreateProcessor(str, Enum):
    ALIGN = "align"
    AUDIO_FEATURES = "audio_features"

    def __str__(self) -> str:
        return str(self.value)
