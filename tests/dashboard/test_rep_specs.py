"""Tests for /dashboard/rep-specs/ routes."""

import json
import re
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select
from ulid import ULID

from src.core.models import (
    AppUser,
    InfoItem,
    InfoItemRepSpec,
    InfoItemSource,
    InfoSource,
    ReplicationCommand,
    RepSpec,
    SourceRevision,
)
from src.dashboard.routes import rep_specs as rep_specs_routes
from tests.dashboard.conftest import poll_sync_violations, read_flash

_HEADERS = {"X-ExeDev-UserID": "ext-repspecs", "X-ExeDev-Email": "repspecs@example.com"}
_LIST_URL = "/dashboard/rep-specs/"
_NEW_URL = "/dashboard/rep-specs/new"


_GCS_DOC = {
    "provider": "gcs",
    "credentials_alias": "gcs-publication",
    "path_template": "items/{source_revision.id}.json",
    "required_fields": [],
}


def _make_rep_spec(name: str = "Test Spec", provider: str = "gcs") -> RepSpec:
    doc = {
        "provider": provider,
        "credentials_alias": "gcs-publication",
        "path_template": "items/{source_revision.id}.json",
        "required_fields": [],
    }
    return RepSpec(provider=provider, name=name, schema_version=1, document=doc)


# ---------------------------------------------------------------------------
# GET /dashboard/rep-specs/
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_list_unauthenticated_redirects(client):
    r = await client.get(_LIST_URL, follow_redirects=False)
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_list_empty_returns_200(client):
    r = await client.get(_LIST_URL, headers=_HEADERS)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


@pytest.mark.asyncio
async def test_list_shows_spec_name(client, session):
    spec = _make_rep_spec("Visible Spec")
    session.add(spec)
    await session.flush()

    r = await client.get(_LIST_URL, headers=_HEADERS)
    assert r.status_code == 200
    assert "Visible Spec" in r.text


@pytest.mark.asyncio
async def test_list_provider_filter(client, session):
    session.add(_make_rep_spec("GCS Spec", "gcs"))
    gdrive_doc = {
        "provider": "gdrive",
        "credentials_alias": "gcs-publication",
        "path_template": "{source_revision.id}",
        "required_fields": [],
    }
    session.add(
        RepSpec(provider="gdrive", name="GDrive Spec", schema_version=1, document=gdrive_doc)
    )
    await session.flush()

    r = await client.get(_LIST_URL + "?provider=gcs", headers=_HEADERS)
    assert r.status_code == 200
    assert "GCS Spec" in r.text
    assert "GDrive Spec" not in r.text


# ---------------------------------------------------------------------------
# GET /dashboard/rep-specs/{id}
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_detail_unauthenticated_redirects(client, session):
    spec = _make_rep_spec("Detail Unauth")
    session.add(spec)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", follow_redirects=False)
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_detail_not_found_returns_404(client):
    r = await client.get(f"/dashboard/rep-specs/{ULID()}", headers=_HEADERS)
    assert r.status_code == 404
    assert "text/html" in r.headers["content-type"]


@pytest.mark.asyncio
async def test_detail_shows_spec_info(client, session):
    spec = _make_rep_spec("Detail Spec")
    session.add(spec)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert "Detail Spec" in r.text
    assert "gcs" in r.text


@pytest.mark.asyncio
async def test_detail_shows_active_assignments(client, session):
    spec = _make_rep_spec("Assigned Spec")
    session.add(spec)
    await session.flush()

    item = InfoItem(name="Assigned Item")
    session.add(item)
    await session.flush()

    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert "Assigned Item" in r.text


@pytest.mark.asyncio
async def test_detail_assignment_has_deactivate_button(client, session):
    """Assignments can be deactivated from the RepSpec screen too (#80), reusing
    the existing DELETE /info-items/{id}/rep-spec-assignments/{aid} endpoint."""
    spec = _make_rep_spec("Deactivatable Spec")
    session.add(spec)
    await session.flush()
    item = InfoItem(name="Assigned Item 2")
    session.add(item)
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'id="rep-spec-assignments"' in r.text
    assert (
        f'hx-delete="/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{assignment.id}"' in r.text
    )
    assert 'hx-target="#rep-spec-assignments"' in r.text
    assert "Deactivate" in r.text


