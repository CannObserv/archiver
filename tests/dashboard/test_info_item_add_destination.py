"""The Replication section's Add a destination flow on InfoItem detail (archiver#654).

``#ii-rep-spec-picker`` (#308's id and routes): collapsed behind one button;
opened, a spec to pick; picked, the fields that spec requires inline with a
live path preview, and Assign with "replicate now". Replaces #308's always-open
table, its Select into the Fields block, and the after-the-fact prompt.

1. Collapsed, open, picked: what each renders, and where focus goes
2. Readiness and the path, before and while typing
3. Assign: the fields, the assignment and the replication in one go
4. Refusals: inline, and nothing written
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from html import unescape

import pytest
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.core.tools.assign_rep_spec import assign_rep_spec
from src.dashboard.routes import info_items as info_items_routes
from tests.dashboard.conftest import read_flash

_HEADERS = {"X-ExeDev-UserID": "ext-add-dest", "X-ExeDev-Email": "adddest@example.com"}
_ORG_PATH = "organizations/{org.title_slug}/{source_revision.id}.{source_revision.ext}"


def _spec(name: str, *required: str, template: str = _ORG_PATH, provider: str = "gcs") -> RepSpec:
    return RepSpec(
        provider=provider,
        name=name,
        schema_version=1,
        document={
            "provider": provider,
            "credentials_alias": "gcs-publication",
            "path_template": template,
            "required_fields": list(required),
        },
    )


async def _item(session, name: str, bag: dict | None = None, *, revision: bool = True):
    item = InfoItem(name=name, rep_fields=bag or {})
    source = InfoSource(url=f"https://example.com/{ULID()}", source_specs=[])
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    latest = None
    if revision:
        latest = SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "b" * 64,
            captured_at=datetime(2026, 5, 2, tzinfo=UTC),
            content_cache_uri="file:///blobs/b.bin",
            source_media_type="text/html",
        )
        session.add(latest)
    await session.flush()
    return item, latest


async def _add(session, *specs: RepSpec) -> None:
    session.add_all(specs)
    await session.flush()


def _url(item, **params) -> str:
    query = "&".join(f"{k}={v}" for k, v in params.items())
    return f"/dashboard/info-items/{item.info_item_id}/rep-spec-picker" + (
        f"?{query}" if query else ""
    )


async def _get(client, item, **params) -> str:
    r = await client.get(_url(item, **params), headers=_HEADERS)
    assert r.status_code == 200
    assert r.headers["cache-control"] == "no-store"
    return r.text


def _assign(client, item, spec, **form):
    return client.post(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-picker/assign",
        data={"rep_spec_id": str(spec.rep_spec_id), **form},
        headers=_HEADERS,
    )


async def _assignments(session, item) -> list[InfoItemRepSpec]:
    return list(
        (
            await session.execute(
                select(InfoItemRepSpec).where(
                    InfoItemRepSpec.info_item_id == item.info_item_id,
                    InfoItemRepSpec.deactivated_at.is_(None),
                )
            )
        ).scalars()
    )


# ---------------------------------------------------------------------------
# 1. Collapsed, open, picked
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_page_shows_the_flow_collapsed_behind_one_button(client, session):
    item, _ = await _item(session, "AD collapsed")
    await _add(session, _spec("Some Spec"))

    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)
    block = r.text[
        r.text.index('id="ii-rep-spec-picker"') : r.text.index("<!-- /ii-rep-spec-picker -->")
    ]

    button = re.search(r'<button[^>]*id="ii-add-destination"[^>]*>', block)
    assert button is not None
    assert f'hx-get="{_url(item, add=1, focus=1)}"' in button.group(0).replace("&amp;", "&")
    assert "<select" not in block and "<table" not in block
    assert "Some Spec" not in block


@pytest.mark.asyncio
async def test_opening_offers_every_unassigned_spec_and_focuses_the_choice(client, session):
    item, _ = await _item(session, "AD open")
    taken = _spec("Taken")
    offered = _spec("Offered")
    await _add(session, taken, offered)
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=taken.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
    )
    await session.flush()

    html = await _get(client, item, add=1, focus=1)

    assert 'id="ii-rep-spec-picker-heading"' in html and "Add a destination" in html
    select_tag = html[html.index("<select") : html.index("</select>")]
    assert f'value="{offered.rep_spec_id}"' in select_tag
    assert f'value="{taken.rep_spec_id}"' not in select_tag
    assert 'getElementById("ii-add-spec")' in html  # focus moves to the choice
    assert 'href="/dashboard/rep-specs/new"' in html
    cancel = re.search(r"<button[^>]*>\s*Cancel", html).group(0)
    assert f'hx-get="{_url(item, focus=1)}"' in cancel.replace("&amp;", "&")


@pytest.mark.asyncio
async def test_a_spec_that_cannot_be_assigned_is_listed_disabled_with_why(client, session):
    item, _ = await _item(session, "AD unwritable")
    await _add(session, _spec("Archive Spec", provider="ia"))

    html = await _get(client, item, add=1)
    option = re.search(r"<option[^>]*>[^<]*Archive Spec[^<]*</option>", html).group(0)

    assert "disabled" in option
    assert "Replicator has no Internet Archive writer yet" in option


@pytest.mark.asyncio
async def test_with_no_specs_the_open_flow_points_at_new_spec(client, session):
    assert await session.scalar(select(func.count()).select_from(RepSpec)) == 0
    item, _ = await _item(session, "AD none")

    html = await _get(client, item, add=1)

    assert "No Replication Specs yet" in html
    assert "<select" not in html
    assert 'href="/dashboard/rep-specs/new"' in html


@pytest.mark.asyncio
async def test_with_every_spec_assigned_the_open_flow_says_so(client, session):
    item, _ = await _item(session, "AD all")
    only = _spec("Only")
    await _add(session, only)
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=only.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
    )
    await session.flush()

    assert "Every Replication Spec is assigned" in await _get(client, item, add=1)


@pytest.mark.asyncio
async def test_picking_a_spec_shows_its_fields_inline_prefilled(client, session):
    item, _ = await _item(session, "AD pick", {"org": {"title": "Liquor Board"}})
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)

    assert f'<option value="{spec.rep_spec_id}" selected' in html
    assert 'id="rf-add-input-org-title"' in html and 'value="Liquor Board"' in html
    assert re.findall(r'name="field_scope" value="([^"]+)"', html) == ["org.title"]
    assert 'id="rf-add-status-org-title"' in html
    # Picking is a change on a select: focus stays there (WCAG 3.2.2).
    assert "getElementById(" not in html.split("</form>")[-1]


@pytest.mark.asyncio
async def test_the_blocks_refetch_url_carries_the_open_and_picked_state(client, session):
    item, _ = await _item(session, "AD carry")
    spec = _spec("Carry")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id, focus=1)
    root = html[html.index("<div") : html.index(">", html.index('id="ii-rep-spec-picker"'))]

    assert f'hx-get="{_url(item, add=1, spec=spec.rep_spec_id)}"' in root.replace("&amp;", "&")
    assert "replicationChanged[detail.source!=='picker'] from:body" in root


@pytest.mark.asyncio
async def test_an_unknown_spec_is_the_open_flow_with_nothing_picked(client, session):
    item, _ = await _item(session, "AD unknown")

    html = await _get(client, item, add=1, spec="not-a-ulid")

    assert "rf-add-input" not in html
    assert "Add a destination" in html


# ---------------------------------------------------------------------------
# 2. Readiness and the path
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_ready_spec_previews_its_path_against_the_latest_revision(client, session):
    item, revision = await _item(session, "AD ready", {"org": {"title": "WSLCB"}})
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)
    path = html[html.index('id="rf-add-path"') :].split("</p>")[0]

    assert f"organizations/wslcb/{revision.source_revision_id}.html" in path
    assert "latest revision" in path
    assert "Ready" in html[html.index('id="rf-add-readiness"') :].split("</p>")[0]


@pytest.mark.asyncio
async def test_with_no_revision_the_preview_is_a_labelled_example(client, session):
    item, _ = await _item(session, "AD example", {"org": {"title": "WSLCB"}}, revision=False)
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)

    assert f"organizations/wslcb/{'0' * 26}.html" in html
    assert "Example occasion" in html


@pytest.mark.asyncio
async def test_a_spec_needing_keys_names_them_and_shows_its_template(client, session):
    item, _ = await _item(session, "AD needs")
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)
    readiness = html[html.index('id="rf-add-readiness"') :].split("</p>")[0]

    assert "Needs" in readiness and "<code>org.title</code>" in readiness
    assert _ORG_PATH in html[html.index('id="rf-add-path"') :].split("</p>")[0]


@pytest.mark.asyncio
async def test_a_spec_that_cannot_render_shows_the_gates_reason(client, session):
    """archiver#312's wording, verbatim."""
    item, _ = await _item(session, "AD slugless", {"org": {"title": "!!!"}})
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)

    assert "org.title &#34;!!!&#34; slugs to nothing (org.title_slug)" in html


