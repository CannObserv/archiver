from enum import Enum


class ProcessingRequestOutOutputInlineReasonType0(str, Enum):
    NOT_JSON = "not_json"
    READER_NOT_CONFIGURED = "reader_not_configured"
    TOO_LARGE = "too_large"
    UNAVAILABLE = "unavailable"

    def __str__(self) -> str:
        return str(self.value)