@pytest.mark.asyncio
async def test_deactivate_assignment_rerenders_section(client, session):
    """Deactivating re-renders the whole Active Assignments section: the row is
    gone, the count decrements, and the empty-state shows once none remain (#80)."""
    spec = _make_rep_spec("Section Spec")
    session.add(spec)
    await session.flush()
    item_a = InfoItem(name="Assign-A")
    item_b = InfoItem(name="Assign-B")
    session.add(item_a)
    session.add(item_b)
    await session.flush()
    a = InfoItemRepSpec(
        info_item_id=item_a.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    b = InfoItemRepSpec(
        info_item_id=item_b.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 2, tzinfo=UTC),
    )
    session.add(a)
    session.add(b)
    await session.flush()

    # Deactivate A → section re-renders with only B and count (1).
    r = await client.delete(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{a.id}", headers=_HEADERS
    )
    assert r.status_code == 200
    assert 'id="rep-spec-assignments"' in r.text
    assert "Assign-B" in r.text
    assert "Assign-A" not in r.text
    assert "Active Assignments (1)" in r.text

    # Reload consistency: A stays gone, B remains.
    r2 = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert "Assign-A" not in r2.text
    assert "Assign-B" in r2.text

    # Deactivate B → empty-state.
    r3 = await client.delete(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{b.id}", headers=_HEADERS
    )
    assert r3.status_code == 200
    assert "No active assignments." in r3.text


@pytest.mark.asyncio
async def test_deactivate_assignment_moves_focus_on_swap_only(client, session):
    """The swap fragment focuses the section heading; a plain page load does not (#80 CR15)."""
    spec = _make_rep_spec("Focus Spec")
    session.add(spec)
    await session.flush()
    item = InfoItem(name="Focus Item")
    session.add(item)
    await session.flush()
    a = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(a)
    await session.flush()

    page = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert 'id="rep-spec-assignments-heading"' in page.text
    assert 'getElementById("rep-spec-assignments-heading")' not in page.text  # no focus on load

    swap = await client.delete(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{a.id}", headers=_HEADERS
    )
    assert 'getElementById("rep-spec-assignments-heading")' in swap.text  # focus after swap


@pytest.mark.asyncio
async def test_deactivate_assignment_is_idempotent(client, session):
    """A repeat deactivate does not overwrite the original deactivated_at (#80 CR14)."""
    spec = _make_rep_spec("Idem Spec")
    session.add(spec)
    await session.flush()
    item = InfoItem(name="Idem Item")
    session.add(item)
    await session.flush()
    a = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(a)
    await session.flush()

    r1 = await client.delete(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{a.id}", headers=_HEADERS
    )
    assert r1.status_code == 200
    await session.refresh(a)
    first_ts = a.deactivated_at
    assert first_ts is not None

    r2 = await client.delete(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{a.id}", headers=_HEADERS
    )
    assert r2.status_code == 200
    await session.refresh(a)
    assert a.deactivated_at == first_ts  # unchanged


@pytest.mark.asyncio
async def test_deactivate_assignment_wrong_spec_404(client, session):
    """An assignment under a different spec cannot be deactivated via this spec (#80)."""
    spec_a = _make_rep_spec("Spec A")
    spec_b = _make_rep_spec("Spec B")
    session.add(spec_a)
    session.add(spec_b)
    await session.flush()
    item = InfoItem(name="Cross Item")
    session.add(item)
    await session.flush()
    assignment_b = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec_b.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment_b)
    await session.flush()

    r = await client.delete(
        f"/dashboard/rep-specs/{spec_a.rep_spec_id}/assignments/{assignment_b.id}",
        headers=_HEADERS,
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_deactivate_assignment_unauthenticated_redirects(client, session):
    spec = _make_rep_spec("Auth Spec")
    session.add(spec)
    await session.flush()
    item = InfoItem(name="Auth Item")
    session.add(item)
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()

    r = await client.delete(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{assignment.id}",
        follow_redirects=False,
    )
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_detail_uses_entity_card_eyebrow(client, session):
    """RepSpec detail converges on entity-card + eyebrow; grid uses __item; id copyable (#80)."""
    spec = _make_rep_spec("Eyebrow Spec")
    session.add(spec)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'class="eyebrow">Replication Specification<' in r.text
    assert "entity-card__header" in r.text
    assert 'aria-label="Breadcrumb"' not in r.text
    assert 'id="rep-spec-heading"' in r.text
    # detail-grid uses __item wrappers, not bare <dl><dt><dd> (the misalignment bug).
    assert "<dt>" not in r.text
    assert "writeText(v)" in r.text


@pytest.mark.asyncio
async def test_detail_public_url_open_button(client, session):
    """A public_url writeback target opens via the shared 'Open ↗' button."""
    spec = _make_rep_spec("Public-URL Spec")
    session.add(spec)
    await session.flush()

    item = InfoItem(name="Public-URL Item")
    session.add(item)
    await session.flush()

    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
        public_url="https://cdn.example.com/items/thing.json",
    )
    session.add(assignment)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'href="https://cdn.example.com/items/thing.json"' in r.text
    assert ">Open ↗</a>" in r.text