@pytest.mark.asyncio
async def test_the_readout_answers_the_unsaved_input_out_of_band(client, session):
    item, revision = await _item(session, "AD readout")
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    r = await client.get(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-picker/readout",
        params={
            "spec": str(spec.rep_spec_id),
            "field_key": "org.title",
            "field_value": "Cannabis Board",
            "field_type": "string",
            "field_scope": "org.title",
        },
        headers=_HEADERS,
    )

    assert r.status_code == 200
    assert 'id="rf-add-status-org-title" hx-swap-oob="true"' in r.text
    assert 'id="rf-add-path" hx-swap-oob="true"' in r.text
    assert f"organizations/cannabis_board/{revision.source_revision_id}.html" in r.text
    assert 'id="rf-add-readiness" hx-swap-oob="true"' in r.text and "Ready" in r.text
    await session.refresh(item)
    assert item.rep_fields == {}


@pytest.mark.asyncio
async def test_replicate_now_is_offered_checked_when_there_is_a_revision(client, session):
    item, _ = await _item(session, "AD offer")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)

    box = re.search(r'<input[^>]*name="replicate_now"[^>]*>', html).group(0)
    assert 'type="checkbox"' in box and "checked" in box and 'value="true"' in box


@pytest.mark.asyncio
async def test_with_no_revision_there_is_nothing_to_replicate_now(client, session):
    item, _ = await _item(session, "AD no offer", revision=False)
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    html = await _get(client, item, add=1, spec=spec.rep_spec_id)

    assert 'name="replicate_now"' not in html
    assert "replicates on the next revision" in html


