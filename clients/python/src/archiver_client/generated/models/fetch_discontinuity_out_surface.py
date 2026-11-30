from enum import Enum


class FetchDiscontinuityOutSurface(str, Enum):
    API = "api"
    BACKFILL = "backfill"
    DASHBOARD = "dashboard"

    def __str__(self) -> str:
        return str(self.value)
