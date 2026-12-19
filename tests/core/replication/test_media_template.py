"""The media RepSpec's template rules and its ``media.*`` vocabulary (archiver#662, #410 §4).

A media document (``"purpose": "media"``) renders one stem per output before the
fetch, so it may not name ``source_revision.*`` and needs no per-occasion
discriminator: Replicator appends ``-<sha256>.<ext>``. ``media.kind`` and
``media.label`` are a second reserved namespace, filled per output.
"""

from datetime import UTC, datetime

import pytest

from src.core.rep_spec_schema.validator import validate_rep_spec
from src.core.replication.destination import (
    EXAMPLE_MEDIA,
    MediaVars,
    RenderOccasion,
    probe_destination,
    render_destination,
)
from src.core.replication.template import (
    MEDIA_NAMESPACE,
    PURPOSE_MEDIA,
    PURPOSE_REVISION,
    document_purpose,
    validate_path_template,
)

# #410 §4's example layout, cut to the bag keys a test can supply.
MEDIA_TEMPLATE = (
    "organizations/{org.title_slug}/events/{event.date_slug}"
    "/{media.kind}-{publisher.acronym_slug}"
    "/{event.date_slug}-{media.label}-{publisher.acronym_slug}"
)
MEDIA_FIELDS = ["org.title_slug", "event.date_slug", "publisher.acronym_slug"]


def _media_doc(**overrides):
    doc = {
        "provider": "gcs",
        "credentials_alias": "gcs-publication",
        "purpose": "media",
        "path_template": MEDIA_TEMPLATE,
        "required_fields": MEDIA_FIELDS,
        "object_options": {"storage_class": "ARCHIVE"},
    }
    doc.update(overrides)
    return doc


# --- the purpose ---


def test_purpose_defaults_to_revision():
    assert document_purpose({"provider": "gcs"}) == PURPOSE_REVISION


def test_purpose_media_is_read_from_the_document():
    assert document_purpose({"purpose": "media"}) == PURPOSE_MEDIA


def test_a_media_document_validates():
    ok, errors = validate_rep_spec(_media_doc())
    assert (ok, errors) == (True, [])


def test_the_envelope_refuses_an_unknown_purpose():
    ok, errors = validate_rep_spec(_media_doc(purpose="captions"))
    assert not ok
    assert any(e["path"] == "/purpose" for e in errors)


@pytest.mark.parametrize(
    ("provider", "alias"), [("gdrive", "gdrive-cannobserv"), ("ia", "ia-cannobserv")]
)
def test_a_media_document_must_use_gcs(provider, alias):
    """Replicator refuses any other provider with provider_disabled (#410 §4)."""
    ok, errors = validate_rep_spec(_media_doc(provider=provider, credentials_alias=alias))
    assert not ok
    assert any(e["path"] == "/purpose" and "gcs" in e["message"] for e in errors)


# --- the template gate ---


def test_a_media_template_needs_no_discriminator():
    assert (
        validate_path_template(MEDIA_TEMPLATE, required_fields=MEDIA_FIELDS, purpose="media") == []
    )


@pytest.mark.parametrize("key", ["id", "fingerprint", "ext", "year"])
def test_a_media_template_refuses_source_revision(key):
    """It can't render before the fetch, so it is refused when saved (#410 §4)."""
    errors = validate_path_template(
        f"media/{{event.date_slug}}-{{source_revision.{key}}}",
        required_fields=["event.date_slug"],
        purpose="media",
    )
    assert any(e["path"] == "/path_template" and "source_revision" in e["message"] for e in errors)


def test_a_media_template_refuses_an_unknown_media_key():
    errors = validate_path_template("media/{media.colour}", required_fields=[], purpose="media")
    assert any("media.colour" in e["message"] for e in errors)


@pytest.mark.parametrize("purpose", ["media", "revision"])
def test_media_namespace_in_required_fields_is_refused(purpose):
    template = MEDIA_TEMPLATE if purpose == "media" else "a/{source_revision.id}"
    errors = validate_path_template(
        template, required_fields=["media.kind", *MEDIA_FIELDS], purpose=purpose
    )
    assert any(e["path"] == "/required_fields" and MEDIA_NAMESPACE in e["message"] for e in errors)


def test_a_revision_template_refuses_media():
    errors = validate_path_template(
        "a/{media.kind}/{source_revision.id}", required_fields=[], purpose="revision"
    )
    assert any("media.kind" in e["message"] for e in errors)


def test_the_default_purpose_is_revision():
    """Every existing caller keeps today's rule: a discriminator is required."""
    errors = validate_path_template(MEDIA_TEMPLATE, required_fields=MEDIA_FIELDS)
    assert any("media.kind" in e["message"] for e in errors)


# --- rendering ---

BAG = {
    "event": {"date_slug": "2026_12_01"},
    "publisher": {"acronym_slug": "tvw"},
    "org": {"title_slug": "wslcb"},
}


def _occasion():
    return RenderOccasion(
        source_revision_id="01JZZZZZZZZZZZZZZZZZZZZZZZ",
        content_fingerprint="sha256:" + "a" * 64,
        captured_at=datetime(2026, 12, 1, tzinfo=UTC),
    )


@pytest.mark.parametrize(
    ("media", "stem"),
    [
        (
            MediaVars(kind="video", label="video"),
            "organizations/wslcb/events/2026_12_01/video-tvw/2026_12_01-video-tvw",
        ),
        (
            MediaVars(kind="video", label="audio"),
            "organizations/wslcb/events/2026_12_01/video-tvw/2026_12_01-audio-tvw",
        ),
        (
            MediaVars(kind="audio", label="audio"),
            "organizations/wslcb/events/2026_12_01/audio-tvw/2026_12_01-audio-tvw",
        ),
    ],
)
def test_one_stem_per_output(media, stem):
    """#410 §4's table: full, audio_track and audio_rendition of a video item."""
    assert (
        render_destination(
            MEDIA_TEMPLATE, rep_fields=BAG, occasion=_occasion(), org=None, media=media
        )
        == stem
    )


def test_a_preview_renders_a_media_template_with_the_example():
    """Every probe and preview caller renders a media document unchanged."""
    rendered = probe_destination(_media_doc(), BAG, org=None)
    assert rendered == render_destination(
        MEDIA_TEMPLATE, rep_fields=BAG, occasion=_occasion(), org=None, media=EXAMPLE_MEDIA
    )


def test_media_vars_refuse_a_value_off_the_vocabulary():
    with pytest.raises(ValueError):
        MediaVars(kind="film", label="video")
