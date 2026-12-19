"""The Replication section's Path fields block on InfoItem detail (archiver#654).

``#ii-rep-fields`` (#307's id and routes): one read-only group per destination
whose spec requires fields, each with Edit/Save/Cancel; Other fields and the
JSON editor behind an Advanced disclosure; nothing at all with no destination
and no stored field.

1. What renders, by state
2. A group: read-only first, its form scoped to its own keys
3. The scoped save, its refusals, and what it fires
4. The live readout, per group, with the path
"""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, datetime

import pytest
from sqlalchemy import select
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    RepSpec,
    SourceRevision,
)

_HEADERS = {"X-ExeDev-UserID": "ext-path-fields", "X-ExeDev-Email": "pathfields@example.com"}
_ORG_TEMPLATE = "orgs/{org.title_slug}/{source_revision.id}.html"


def _spec(name: str, required: list[str], template: str = _ORG_TEMPLATE) -> RepSpec:
    return RepSpec(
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


async def _item(session, name: str, bag: dict | None = None, *specs: RepSpec):
    item = InfoItem(name=name, rep_fields=bag or {})
    source = InfoSource(url=f"https://example.com/{ULID()}", source_specs=[])
    session.add_all([item, source, *specs])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    assignments = []
    for i, spec in enumerate(specs):
        a = InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime(2026, 5, 1, i, tzinfo=UTC),
        )
        session.add(a)
        assignments.append(a)
    await session.flush()
    return item, assignments


async def _block(client, item) -> str:
    r = await client.get(f"/dashboard/info-items/{item.info_item_id}/rep-fields", headers=_HEADERS)
    assert r.status_code == 200
    return r.text


def _group(html: str, assignment) -> str:
    start = html.index(f'id="rf-group-{assignment.id}"')
    return html[start : html.index("<!-- /rf-group -->", start)]


def _patch(client, item, **form):
    return client.patch(
        f"/dashboard/info-items/{item.info_item_id}/rep-fields", data=form, headers=_HEADERS
    )


# ---------------------------------------------------------------------------
# 1. What renders
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_no_destination_and_no_stored_field_renders_nothing_but_the_target(client, session):
    item, _ = await _item(session, "PF empty")

    html = await _block(client, item)

    assert 'id="ii-rep-fields"' in html  # a later re-fetch can still fill it
    assert "Path fields" not in html
    assert "<form" not in html
    assert "No assigned Replication Spec requires any fields." not in html


@pytest.mark.asyncio
async def test_stored_fields_with_no_destination_show_only_advanced(client, session):
    item, _ = await _item(session, "PF stored", {"org": {"title": "Board"}})

    html = await _block(client, item)

    assert "rf-group-" not in html
    details = html[html.index("<details") : html.index("</details>")]
    assert "Advanced" in details
    assert "Other fields" in details and "Edit as JSON" in details
    assert 'value="org.title"' in details


@pytest.mark.asyncio
async def test_a_destination_needing_no_field_has_no_group(client, session):
    item, _ = await _item(
        session, "PF bare", None, _spec("Bare", [], template="b/{source_revision.id}.html")
    )

    html = await _block(client, item)

    assert "rf-group-" not in html
    assert "Path fields" not in html


@pytest.mark.asyncio
async def test_each_destination_needing_fields_is_a_group_in_table_order(client, session):
    item, (a, b) = await _item(
        session,
        "PF two",
        {"org": {"title": "Board"}},
        _spec("Org A", ["org.title_slug"]),
        _spec(
            "Org B",
            ["org.title_slug", "info_item.name"],
            template="b/{org.title_slug}/{info_item.name}/{source_revision.id}.json",
        ),
    )

    html = await _block(client, item)

    assert html.index(f'id="rf-group-{a.id}"') < html.index(f'id="rf-group-{b.id}"')
    assert "Org A" in _group(html, a) and "Org B" in _group(html, b)
    ids = Counter(re.findall(r'\sid="([^"]+)"', html))
    assert [i for i, n in ids.items() if n > 1] == []  # a shared key, no shared id


