from enum import Enum


class FetchDiscontinuityOutField(str, Enum):
    RENDER = "render"
    USER_AGENT = "user_agent"

    def __str__(self) -> str:
        return str(self.value)
