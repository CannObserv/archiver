from enum import Enum


class MediaPreservationCreateOutputsItem(str, Enum):
    ANALYSIS_AUDIO1 = "analysis-audio/1"
    AUDIO_RENDITION = "audio_rendition"
    AUDIO_TRACK = "audio_track"
    FULL = "full"

    def __str__(self) -> str:
        return str(self.value)
