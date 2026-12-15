"""The Destinations view model and its Path fields groups (archiver#654). Pure."""

from dataclasses import replace
from datetime import UTC, datetime

from ulid import ULID

from src.core.models import InfoItemRepSpec, RepSpec
from src.core.replication.destination import example_occasion
from src.dashboard.destinations import build_field_groups


def _spec(
    name: str, required: list[str], template: str = "o/{org.title_slug}/{source_revision.id}.html"
) -> RepSpec:
    return RepSpec(
        rep_spec_id=ULID(),
        provider="gcs",
        name=name,
        schema_version=1,
        document={
            "provider": "gcs",
            "credentials_alias": "gcs-publication",
            "path_template": template,
            "required_fields": required,
        },
    )


def _assigned(spec: RepSpec) -> tuple[InfoItemRepSpec, RepSpec]:
    return (
        InfoItemRepSpec(
            id=ULID(),
            info_item_id=ULID(),
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime(2026, 5, 1, tzinfo=UTC),
        ),
        spec,
    )


def test_a_group_per_destination_that_needs_fields_in_the_order_given():
    org = _assigned(_spec("Org", ["org.title_slug"]))
    bare = _assigned(_spec("Bare", [], template="b/{source_revision.id}.html"))
    name = _assigned(
        _spec("Name", ["info_item.name"], template="n/{info_item.name}/{source_revision.id}.html")
    )

    groups = build_field_groups(
        {}, [org, bare, name], occasion=example_occasion(), org=None, item_name="X"
    )

    assert [g.spec.name for g in groups] == ["Org", "Name"]
    assert [r.key for r in groups[0].rows] == ["org.title"]
    assert groups[0].assignment_id == org[0].id


def test_a_key_two_destinations_need_shows_in_both_groups():
    a = _assigned(_spec("A", ["org.title_slug"]))
    b = _assigned(
        _spec("B", ["org.title_slug"], template="b/{org.title_slug}/{source_revision.id}.json")
    )

    groups = build_field_groups(
        {"org": {"title": "T"}}, [a, b], occasion=example_occasion(), org=None, item_name="X"
    )

    assert [[r.key for r in g.rows] for g in groups] == [["org.title"], ["org.title"]]


def test_a_groups_scope_is_its_rows_and_their_stored_overrides():
    group = build_field_groups(
        {"org": {"title": "T", "title_slug": "custom"}},
        [_assigned(_spec("A", ["org.title_slug"]))],
        occasion=example_occasion(),
        org=None,
        item_name="X",
    )[0]

    assert group.scope == ("org.title", "org.title_slug")


def test_a_group_renders_its_path_once_ready_and_says_why_not_otherwise():
    spec = _assigned(_spec("A", ["org.title_slug"]))

    ready = build_field_groups(
        {"org": {"title": "Liquor Board"}},
        [spec],
        occasion=example_occasion(),
        org=None,
        item_name="X",
    )[0]
    needs = build_field_groups({}, [spec], occasion=example_occasion(), org=None, item_name="X")[0]

    assert ready.path == f"o/liquor_board/{example_occasion().source_revision_id}.html"
    assert needs.path is None and needs.problem == "Needs org.title"


def test_a_group_says_when_its_path_is_for_an_example_revision():
    """With no revision the path renders against zeros: Destinations says "No
    revision yet", so the group must not pass the zeros off as the real path."""
    spec = _assigned(_spec("A", ["org.title_slug"]))
    real = replace(example_occasion(), source_revision_id=str(ULID()))

    example = build_field_groups(
        {"org": {"title": "T"}}, [spec], occasion=example_occasion(), org=None, item_name="X"
    )[0]
    latest = build_field_groups(
        {"org": {"title": "T"}}, [spec], occasion=real, org=None, item_name="X"
    )[0]

    assert example.example is True
    assert latest.example is False