# ---------------------------------------------------------------------------
# 3. Assign
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_assign_saves_the_fields_assigns_and_collapses(client, session):
    item, _ = await _item(session, "AD assign", {"info_item": {"name": "Keep"}})
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    r = await _assign(
        client,
        item,
        spec,
        field_key="org.title",
        field_value="WSLCB",
        field_type="string",
        field_scope="org.title",
    )

    assert r.status_code == 200
    await session.refresh(item)
    assert item.rep_fields == {"info_item": {"name": "Keep"}, "org": {"title": "WSLCB"}}
    assert [a.rep_spec_id for a in await _assignments(session, item)] == [spec.rep_spec_id]
    assert r.headers["HX-Retarget"] == "#ii-rep-spec-picker"
    assert r.headers["HX-Reswap"] == "outerHTML"
    trigger = json.loads(r.headers["HX-Trigger"])
    assert trigger["replicationChanged"] == {"source": "picker"}
    assert "Assigned RepSpec 'Org Layout'" in trigger["showFlash"]["body"]
    assert 'id="ii-add-destination"' in r.text and "<select" not in r.text
    assert 'getElementById("ii-add-destination")' in r.text


@pytest.mark.asyncio
async def test_assign_with_replicate_now_issues_a_manual_occasion(client, session):
    item, revision = await _item(session, "AD replicate")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    r = await _assign(client, item, spec, replicate_now="true")

    (assignment,) = await _assignments(session, item)
    command = await session.scalar(
        select(ReplicationCommand).where(ReplicationCommand.info_item_rep_spec_id == assignment.id)
    )
    assert command is not None and command.trigger == "manual"
    assert command.source_revision_id == revision.source_revision_id
    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "success"
    assert "Assigned RepSpec 'Plain'" in flash["body"]
    assert f"Replication requested → p/{revision.source_revision_id}.html" in flash["body"]


