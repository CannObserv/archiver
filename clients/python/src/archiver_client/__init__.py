"""archiver-client — async Python SDK for the Archiver service.

Versioned independently of the Archiver service. See README for usage.
"""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _dist_version

from archiver_client.client import ArchiverClient
from archiver_client.defaults import (
    DEFAULT_FETCH_RENDER,
    DEFAULT_FETCH_TIMEOUT_SECONDS,
    fetch_render,
    fetch_timeout_seconds,
)
from archiver_client.errors import (
    AuthError,
    Conflict,
    InformationError,
    NotFound,
    ServerError,
    ValidationError,
)
from archiver_client.generated.models.field_error import FieldError
from archiver_client.generated.models.identifier_type_out import IdentifierTypeOut
from archiver_client.generated.models.info_item_identifier_out import InfoItemIdentifierOut
from archiver_client.generated.models.info_item_out import InfoItemOut
from archiver_client.generated.models.info_item_rep_spec_assigned_out import (
    InfoItemRepSpecAssignedOut,
)
from archiver_client.generated.models.info_item_rep_spec_detail_out import (
    InfoItemRepSpecDetailOut,
)
from archiver_client.generated.models.info_item_rep_spec_out import InfoItemRepSpecOut
from archiver_client.generated.models.info_item_source_out import InfoItemSourceOut
from archiver_client.generated.models.info_item_watch_out import InfoItemWatchOut
from archiver_client.generated.models.info_source_out import InfoSourceOut
from archiver_client.generated.models.kept_file_out import KeptFileOut
from archiver_client.generated.models.media_output_out import MediaOutputOut
from archiver_client.generated.models.media_preservation_out import MediaPreservationOut
from archiver_client.generated.models.page_identifier_type_out import PageIdentifierTypeOut
from archiver_client.generated.models.page_info_item_out import PageInfoItemOut
from archiver_client.generated.models.page_info_source_out import PageInfoSourceOut
from archiver_client.generated.models.page_rep_spec_out import PageRepSpecOut
from archiver_client.generated.models.page_retrieval_out import PageRetrievalOut
from archiver_client.generated.models.page_source_version_out import PageSourceVersionOut
from archiver_client.generated.models.processing_output_out import ProcessingOutputOut
from archiver_client.generated.models.processing_request_out import ProcessingRequestOut
from archiver_client.generated.models.rep_spec_out import RepSpecOut
from archiver_client.generated.models.replicate_now_out import ReplicateNowOut
from archiver_client.generated.models.replication_command_out import ReplicationCommandOut
from archiver_client.generated.models.retrieval_out import RetrievalOut
from archiver_client.generated.models.source_revision_out import SourceRevisionOut
from archiver_client.generated.models.source_version_out import SourceVersionOut
from archiver_client.tools import ValidationResult

# Read from the installed distribution, never a literal: a literal sat at 5.0.0
# through seven SDK releases (archiver#248).
try:
    __version__ = _dist_version("archiver-client")
except _PackageNotFoundError:  # pragma: no cover - source tree without an install
    __version__ = "0+unknown"

__all__ = [
    "ArchiverClient",
    "AuthError",
    "Conflict",
    "DEFAULT_FETCH_RENDER",
    "DEFAULT_FETCH_TIMEOUT_SECONDS",
    "FieldError",
    "IdentifierTypeOut",
    "InfoItemIdentifierOut",
    "InfoItemOut",
    "InfoItemRepSpecAssignedOut",
    "InfoItemRepSpecDetailOut",
    "InfoItemRepSpecOut",
    "InfoItemSourceOut",
    "InfoItemWatchOut",
    "InfoSourceOut",
    "InformationError",
    "KeptFileOut",
    "MediaOutputOut",
    "MediaPreservationOut",
    "NotFound",
    "PageIdentifierTypeOut",
    "PageInfoItemOut",
    "PageInfoSourceOut",
    "PageRepSpecOut",
    "PageRetrievalOut",
    "PageSourceVersionOut",
    "ProcessingOutputOut",
    "ProcessingRequestOut",
    "RepSpecOut",
    "ReplicateNowOut",
    "ReplicationCommandOut",
    "RetrievalOut",
    "ServerError",
    "SourceRevisionOut",
    "SourceVersionOut",
    "ValidationError",
    "ValidationResult",
    "fetch_render",
    "fetch_timeout_seconds",
]
