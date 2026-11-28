from enum import Enum


class InfoSourceRenderPatchRender(str, Enum):
    BROWSER = "browser"
    HTTP = "http"

    def __str__(self) -> str:
        return str(self.value)