@pytest.mark.asyncio
async def test_assign_without_replicate_now_issues_nothing(client, session):
    item, _ = await _item(session, "AD quiet")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    r = await _assign(client, item, spec)

    assert r.status_code == 200
    assert await session.scalar(select(func.count()).select_from(ReplicationCommand)) == 0
    assert read_flash(r)["showFlash"]["body"] == "Assigned RepSpec 'Plain'."


@pytest.mark.asyncio
async def test_a_replicate_refusal_keeps_the_assignment_and_warns(client, session):
    item, _ = await _item(session, "AD refused replicate", revision=False)
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    r = await _assign(client, item, spec, replicate_now="true")

    assert len(await _assignments(session, item)) == 1
    flash = read_flash(r)["showFlash"]
    assert flash["level"] == "warning"
    assert flash["body"].startswith("Assigned RepSpec 'Plain'. Not replicated:")


@pytest.mark.asyncio
async def test_a_move_of_another_destination_asks_first_and_confirms_everything(client, session):
    item, _ = await _item(session, "AD move", {"org": {"title": "Old"}})
    existing = _spec("Existing", "org.title_slug")
    new = _spec("New", "org.title_slug", template="n/{org.title_slug}/{source_revision.id}.json")
    await _add(session, existing, new)
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=existing.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
    )
    await session.flush()

    r = await _assign(
        client,
        item,
        new,
        field_key="org.title",
        field_value="Changed",
        field_type="string",
        field_scope="org.title",
        replicate_now="true",
    )

    assert r.status_code == 409
    assert 'hx-target="#rf-add-flash"' in r.text
    vals = json.loads(re.search(r"hx-vals='([^']+)'", r.text).group(1))
    assert json.loads(vals["rep_fields"]) == {"org": {"title": "Changed"}}
    assert vals["rep_spec_id"] == str(new.rep_spec_id)
    assert vals["replicate_now"] == "true"
    assert vals["allow_destination_change"] == "true"
    assert len(await _assignments(session, item)) == 1
    await session.refresh(item)
    assert item.rep_fields == {"org": {"title": "Old"}}


@pytest.mark.asyncio
async def test_the_move_confirm_assigns_with_the_bag_it_warned_about(client, session):
    item, _ = await _item(session, "AD confirm", {"org": {"title": "Old"}})
    spec = _spec("New", "org.title_slug")
    await _add(session, spec)

    r = await _assign(
        client,
        item,
        spec,
        rep_fields=json.dumps({"org": {"title": "Confirmed"}}),
        allow_destination_change="true",
    )

    assert r.status_code == 200
    assert r.headers["HX-Retarget"] == "#ii-rep-spec-picker"
    await session.refresh(item)
    assert item.rep_fields == {"org": {"title": "Confirmed"}}
    assert len(await _assignments(session, item)) == 1


# ---------------------------------------------------------------------------
# 4. Refusals
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_a_spec_still_needing_fields_is_refused_inline(client, session):
    item, _ = await _item(session, "AD missing")
    spec = _spec("Org Layout", "org.title_slug")
    await _add(session, spec)

    r = await _assign(client, item, spec)

    assert r.status_code == 200
    assert r.headers["HX-Retarget"] == "#rf-add-flash"
    assert r.headers["HX-Reswap"] == "innerHTML"
    assert 'id="picker-refusal"' in r.text and 'role="alert"' in r.text
    assert "org.title_slug" in r.text
    assert "HX-Trigger" not in r.headers
    assert await _assignments(session, item) == []


@pytest.mark.asyncio
async def test_a_refused_assign_keeps_none_of_its_fields(client, session):
    """The fields and the assignment are one write: a duplicate rolls both back."""
    item, _ = await _item(session, "AD rollback", {"org": {"title": "Old"}})
    spec = _spec("Dup", template="d/{source_revision.id}.html")
    await _add(session, spec)
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
    )
    await session.commit()
    iid = item.info_item_id  # the refusal's rollback expires the instance

    r = await _assign(
        client,
        item,
        spec,
        field_key="info_item.name",
        field_value="Added",
        field_type="string",
        field_scope="info_item.name",
    )

    assert "already assigned" in r.text
    session.expunge_all()
    stored = await session.scalar(select(InfoItem.rep_fields).where(InfoItem.info_item_id == iid))
    assert stored == {"org": {"title": "Old"}}