@pytest.mark.asyncio
async def test_detail_non_http_public_url_gets_no_open_button(client, session):
    """A non-http(s) public_url (gs://, or a javascript: injection attempt) gets
    no clickable Open affordance — open_button guards the scheme (#78 CR7)."""
    spec = _make_rep_spec("Non-HTTP Spec")
    session.add(spec)
    await session.flush()

    item = InfoItem(name="Non-HTTP Item")
    session.add(item)
    await session.flush()

    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
        public_url="javascript:alert(document.cookie)",
    )
    session.add(assignment)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert ">Open ↗</a>" not in r.text
    assert 'href="javascript:' not in r.text


# ---------------------------------------------------------------------------
# GET /dashboard/rep-specs/new
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_new_unauthenticated_redirects(client):
    r = await client.get(_NEW_URL, follow_redirects=False)
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_new_returns_form(client):
    r = await client.get(_NEW_URL, headers=_HEADERS)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]
    assert "provider" in r.text


@pytest.mark.asyncio
async def test_new_form_hint_states_the_alias_rule(client):
    """The alias rule refuses names on save (archiver#276), so the form says what passes."""
    r = await client.get(_NEW_URL, headers=_HEADERS)
    hint = r.text.split('id="doc-hint"', 1)[1].split("</p>", 1)[0]
    assert "credentials_alias" in hint
    assert "gcs-publication" in hint


# ---------------------------------------------------------------------------
# POST /dashboard/rep-specs/new
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_create_unauthenticated_redirects(client):
    r = await client.post(
        _NEW_URL,
        data={"provider": "gcs", "name": "Test", "document": "{}"},
        follow_redirects=False,
    )
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_create_valid_spec_redirects_to_detail(client):
    r = await client.post(
        _NEW_URL,
        data={
            "provider": "gcs",
            "name": "Create Via Dashboard",
            "document": json.dumps(_GCS_DOC),
        },
        headers=_HEADERS,
        follow_redirects=False,
    )
    assert r.status_code in (302, 303)
    assert "/dashboard/rep-specs/" in r.headers["location"]


@pytest.mark.asyncio
async def test_create_invalid_json_rerenders_form(client):
    r = await client.post(
        _NEW_URL,
        data={"provider": "gcs", "name": "Bad", "document": "not-json"},
        headers=_HEADERS,
        follow_redirects=False,
    )
    assert r.status_code == 200
    assert "error" in r.text.lower() or "invalid" in r.text.lower()
    assert "not-json" in r.text  # document_raw round-trips into server response


@pytest.mark.asyncio
async def test_create_invalid_schema_rerenders_form(client):
    r = await client.post(
        _NEW_URL,
        data={"provider": "gcs", "name": "Bad Schema", "document": json.dumps({"provider": "gcs"})},
        headers=_HEADERS,
        follow_redirects=False,
    )
    assert r.status_code == 200
    assert "error" in r.text.lower() or "invalid" in r.text.lower()
    assert "Bad Schema" in r.text  # name round-trips into server response


# ---------------------------------------------------------------------------
# Document editing (archiver#83, tiers 1+2)
#
# The card is editable only while the RepSpec is a draft (zero assignment rows,
# active or deactivated). Assigned specs render read-only with the assignment
# count and a pointer to the clone+migrate flow (#95).
# ---------------------------------------------------------------------------

_DOC_URL = "/dashboard/rep-specs/{}/document"


async def _assigned_spec(session, *, name: str = "Assigned", deactivated: bool = False) -> RepSpec:
    spec = _make_rep_spec(name)
    session.add(spec)
    await session.flush()
    item = InfoItem(name=f"item-{name}")
    session.add(item)
    await session.flush()
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime(2026, 4, 1, tzinfo=UTC),
            deactivated_at=datetime(2026, 5, 1, tzinfo=UTC) if deactivated else None,
        )
    )
    await session.flush()
    return spec


@pytest.mark.asyncio
async def test_draft_detail_shows_document_editor(client, session):
    spec = _make_rep_spec("Draft Spec")
    session.add(spec)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'id="rep-spec-document-card"' in r.text
    assert f'hx-post="{_DOC_URL.format(spec.rep_spec_id)}"' in r.text
    assert 'name="document"' in r.text


