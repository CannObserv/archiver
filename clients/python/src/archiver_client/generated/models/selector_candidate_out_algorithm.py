from enum import Enum


class SelectorCandidateOutAlgorithm(str, Enum):
    CSS = "css"
    FULL_PAGE = "full_page"
    JSONPATH = "jsonpath"
    XPATH = "xpath"

    def __str__(self) -> str:
        return str(self.value)