@pytest.mark.asyncio
async def test_an_unwritable_provider_is_refused_server_side(client, session):
    item, _ = await _item(session, "AD ia")
    spec = _spec("Archive", provider="ia")
    await _add(session, spec)

    r = await _assign(client, item, spec)

    assert "Replicator has no Internet Archive writer yet" in r.text
    assert await _assignments(session, item) == []


@pytest.mark.asyncio
async def test_a_spec_that_does_not_exist_is_refused_inline(client, session):
    item, _ = await _item(session, "AD gone")

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/rep-spec-picker/assign",
        data={"rep_spec_id": str(ULID())},
        headers=_HEADERS,
    )

    assert r.status_code == 200
    assert "no longer exists" in r.text


@pytest.mark.asyncio
async def test_an_invalid_field_bag_lands_in_the_flash_and_writes_nothing(client, session):
    item, _ = await _item(session, "AD bad bag")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    r = await _assign(
        client,
        item,
        spec,
        field_key="flat",
        field_value="x",
        field_type="string",
        field_scope="flat",
    )

    assert r.status_code == 422
    assert await _assignments(session, item) == []


@pytest.mark.asyncio
async def test_the_old_replicate_prompt_is_gone(client, session):
    item, _ = await _item(session, "AD no prompt")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    r = await _assign(client, item, spec)

    assert "data-replicate-prompt" not in r.text
    assert "Replicate latest revision now?" not in r.text


# ---------------------------------------------------------------------------
# 5. Carried over from #308's picker
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_the_block_refetches_on_a_siblings_replication_change_only(client, session):
    item, _ = await _item(session, "AD listener")

    r = await client.get(f"/dashboard/info-items/{item.info_item_id}", headers=_HEADERS)

    block = r.text[r.text.index('id="ii-rep-spec-picker"') :]
    root = block[: block.index(">")]
    assert "replicationChanged[detail.source!=='picker'] from:body" in root
    assert 'hx-swap="outerHTML"' in root
    assert 'hx-disinherit="*"' in root


@pytest.mark.asyncio
async def test_a_refetch_moves_no_focus(client, session):
    item, _ = await _item(session, "AD refetch")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    text = await _get(client, item, add=1, spec=spec.rep_spec_id)

    assert "el.focus()" not in text


@pytest.mark.asyncio
async def test_assign_disables_its_button_in_flight(client, session):
    """#308 CR 2. htmx reads hx-disabled-elt from the element that issues the
    request - the form - so on the button it guards nothing, and a double
    click answers a success with "already assigned"."""
    item, _ = await _item(session, "AD double click")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    text = await _get(client, item, add=1, spec=spec.rep_spec_id)

    form = text[text.index('<form id="rf-add-form"') :]
    root = form[: form.index(">")]
    assert 'hx-disabled-elt="find button[type=submit]"' in root
    # The live readout inside the form would inherit it, and its `find` from a
    # div with no button logs an htmx error on every keystroke (#654, 8001).
    assert 'hx-disinherit="hx-disabled-elt"' in root


@pytest.mark.asyncio
async def test_assign_leaves_the_spec_for_assign_rep_spec_to_load_under_its_lock(
    client, session, monkeypatch
):
    """#308 CR 1. A RepSpec the route loaded first keeps its attributes when
    assign_rep_spec re-reads it FOR UPDATE (no populate_existing), so a draft
    edited in between would be gated on its old document and frozen on the new."""
    item, _ = await _item(session, "AD lock order")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)
    session.expunge(spec)
    seen = []

    async def spy(db, **kw):
        seen.append(any(isinstance(o, RepSpec) for o in db.identity_map.values()))
        return await assign_rep_spec(db, **kw)

    monkeypatch.setattr(info_items_routes, "assign_rep_spec", spy)

    r = await _assign(client, item, spec)

    assert r.status_code == 200
    assert "replicationChanged" in read_flash(r)
    assert seen == [False]


@pytest.mark.asyncio
async def test_assign_on_an_unknown_item_is_404(client):
    r = await client.post(
        f"/dashboard/info-items/{ULID()}/rep-spec-picker/assign",
        data={"rep_spec_id": str(ULID())},
        headers=_HEADERS,
    )

    assert r.status_code == 404
    assert "text/html" in r.headers["content-type"]