@pytest.mark.asyncio
async def test_assigned_detail_hides_document_editor(client, session):
    spec = await _assigned_spec(session, name="Frozen Spec")

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'name="document"' not in r.text
    assert "frozen" in r.text.lower()


@pytest.mark.asyncio
async def test_deactivated_assignment_still_freezes_editor(client, session):
    """A deactivated assignment still means a run happened under this document."""
    spec = await _assigned_spec(session, name="Once Assigned", deactivated=True)

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert 'name="document"' not in r.text


@pytest.mark.asyncio
async def test_update_document_on_draft_persists(client, session):
    spec = _make_rep_spec("Editable")
    session.add(spec)
    await session.flush()
    await session.commit()

    new_doc = dict(_GCS_DOC, path_template="corrected/{source_revision.id}.json")
    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers=_HEADERS,
        data={"document": json.dumps(new_doc)},
        follow_redirects=False,
    )
    assert r.status_code == 303, r.text

    await session.refresh(spec)
    assert spec.document["path_template"] == "corrected/{source_revision.id}.json"
    assert spec.updated_at is not None


@pytest.mark.asyncio
async def test_update_document_htmx_swaps_card_with_toast(client, session):
    spec = _make_rep_spec("Htmx Editable")
    session.add(spec)
    await session.flush()
    await session.commit()

    new_doc = dict(_GCS_DOC, path_template="swapped/{source_revision.id}.json")
    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers={**_HEADERS, "HX-Request": "true"},
        data={"document": json.dumps(new_doc)},
    )
    assert r.status_code == 200
    assert 'id="rep-spec-document-card"' in r.text
    assert "showFlash" in r.headers.get("HX-Trigger", "")
    assert "swapped/" in r.text


@pytest.mark.asyncio
async def test_update_document_invalid_json_rerenders_with_error(client, session):
    spec = _make_rep_spec("Bad JSON")
    session.add(spec)
    await session.flush()
    await session.commit()
    original = dict(spec.document)

    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers={**_HEADERS, "HX-Request": "true"},
        data={"document": "{not json"},
    )
    assert r.status_code == 200
    assert 'role="alert"' in r.text
    assert "{not json" in r.text  # operator's text preserved

    await session.refresh(spec)
    assert spec.document == original


@pytest.mark.asyncio
async def test_update_document_schema_error_rerenders_with_error(client, session):
    spec = _make_rep_spec("Bad Schema")
    session.add(spec)
    await session.flush()
    await session.commit()

    bad = dict(_GCS_DOC)
    del bad["path_template"]
    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers={**_HEADERS, "HX-Request": "true"},
        data={"document": json.dumps(bad)},
    )
    assert r.status_code == 200
    assert 'role="alert"' in r.text
    assert "path_template" in r.text


@pytest.mark.asyncio
async def test_update_document_provider_change_rejected(client, session):
    spec = _make_rep_spec("Provider Freeze")
    session.add(spec)
    await session.flush()
    await session.commit()

    swapped = dict(_GCS_DOC, provider="gdrive")
    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers={**_HEADERS, "HX-Request": "true"},
        data={"document": json.dumps(swapped)},
    )
    assert r.status_code == 200
    assert 'role="alert"' in r.text
    assert "immutable" in r.text.lower()


@pytest.mark.asyncio
async def test_update_document_on_assigned_spec_rejected(client, session):
    spec = await _assigned_spec(session, name="Frozen Post")
    await session.commit()
    original = dict(spec.document)

    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers={**_HEADERS, "HX-Request": "true"},
        data={"document": json.dumps(dict(_GCS_DOC, path_template="nope/{info_item_id}"))},
    )
    assert r.status_code == 200
    assert 'role="alert"' in r.text

    await session.refresh(spec)
    assert spec.document == original


@pytest.mark.asyncio
async def test_update_document_unauthenticated_redirects(client, session):
    spec = _make_rep_spec("Unauth Doc")
    session.add(spec)
    await session.flush()
    await session.commit()

    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        data={"document": json.dumps(_GCS_DOC)},
        follow_redirects=False,
    )
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_update_document_not_found_returns_404(client):
    r = await client.post(
        _DOC_URL.format("01J0000000000000000000000Z"),
        headers=_HEADERS,
        data={"document": json.dumps(_GCS_DOC)},
    )
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_detail_shows_updated_at_once_edited(client, session):
    spec = _make_rep_spec("Edited Spec")
    spec.updated_at = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)
    session.add(spec)
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)
    assert r.status_code == 200
    assert "2026-06-01" in r.text


