"""The build that served a dashboard response, as a header (#589)."""

from src.core.build import build_id

#: Names the build that rendered a ``/dashboard`` response; absent outside a release.
BUILD_HEADER = "X-Archiver-Build"

__all__ = ["BUILD_HEADER", "build_id"]