@pytest.mark.asyncio
async def test_the_full_page_assign_route_stays_retired(client, session):
    item, _ = await _item(session, "AD retired")
    spec = _spec("Plain", template="p/{source_revision.id}.html")
    await _add(session, spec)

    r = await client.post(
        f"/dashboard/info-items/{item.info_item_id}/assign-rep-spec",
        data={"rep_spec_id": str(spec.rep_spec_id)},
        headers=_HEADERS,
    )

    assert r.status_code in (404, 405)
    assert await _assignments(session, item) == []


@pytest.mark.asyncio
async def test_a_duplicate_is_refused_inline(client, session):
    item, _ = await _item(session, "AD duplicate")
    spec = _spec("Shared", template="p/{source_revision.id}.html")
    await _add(session, spec)
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime.now(UTC),
        )
    )
    await session.flush()

    r = await _assign(client, item, spec)

    refusal = r.text[r.text.index('id="picker-refusal"') :]
    assert "already assigned" in refusal
    assert "Shared" in refusal
    assert len(await _assignments(session, item)) == 1


@pytest.mark.asyncio
async def test_an_invalid_document_is_refused_server_side(client, session):
    """#334: assigning would freeze a document no save route accepts."""
    item, _ = await _item(session, "AD invalid")
    spec = _spec("307 Org Layout", template="p/{source_revision.id}.html")
    spec.document = {**spec.document, "version": 1, "bucket": "test-bucket"}
    await _add(session, spec)

    r = await _assign(client, item, spec)

    assert "replicationChanged" not in r.headers.get("HX-Trigger", "")
    refusal = unescape(r.text[r.text.index('id="picker-refusal"') :])
    assert "RepSpec '307 Org Layout' cannot be assigned" in refusal
    assert "Additional properties are not allowed" in refusal
    assert "Edit it if it has never been assigned; otherwise create a corrected spec." in refusal
    assert await _assignments(session, item) == []


@pytest.mark.asyncio
async def test_the_refusal_names_the_raw_field_that_slugs_to_nothing(client, session):
    """#312: the operator typed org.title, so the refusal names it."""
    item, _ = await _item(session, "AD slugless", {"org": {"title": "!!!"}})
    spec = _spec("Slugged", "org.title_slug")
    await _add(session, spec)

    r = await _assign(client, item, spec)

    refusal = unescape(r.text[r.text.index('id="picker-refusal"') :])
    assert "cannot render" in refusal
    assert 'org.title "!!!" slugs to nothing (org.title_slug)' in refusal
    assert await _assignments(session, item) == []


# ---------------------------------------------------------------------------
# A media spec (archiver#687)
# ---------------------------------------------------------------------------


def _media_spec(name: str) -> RepSpec:
    spec = _spec(
        name, "event.date_slug", template="media/{event.date_slug}/{media.kind}-{media.label}"
    )
    spec.document = {**spec.document, "purpose": "media"}
    return spec


@pytest.mark.asyncio
async def test_a_media_spec_is_marked_in_the_choice(client, session):
    item, _ = await _item(session, "AD media choice")
    media = _media_spec("Hearing media")
    await _add(session, media)

    html = await _get(client, item, add=1)

    option = re.search(rf'<option value="{media.rep_spec_id}"[^>]*>([^<]+)<', html).group(1)
    assert option.endswith("- media: never replicated")


@pytest.mark.asyncio
async def test_picking_a_media_spec_offers_no_replicate_now(client, session):
    """Issuance refuses a media assignment, so a checked box would assign it and
    then report a refusal; with no revision, "replicates on the next revision"
    would be false too."""
    with_revision, _ = await _item(session, "AD media offer", {"event": {"date_slug": "d"}})
    without, _ = await _item(
        session, "AD media none", {"event": {"date_slug": "d"}}, revision=False
    )
    media = _media_spec("Hearing media")
    await _add(session, media)

    for item in (with_revision, without):
        html = await _get(client, item, add=1, spec=media.rep_spec_id)

        assert 'name="replicate_now"' not in html
        assert "replicates on the next revision" not in html
        assert "A media destination files preserved media and is never replicated." in html
        assert "Stem, for a video's <code>full</code> output" in html
        assert "<code>media/d/video-video</code>" in html