@pytest.mark.asyncio
async def test_non_htmx_document_error_rerenders_full_page_without_focus_scripts(client, session):
    """The no-JS 422 fallback must not emit the HTMX focus scripts (CR round 1).

    `swapped` is shared by _document_card.html and _assignments.html; leaking it
    into the full-page render made both fire, and the assignments one stole focus
    away from the announced error.
    """
    spec = _make_rep_spec("No JS Error")
    session.add(spec)
    await session.flush()
    await session.commit()

    bad = dict(_GCS_DOC)
    del bad["path_template"]
    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers=_HEADERS,  # no HX-Request
        data={"document": json.dumps(bad)},
    )
    assert r.status_code == 422
    assert 'role="alert"' in r.text  # error is still announced
    assert "getElementById" not in r.text  # neither focus script rendered
    assert json.dumps(bad) in r.text or "credentials_alias" in r.text  # input preserved


@pytest.mark.asyncio
async def test_htmx_document_error_still_moves_focus(client, session):
    """Guard the other side: the HTMX partial must keep its focus script."""
    spec = _make_rep_spec("Htmx Focus")
    session.add(spec)
    await session.flush()
    await session.commit()

    bad = dict(_GCS_DOC)
    del bad["path_template"]
    r = await client.post(
        _DOC_URL.format(spec.rep_spec_id),
        headers={**_HEADERS, "HX-Request": "true"},
        data={"document": json.dumps(bad)},
    )
    assert r.status_code == 200
    assert "rep-spec-document-heading" in r.text
    assert "getElementById" in r.text


# ---------------------------------------------------------------------------
# Replication state on the RepSpec's assignment table (archiver#171)
# ---------------------------------------------------------------------------
#
# The same question the InfoItem hub answers, asked from the other side: a spec
# owner looking at "which items does this replicate?" needs to know which of
# them actually did.


@pytest.mark.asyncio
async def test_detail_renders_the_latest_occasion_per_assignment(client, session):
    spec = _make_rep_spec("Occasion Spec")
    source = InfoSource(url="https://example.com/occasion", source_specs=[])
    item = InfoItem(name="Occasion Item")
    session.add_all([spec, source, item])
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + "a" * 64,
        captured_at=datetime(2026, 4, 2, tzinfo=UTC),
    )
    session.add_all([assignment, revision])
    await session.flush()
    session.add(
        ReplicationCommand(
            command_id="cmd-repspec-view",
            info_item_rep_spec_id=assignment.id,
            source_revision_id=revision.source_revision_id,
            info_source_id=source.info_source_id,
            provider="gcs",
            credentials_alias="gcs-publication",
            media_type="text/html",
            state="skipped",
            reason="blob_absent",
            closed_at=datetime(2026, 4, 3, tzinfo=UTC),
        )
    )
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    assert r.status_code == 200
    assert "cmd-repspec-view" in r.text
    assert "blob_absent" in r.text


@pytest.mark.asyncio
async def test_the_assignments_column_reads_last_run_like_the_items_destinations(client, session):
    """#654: one word for one thing on both screens."""
    spec = _make_rep_spec("Last Run Spec")
    item = InfoItem(name="Last Run Item")
    session.add_all([spec, item])
    await session.flush()
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime(2026, 4, 1, tzinfo=UTC),
        )
    )
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    table = r.text[r.text.index('id="rep-spec-assignments"') :]
    assert '<th class="data-table__th">Last run</th>' in table
    assert '<th class="data-table__th">Replication</th>' not in table


@pytest.mark.asyncio
async def test_detail_says_when_an_assignment_has_never_replicated(client, session):
    spec = _make_rep_spec("Untouched Spec")
    item = InfoItem(name="Untouched Item")
    session.add_all([spec, item])
    await session.flush()
    session.add(
        InfoItemRepSpec(
            info_item_id=item.info_item_id,
            rep_spec_id=spec.rep_spec_id,
            activated_at=datetime(2026, 4, 1, tzinfo=UTC),
        )
    )
    await session.flush()

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    assert r.status_code == 200
    assert "Never replicated" in r.text


# ---------------------------------------------------------------------------
# POST /dashboard/rep-specs/{id}/assignments/{aid}/replicate  (archiver#171 CR #32)
# ---------------------------------------------------------------------------
#
# The RepSpec screen is the natural entry point for "this spec's assignments are
# all stale". Rendering the state there while forcing a navigation hop per item
# to act on it makes the diagnosis useless.