# ---------------------------------------------------------------------------
# 2. A group
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_group_reads_first_and_edits_behind_edit(client, session):
    item, (a,) = await _item(
        session, "PF read", {"org": {"title": "Liquor Board"}}, _spec("Org", ["org.title_slug"])
    )

    group = _group(await _block(client, item), a)
    view, form = group.split("<form", 1)

    assert "Liquor Board" in view and "liquor_board" in view  # the value and how it renders
    assert "<input" not in view
    assert re.search(r'<button[^>]*id="rf-edit-' + str(a.id) + '"[^>]*>\\s*Edit', view)
    assert 'x-show="editing"' in form.split(">", 1)[0]
    assert f'id="rf-{a.id}-input-org-title"' in form
    assert 'value="Liquor Board"' in form
    assert ">Save<" in form and ">Cancel<" in form


@pytest.mark.asyncio
async def test_a_groups_form_names_its_scope_and_its_own_flash(client, session):
    item, (a,) = await _item(
        session,
        "PF scope",
        {"org": {"title": "T", "title_slug": "custom"}},
        _spec("Org", ["org.title_slug"]),
    )

    form = _group(await _block(client, item), a).split("<form", 1)[1]

    scope = re.findall(r'name="field_scope" value="([^"]+)"', form)
    assert scope == ["org.title", "org.title_slug"]
    assert f'name="flash_id" value="rf-flash-{a.id}"' in form
    assert f'hx-target="#rf-flash-{a.id}"' in form
    assert f'id="rf-flash-{a.id}"' in _group(await _block(client, item), a)


@pytest.mark.asyncio
async def test_the_group_shows_where_the_stored_fields_send_the_destination(client, session):
    item, (a,) = await _item(
        session, "PF path", {"org": {"title": "Board"}}, _spec("Org", ["org.title_slug"])
    )

    group = _group(await _block(client, item), a)

    assert "orgs/board/" in group
    assert f'id="rf-{a.id}-path"' in group


@pytest.mark.asyncio
async def test_with_no_revision_the_path_is_labelled_an_example(client, session):
    """Destinations says "No revision yet": the zeros here must not pass as the real path."""
    item, (a,) = await _item(
        session, "PF example", {"org": {"title": "Board"}}, _spec("Org", ["org.title_slug"])
    )

    group = _group(await _block(client, item), a)

    assert "Path, for an example revision: <code>orgs/board/" in group


@pytest.mark.asyncio
async def test_with_a_revision_the_path_is_the_latest_revisions(client, session):
    item, (a,) = await _item(
        session, "PF real", {"org": {"title": "Board"}}, _spec("Org", ["org.title_slug"])
    )
    binding = await session.scalar(
        select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
    )
    revision = SourceRevision(
        info_source_id=binding.info_source_id,
        content_fingerprint="sha256:" + "d" * 64,
        captured_at=datetime(2026, 5, 2, tzinfo=UTC),
        content_cache_uri="file:///blobs/d.bin",
        source_media_type="text/html",
    )
    session.add(revision)
    await session.flush()

    group = _group(await _block(client, item), a)

    assert f"<span>Path <code>orgs/board/{revision.source_revision_id}.html</code></span>" in group
    assert "example revision" not in group


@pytest.mark.asyncio
async def test_the_picker_selection_is_retired(client, session):
    item, _ = await _item(session, "PF select", None, _spec("Org", ["org.title_slug"]))

    html = await _block(client, item)

    assert "selected_spec" not in html


# ---------------------------------------------------------------------------
# 3. The scoped save
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_group_save_replaces_its_keys_and_keeps_the_rest(client, session):
    item, (a,) = await _item(
        session, "PF save", {"info_item": {"name": "Keep me"}}, _spec("Org", ["org.title_slug"])
    )

    r = await _patch(
        client,
        item,
        field_key="org.title",
        field_value="New Board",
        field_type="string",
        field_scope="org.title",
        flash_id=f"rf-flash-{a.id}",
        allow_destination_change="true",
    )

    assert r.status_code == 200
    await session.refresh(item)
    assert item.rep_fields == {"info_item": {"name": "Keep me"}, "org": {"title": "New Board"}}
    assert r.headers["HX-Retarget"] == "#ii-rep-fields"
    assert json.loads(r.headers["HX-Trigger"])["replicationChanged"] == {"source": "fields"}
    assert 'getElementById("ii-rep-fields-heading")' in r.text


