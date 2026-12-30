from enum import Enum


class ListInfoItemsApiV1InfoItemsGetStatusType0(str, Enum):
    ARCHIVED = "archived"
    HOST_ARCHIVED = "host_archived"
    HOST_PAUSED = "host_paused"
    NOT_WATCHED = "not_watched"
    NOT_WATCHING = "not_watching"
    NO_STATUS = "no_status"
    OK = "ok"
    RETRIEVAL_FAILED = "retrieval_failed"
    UNCHECKED = "unchecked"
    UNHEALTHY = "unhealthy"

    def __str__(self) -> str:
        return str(self.value)
