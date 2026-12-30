"""Tests that every field in entity Out schemas has an OpenAPI description.

Descriptions appear in /openapi.json and are consumed by API clients and agents.
Tests inspect model_json_schema() directly — no HTTP or DB required.
"""

from src.api.schemas.info_item import InfoItemOut, InfoItemWatchOut
from src.api.schemas.info_source import InfoSourceOut
from src.api.schemas.rep_spec import RepSpecOut
from src.api.schemas.replication import (
    ReplicateNowOut,
    ReplicateRequest,
    ReplicationCommandOut,
)
from src.api.schemas.retrieval import RetrievalCreate, RetrievalOut
from src.api.schemas.source_revision import KeptFileOut, SourceRevisionOut, SourceVersionOut


def _fields_without_description(model_cls) -> list[str]:
    schema = model_cls.model_json_schema()
    return [
        name
        for name, field_schema in schema.get("properties", {}).items()
        if "description" not in field_schema
    ]


def test_info_item_out_all_fields_have_descriptions():
    missing = _fields_without_description(InfoItemOut)
    assert missing == [], f"Fields missing descriptions in InfoItemOut: {missing}"


def test_info_source_out_all_fields_have_descriptions():
    missing = _fields_without_description(InfoSourceOut)
    assert missing == [], f"Fields missing descriptions in InfoSourceOut: {missing}"


def test_rep_spec_out_all_fields_have_descriptions():
    missing = _fields_without_description(RepSpecOut)
    assert missing == [], f"Fields missing descriptions in RepSpecOut: {missing}"


def test_source_revision_out_all_fields_have_descriptions():
    missing = _fields_without_description(SourceRevisionOut)
    assert missing == [], f"Fields missing descriptions in SourceRevisionOut: {missing}"


def test_watch_and_version_all_fields_have_descriptions():
    for model in (InfoItemWatchOut, SourceVersionOut):
        missing = _fields_without_description(model)
        assert missing == [], f"Fields missing descriptions in {model.__name__}: {missing}"


def test_kept_file_out_all_fields_have_descriptions():
    missing = _fields_without_description(KeptFileOut)
    assert missing == [], f"Fields missing descriptions in KeptFileOut: {missing}"


def test_retrieval_schemas_all_fields_have_descriptions():
    for model in (RetrievalCreate, RetrievalOut):
        missing = _fields_without_description(model)
        assert missing == [], f"Fields missing descriptions in {model.__name__}: {missing}"


def test_replication_schemas_all_fields_have_descriptions():
    for model in (ReplicateRequest, ReplicateNowOut, ReplicationCommandOut):
        missing = _fields_without_description(model)
        assert missing == [], f"Fields missing descriptions in {model.__name__}: {missing}"