@pytest.mark.asyncio
async def test_a_scoped_override_posted_blank_is_removed(client, session):
    item, (a,) = await _item(
        session,
        "PF override",
        {"org": {"title": "T", "title_slug": "custom"}},
        _spec("Org", ["org.title_slug"]),
    )

    r = await _patch(
        client,
        item,
        field_key=["org.title", "org.title_slug"],
        field_value=["T", ""],
        field_type=["string", "string"],
        field_scope=["org.title", "org.title_slug"],
        allow_destination_change="true",
    )

    assert r.status_code == 200
    await session.refresh(item)
    assert item.rep_fields == {"org": {"title": "T"}}


@pytest.mark.asyncio
async def test_a_move_lands_in_the_groups_flash_and_confirms_the_merged_bag(client, session):
    item, (a,) = await _item(
        session,
        "PF move",
        {"org": {"title": "Old"}, "info_item": {"name": "Keep"}},
        _spec("Org", ["org.title_slug"]),
    )

    r = await _patch(
        client,
        item,
        field_key="org.title",
        field_value="New",
        field_type="string",
        field_scope="org.title",
        flash_id=f"rf-flash-{a.id}",
    )

    assert r.status_code == 409
    vals = json.loads(re.search(r"hx-vals='([^']+)'", r.text).group(1))
    assert json.loads(vals["rep_fields"]) == {
        "org": {"title": "New"},
        "info_item": {"name": "Keep"},
    }
    assert f'hx-target="#rf-flash-{a.id}"' in r.text
    await session.refresh(item)
    assert item.rep_fields["org"]["title"] == "Old"


@pytest.mark.asyncio
async def test_an_unknown_flash_id_falls_back_to_the_blocks_flash(client, session):
    item, (a,) = await _item(
        session, "PF flash", {"org": {"title": "Old"}}, _spec("Org", ["org.title_slug"])
    )

    r = await _patch(
        client,
        item,
        field_key="org.title",
        field_value="New",
        field_type="string",
        field_scope="org.title",
        flash_id='x" onclick="alert(1)',
    )

    assert r.status_code == 409
    assert 'hx-target="#rep-fields-flash"' in r.text
    assert "onclick" not in r.text


# ---------------------------------------------------------------------------
# 4. The live readout
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_readout_answers_for_one_group_with_its_path(client, session):
    item, (a,) = await _item(
        session, "PF readout", {"org": {"title": "Old"}}, _spec("Org", ["org.title_slug"])
    )

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-fields/readout",
        params={
            "group": str(a.id),
            "field_key": "org.title",
            "field_value": "Brand New",
            "field_type": "string",
            "field_scope": "org.title",
        },
        headers=_HEADERS,
    )

    assert r.status_code == 200
    assert f'id="rf-{a.id}-status-org-title" hx-swap-oob="true"' in r.text
    assert "brand_new" in r.text
    assert f'id="rf-{a.id}-path" hx-swap-oob="true"' in r.text
    assert "orgs/brand_new/" in r.text
    await session.refresh(item)
    assert item.rep_fields == {"org": {"title": "Old"}}  # writes nothing


@pytest.mark.asyncio
async def test_the_readout_for_a_group_not_on_this_item_is_empty(client, session):
    item, _ = await _item(session, "PF readout foreign", None, _spec("Org", ["org.title_slug"]))
    other, (foreign,) = await _item(session, "PF other", None, _spec("O2", ["org.title_slug"]))

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-fields/readout",
        params={"group": str(foreign.id), "field_key": "org.title", "field_value": "x"},
        headers=_HEADERS,
    )

    assert r.status_code == 200
    assert "hx-swap-oob" not in r.text
    assert (
        await session.scalar(
            select(InfoItem.rep_fields).where(InfoItem.info_item_id == item.info_item_id)
        )
    ) == {}


@pytest.mark.asyncio
async def test_a_media_groups_path_reads_as_one_outputs_stem(client, session):
    """A media template fills ``media.*`` per output (archiver#687): the one
    render the group shows is a video's ``full``, and must say so."""
    spec = _spec(
        "Media", ["event.date_slug"], template="media/{event.date_slug}/{media.kind}-{media.label}"
    )
    spec.document = {**spec.document, "purpose": "media"}
    item, (assignment,) = await _item(session, "PF media", {"event": {"date_slug": "d"}}, spec)

    group = _group(await _block(client, item), assignment)

    assert "Stem, for a video's <code>full</code> output: <code>media/d/video-video</code>" in group
    assert "for an example revision" not in group