async def _spec_with_replicable_assignment(session, *, name: str, url: str):
    spec = _make_rep_spec(name)
    source = InfoSource(url=url, source_specs=[])
    item = InfoItem(name=f"{name} Item", rep_fields={})
    session.add_all([spec, source, item])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add_all(
        [
            assignment,
            SourceRevision(
                info_source_id=source.info_source_id,
                content_fingerprint="sha256:" + "b" * 64,
                captured_at=datetime(2026, 4, 2, tzinfo=UTC),
                content_cache_uri="file:///blobs/b.bin",
                source_media_type="text/html",
            ),
        ]
    )
    await session.flush()
    return spec, assignment


@pytest.mark.asyncio
async def test_replicate_now_from_the_rep_spec_screen(client, session):
    spec, assignment = await _spec_with_replicable_assignment(
        session, name="Actionable Spec", url="https://example.com/actionable"
    )

    r = await client.post(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{assignment.id}/replicate",
        headers=_HEADERS,
    )

    assert r.status_code == 200
    # The whole section re-renders, matching the DELETE beside it — the row shape
    # here is the RepSpec table's, not the InfoItem hub's.
    assert 'id="rep-spec-assignments"' in r.text
    # Focus moves to the section heading: the swap destroys the clicked button
    # (CR #37), the same reason the Deactivate beside it does this.
    assert 'getElementById("rep-spec-assignments-heading")' in r.text
    assert "requested" in r.text
    assert read_flash(r)["showFlash"]["level"] == "success"


@pytest.mark.asyncio
async def test_rep_spec_replicate_records_the_operator_who_clicked(client, session):
    """archiver#653: the RepSpec screen's click is as manual as the hub's."""
    spec, assignment = await _spec_with_replicable_assignment(
        session, name="Clicked Spec", url="https://example.com/clicked-spec"
    )

    r = await client.post(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{assignment.id}/replicate",
        headers=_HEADERS,
    )

    assert r.status_code == 200
    user = (
        await session.execute(
            select(AppUser).where(AppUser.external_id == _HEADERS["X-ExeDev-UserID"])
        )
    ).scalar_one()
    [command] = (await session.execute(select(ReplicationCommand))).scalars().all()
    assert (command.trigger, command.requested_by) == ("manual", user.id)
    # The shared badge macro carries the note here too.
    assert re.findall(r'data-replication-trigger="[^"]*"[^>]*>([^<]*)<', r.text) == ["manual"]


@pytest.mark.asyncio
async def test_the_rep_spec_replicate_button_disables_itself_in_flight(client, session):
    """The same guard as the hub's, tested separately: a template edit could drop
    it from one screen while the other's test stayed green (CR #45)."""
    spec, _ = await _spec_with_replicable_assignment(
        session, name="Guarded Spec", url="https://example.com/guarded"
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    assert r.status_code == 200
    replicate_button = r.text.split("Replicate now")[0].rsplit("<button", 1)[1]
    assert 'hx-disabled-elt="this"' in replicate_button
    assert 'hx-target="#rep-spec-assignments"' in replicate_button


@pytest.mark.asyncio
async def test_rep_spec_replicate_rejects_a_foreign_assignment(client, session):
    """The assignment id is untrusted input; it must belong to this spec."""
    _, assignment = await _spec_with_replicable_assignment(
        session, name="Owned Spec", url="https://example.com/owned"
    )
    other = _make_rep_spec("Other Spec")
    session.add(other)
    await session.flush()

    r = await client.post(
        f"/dashboard/rep-specs/{other.rep_spec_id}/assignments/{assignment.id}/replicate",
        headers=_HEADERS,
    )

    assert r.status_code == 404


@pytest.mark.asyncio
async def test_rep_spec_replicate_refuses_without_a_source_binding(client, session):
    """No binding at all — a wiring gap, distinct from "nothing captured yet"."""
    spec = _make_rep_spec("Unbound Spec")
    item = InfoItem(name="Unbound Item", rep_fields={})
    session.add_all([spec, item])
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()

    r = await client.post(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{assignment.id}/replicate",
        headers=_HEADERS,
    )

    # 200, not 422: htmx discards a 4xx, so the refusal rides the flash (CR #36).
    assert r.status_code == 200
    assert "no active source binding" in read_flash(r)["showFlash"]["body"]


@pytest.mark.asyncio
async def test_rep_spec_replicate_refuses_without_a_revision(client, session):
    """Bound, but never captured — the condition the previous test's name claimed
    and did not check (CR #39)."""
    spec = _make_rep_spec("Uncaptured Spec")
    source = InfoSource(url="https://example.com/uncaptured", source_specs=[])
    item = InfoItem(name="Uncaptured Item", rep_fields={})
    session.add_all([spec, source, item])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()

    r = await client.post(
        f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments/{assignment.id}/replicate",
        headers=_HEADERS,
    )

    assert r.status_code == 200
    assert "not been captured yet" in read_flash(r)["showFlash"]["body"]


# ---------------------------------------------------------------------------
# Unwritable providers are disabled, not hidden (gdrive, ia)
#
# Replicator writes for gcs only (CannObserv/replicator#29): a spec authored
# against the other two freezes on assignment (#83) and then fails every
# occasion with a fact this service cannot repair. The enum stays visible so
# the vocabulary does; the gate is server-side as well, because a
# template-only gate is the #167 defect class.
# ---------------------------------------------------------------------------


def _option_tag(html: str, provider: str) -> str:
    match = re.search(rf'<option value="{provider}"[^>]*>', html)
    assert match is not None, f"no <option> for {provider}"
    return match.group(0)


@pytest.mark.asyncio
async def test_new_form_lists_unwritable_providers_disabled(client):
    r = await client.get(_NEW_URL, headers=_HEADERS)

    assert r.status_code == 200
    assert "disabled" not in _option_tag(r.text, "gcs")
    for provider in ("gdrive", "ia"):
        assert "disabled" in _option_tag(r.text, provider)
    assert "writer" in r.text  # the reason is shown beside the option, not implied


@pytest.mark.asyncio
@pytest.mark.parametrize("provider", ["gdrive", "ia"])
async def test_create_refuses_an_unwritable_provider_server_side(client, session, provider):
    """A direct POST cannot bypass the disabled option."""
    r = await client.post(
        _NEW_URL,
        data={
            "provider": provider,
            "name": "Not Yet",
            "document": json.dumps({**_GCS_DOC, "provider": provider}),
        },
        headers=_HEADERS,
        follow_redirects=False,
    )

    assert r.status_code == 200
    assert "writer" in r.text
    assert "Not Yet" in r.text  # name round-trips into the re-rendered form
    count = (await session.execute(select(func.count()).select_from(RepSpec))).scalar_one()
    assert count == 0


# ---------------------------------------------------------------------------
# GET /{spec_id}/assignments  (archiver#212)
# ---------------------------------------------------------------------------
#
# The InfoItem hub's twin. Same gap, same fix: the POST swap renders before the
# writeback closes the command, so the section showed `requested` until reload.


async def _spec_with_open_command(session, *, name: str, state: str, issued_at: datetime):
    spec = _make_rep_spec(name)
    item = InfoItem(name=f"{name} Item")
    slug = name.lower().replace(" ", "-")
    source = InfoSource(url=f"https://example.com/{slug}", source_specs=[])
    session.add_all([spec, item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    revision = SourceRevision(
        info_source_id=source.info_source_id,
        content_fingerprint="sha256:" + "c" * 64,
        captured_at=datetime(2026, 4, 2, tzinfo=UTC),
        content_cache_uri="file:///blobs/c.bin",
        source_media_type="text/html",
    )
    session.add_all([assignment, revision])
    await session.flush()
    session.add(
        ReplicationCommand(
            command_id=f"cmd-{slug}",
            info_item_rep_spec_id=assignment.id,
            source_revision_id=revision.source_revision_id,
            info_source_id=source.info_source_id,
            provider="gcs",
            credentials_alias="gcs-publication",
            media_type="text/html",
            state=state,
            issued_at=issued_at,
        )
    )
    await session.flush()
    return spec


@pytest.mark.asyncio
async def test_the_twin_section_is_served_as_a_standalone_fragment(client, session):
    spec = await _spec_with_open_command(
        session, name="Twin Fragment", state="requested", issued_at=datetime.now(UTC)
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments", headers=_HEADERS)

    assert r.status_code == 200
    assert 'id="rep-spec-assignments"' in r.text
    # A poll must not drag focus to the heading every two seconds.
    assert 'getElementById("rep-spec-assignments-heading")' not in r.text


@pytest.mark.asyncio
async def test_the_twin_polls_while_a_command_is_open(client, session):
    spec = await _spec_with_open_command(
        session, name="Twin Open", state="requested", issued_at=datetime.now(UTC)
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments", headers=_HEADERS)

    assert f'hx-get="/dashboard/rep-specs/{spec.rep_spec_id}/assignments"' in r.text
    assert 'hx-trigger="every 2s"' in r.text


@pytest.mark.asyncio
async def test_the_twin_stops_polling_once_the_command_is_terminal(client, session):
    spec = await _spec_with_open_command(
        session, name="Twin Done", state="complete", issued_at=datetime.now(UTC)
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments", headers=_HEADERS)

    # Before the absence check, which a 404 would satisfy too.
    assert r.status_code == 200
    assert "hx-trigger=" not in r.text


@pytest.mark.asyncio
async def test_the_twin_stops_polling_past_the_window_and_says_so(client, session):
    spec = await _spec_with_open_command(
        session, name="Twin Stalled", state="requested", issued_at=datetime(2026, 4, 3, tzinfo=UTC)
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments", headers=_HEADERS)

    assert r.status_code == 200
    assert "hx-trigger=" not in r.text
    assert "still open" in r.text.lower()


@pytest.mark.asyncio
async def test_the_twin_poll_fragment_is_never_served_from_a_cache(client, session):
    """CR 15, the twin's half."""
    spec = await _spec_with_open_command(
        session, name="Twin Cache", state="requested", issued_at=datetime.now(UTC)
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments", headers=_HEADERS)

    assert r.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_the_twin_poll_always_yields_to_a_row_action(client, session):
    """archiver#220, the twin's half: the same race on the same shape, which the
    issue named only for the InfoItem hub."""
    spec = await _spec_with_open_command(
        session, name="Twin Yields", state="requested", issued_at=datetime.now(UTC)
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}/assignments", headers=_HEADERS)

    assert r.status_code == 200
    assert poll_sync_violations(r.text, "rep-spec-assignments") == []


# ---------------------------------------------------------------------------
# A media RepSpec (archiver#687)
# ---------------------------------------------------------------------------

_MEDIA_DOC = {
    "provider": "gcs",
    "credentials_alias": "gcs-publication",
    "purpose": "media",
    "path_template": "media/{event.date_slug}/{media.kind}-{media.label}",
    "required_fields": ["event.date_slug"],
}


async def _media_spec_assigned(session, name: str):
    spec = RepSpec(provider="gcs", name=name, schema_version=1, document=dict(_MEDIA_DOC))
    item = InfoItem(name=f"{name} Item", rep_fields={"event": {"date_slug": "d"}})
    session.add_all([spec, item])
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 4, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()
    return spec, assignment


@pytest.mark.asyncio
async def test_a_media_specs_detail_marks_it_and_offers_no_replicate_now(client, session):
    spec, assignment = await _media_spec_assigned(session, "Media Detail")

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    assert r.status_code == 200
    header = r.text.split('id="rep-spec-document-card"')[0]
    assert 'data-purpose="media"' in header
    section = r.text.split('id="rep-spec-assignments"')[1]
    assert "Media preservation, never replicated" in section
    assert "/replicate" not in section and "Replicate now" not in section
    assert f"/assignments/{assignment.id}" in section  # Deactivate stays


@pytest.mark.asyncio
async def test_the_detail_headers_purpose_is_the_routes_own_not_the_assignments_builders(
    client, session, monkeypatch
):
    """The header names its own subject (archiver#687 CR 1): dropping the
    assignments builder's ``media`` key must not unmark a media spec."""
    spec, _ = await _media_spec_assigned(session, "Media Header Own")
    builder = rep_specs_routes._assignments_context

    async def without_media(*args, **kwargs):
        ctx = await builder(*args, **kwargs)
        ctx.pop("media")
        return ctx

    monkeypatch.setattr(rep_specs_routes, "_assignments_context", without_media)

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    assert 'data-purpose="media"' in r.text.split('id="rep-spec-document-card"')[0]


@pytest.mark.asyncio
async def test_a_revision_specs_detail_keeps_replicate_now_and_no_media_mark(client, session):
    spec, _ = await _spec_with_replicable_assignment(
        session, name="Revision Detail", url="https://example.com/revision-detail"
    )

    r = await client.get(f"/dashboard/rep-specs/{spec.rep_spec_id}", headers=_HEADERS)

    assert 'data-purpose="media"' not in r.text
    assert "Replicate now" in r.text.split('id="rep-spec-assignments"')[1]


@pytest.mark.asyncio
async def test_the_list_marks_a_media_spec(client, session):
    media, _ = await _media_spec_assigned(session, "Listed Media")
    revision = _make_rep_spec("Listed Revision")
    session.add(revision)
    await session.flush()

    r = await client.get(_LIST_URL, headers=_HEADERS)

    def row(spec):
        start = r.text.index(f'href="/dashboard/rep-specs/{spec.rep_spec_id}"')
        return r.text[start : r.text.index("</tr>", start)]

    assert 'data-purpose="media"' in row(media)
    assert 'data-purpose="media"' not in row(revision)
