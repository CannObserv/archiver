"""Tests for /dashboard/register registration flow (#49)."""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime

import httpx
import pytest
from co_core.effects.fetch import FetchResult
from sqlalchemy import select
from ulid import ULID

from src.api.deps import get_power_map
from src.api.main import app
from src.core.models import (
    ChangesOutboxRow,
    InfoItem,
    InfoItemSource,
    InfoSource,
    PmOrganization,
    SourceRevision,
)
from src.core.models.domain import Domain
from src.core.power_map import PowerMapUnavailableError
from src.core.tools.bind_info_source import bind_info_source
from src.core.tools.target_fetch import TargetHttpError
from src.dashboard.routes.register import _specs_summary, _target_http_error_line
from tests.core.power_map.fake import WSLCB_ID, WSLCB_NAME, FakePowerMap, org

_HEADERS = {"X-ExeDev-UserID": "ext-reg", "X-ExeDev-Email": "reg@example.com"}

_VALID_SPEC = '[{"schema_version":1,"extraction":{"algorithm":"full_page"},"fingerprint":{}}]'


# ---------------------------------------------------------------------------
# Step 1 — GET /dashboard/register
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_register_get_200(client):
    r = await client.get("/dashboard/register", headers=_HEADERS)
    assert r.status_code == 200
    assert "text/html" in r.headers["content-type"]


@pytest.mark.asyncio
async def test_register_unauthenticated_redirects(client):
    r = await client.get("/dashboard/register", follow_redirects=False)
    assert r.status_code == 307


@pytest.mark.asyncio
async def test_register_shows_url_input(client):
    r = await client.get("/dashboard/register", headers=_HEADERS)
    assert "url" in r.text.lower()


# ---------------------------------------------------------------------------
# URL check partial
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_url_check_new_url_new_domain(client):
    r = await client.get(
        "/dashboard/register/url-check?url=https://brandnew.example.com/path",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert "brandnew.example.com" in r.text


@pytest.mark.asyncio
async def test_url_check_known_domain(client, session):
    domain = Domain(name="known.example.com")
    session.add(domain)
    await session.flush()

    r = await client.get(
        "/dashboard/register/url-check?url=https://known.example.com/new-page",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert "known.example.com" in r.text


@pytest.mark.asyncio
async def test_url_check_case_a_url_already_registered(client, session):
    """URL exists and is bound to an InfoItem — show Case A card."""
    src = InfoSource(
        url="https://casea.example.com/page",
        source_specs=[
            {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
        ],
    )
    item = InfoItem(name="Existing Item A")
    session.add_all([src, item])
    await session.flush()
    binding = InfoItemSource(info_item_id=item.info_item_id, info_source_id=src.info_source_id)
    session.add(binding)
    await session.flush()

    r = await client.get(
        "/dashboard/register/url-check?url=https://casea.example.com/page",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert "Existing Item A" in r.text
    assert "Register" in r.text


@pytest.mark.asyncio
async def test_url_check_case_b_unbound_source(client, session):
    """URL exists as InfoSource but not bound — show Case B card."""
    src = InfoSource(
        url="https://caseb.example.com/page",
        source_specs=[
            {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
        ],
    )
    session.add(src)
    await session.flush()

    r = await client.get(
        "/dashboard/register/url-check?url=https://caseb.example.com/page",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    # Unbound source card should appear
    assert "caseb.example.com" in r.text


@pytest.mark.asyncio
async def test_url_check_invalid_url_returns_400(client):
    r = await client.get(
        "/dashboard/register/url-check?url=not-a-url",
        headers=_HEADERS,
    )
    assert r.status_code in (200, 400, 422)


def _dispatch_island(html: str) -> dict:
    """Extract + parse the urlCheckDispatch JSON data island from a fragment.

    Attribute-aware element match (quoted attribute values may contain ">",
    e.g. x-show="step>=2") followed by the element's first JSON script block,
    so template whitespace/attribute reshuffles don't break the tests.
    """
    m = re.search(
        r'x-data="urlCheckDispatch"(?:[^>"]|"[^"]*")*>\s*'
        r'<script type="application/json">(.*?)</script>',
        html,
        re.DOTALL,
    )
    assert m, "urlCheckDispatch data island not found in fragment"
    return json.loads(m.group(1))


@pytest.mark.asyncio
async def test_url_check_dispatch_island_known_domain(client, session):
    """url-check fragment carries a JSON island for the wizard summary bar (#53)."""
    session.add(Domain(name="island-known.example.com"))
    await session.flush()

    r = await client.get(
        "/dashboard/register/url-check?url=https://island-known.example.com/p",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    payload = _dispatch_island(r.text)
    assert payload == {
        "hostname": "island-known.example.com",
        "case": "new",
        "domain_known": True,
        "org_default": None,  # archiver#471: no org linked on the host
    }


@pytest.mark.asyncio
async def test_url_check_dispatch_island_new_domain(client):
    r = await client.get(
        "/dashboard/register/url-check?url=https://island-new.example.com/p",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    payload = _dispatch_island(r.text)
    assert payload == {
        "hostname": "island-new.example.com",
        "case": "new",
        "domain_known": False,
        "org_default": None,  # archiver#471: no org linked on the host
    }


@pytest.mark.asyncio
async def test_url_check_dispatch_island_case_a(client, session):
    """The island is emitted on Case A/B cards too, not just the domain badge."""
    src = InfoSource(
        url="https://island-a.example.com/page",
        source_specs=[
            {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
        ],
    )
    item = InfoItem(name="Island Item A")
    session.add_all([src, item])
    await session.flush()
    session.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=src.info_source_id))
    await session.flush()

    r = await client.get(
        "/dashboard/register/url-check?url=https://island-a.example.com/page",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    payload = _dispatch_island(r.text)
    assert payload["hostname"] == "island-a.example.com"
    assert payload["case"] == "A"


@pytest.mark.asyncio
async def test_url_check_invalid_url_has_no_dispatch_island(client):
    r = await client.get(
        "/dashboard/register/url-check?url=not-a-url",
        headers=_HEADERS,
    )
    assert "urlCheckDispatch" not in r.text


# ---------------------------------------------------------------------------
# Rolling step-summary bar (#53)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_register_page_has_summary_bar(client):
    r = await client.get("/dashboard/register", headers=_HEADERS)
    assert r.status_code == 200
    assert 'id="wizard-summary"' in r.text


@pytest.mark.asyncio
async def test_step_2_help_names_jsonpath_for_json_only(client):
    """co-core 0.38 honours ``jsonpath`` on JSON bodies only (cannobserv#354, #356)."""
    r = await client.get("/dashboard/register", headers=_HEADERS)
    assert "JSONPath (JSON only" in r.text
    # full_page on JSON is canonical JSON, not the page's own formatting (#356 CR 2).
    assert "keys sorted" in r.text
    assert "raw JSON" not in r.text


@pytest.mark.asyncio
async def test_summary_bar_is_labelled_group(client):
    """The summary bar is exposed to AT as a labelled group (#53 CR round 2)."""
    r = await client.get("/dashboard/register", headers=_HEADERS)
    # Attribute-aware tag match — a bare [^>]* would stop at the ">" inside
    # x-show="step>=2".
    m = re.search(r'<div id="wizard-summary"(?:[^>"]|"[^"]*")*>', r.text)
    assert m, "wizard-summary element not found"
    assert 'role="group"' in m.group(0)
    assert 'aria-label="Completed steps"' in m.group(0)


@pytest.mark.asyncio
async def test_review_selector_row_exposes_full_specs_in_title(client):
    """Step-4 review Selector cell carries the raw source_specs as a tooltip so
    multi-spec bags stay inspectable despite the compact summary (#53 CR)."""
    r = await client.get("/dashboard/register", headers=_HEADERS)
    # Adjacent to the summary binding — pins the tooltip to the review cell
    # itself, not just anywhere on the page.
    assert 'x-text="selectorSummary" :title="sourceSpecs"' in r.text


@pytest.mark.asyncio
async def test_register_page_textareas_carry_sync_refs(client):
    """source_specs / description textareas expose x-refs so registerWizard
    init() can re-sync server-rendered values on validation-error re-renders."""
    r = await client.get("/dashboard/register", headers=_HEADERS)
    assert 'x-ref="sourceSpecsInput"' in r.text
    assert 'x-ref="descriptionInput"' in r.text


# ---------------------------------------------------------------------------
# Spec suggestions partial
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_suggest_specs_no_existing_sources(client):
    r = await client.get(
        "/dashboard/register/suggest-specs?url=https://nosuggestions.example.com/p",
        headers=_HEADERS,
    )
    assert r.status_code == 200


@pytest.mark.asyncio
async def test_suggest_specs_returns_existing_selectors(client, session):
    domain = Domain(name="suggestme.example.com")
    session.add(domain)
    await session.flush()
    src = InfoSource(
        url="https://suggestme.example.com/a",
        source_specs=[
            {
                "schema_version": 1,
                "extraction": {"algorithm": "css", "selector": "#main"},
                "fingerprint": {},
            }
        ],
        domain_name="suggestme.example.com",
    )
    session.add(src)
    await session.flush()

    r = await client.get(
        "/dashboard/register/suggest-specs?url=https://suggestme.example.com/b",
        headers=_HEADERS,
    )
    assert r.status_code == 200
    assert "css" in r.text or "#main" in r.text
    # The chip value field must carry the full spec JSON (not just the display label).
    # tojson encodes the value string as escaped JSON, so check bare key name without quotes.
    assert "schema_version" in r.text


@pytest.mark.asyncio
async def test_suggest_specs_offers_a_document_list_whole(client, session):
    """Half of ``[full_page, raw_bytes]`` is the wrong spec: a chip replaces the editor (#714)."""

    def spec(algorithm, **extraction):
        return {
            "schema_version": 1,
            "extraction": {"algorithm": algorithm, **extraction},
            "fingerprint": {},
        }

    host = "documents.example.com"
    session.add(Domain(name=host))
    await session.flush()
    document = [spec("full_page"), spec("raw_bytes")]
    lists = [document, document, [spec("css", selector="#a"), spec("full_page")]]
    session.add_all(
        InfoSource(url=f"https://{host}/{i}", source_specs=specs, domain_name=host)
        for i, specs in enumerate(lists)
    )
    await session.flush()

    r = await client.get(
        f"/dashboard/register/suggest-specs?url=https://{host}/new", headers=_HEADERS
    )

    island = re.search(r'<script type="application/json">(.*?)</script>', r.text, re.S)
    chips = {c["label"]: c for c in json.loads(island.group(1))}
    assert set(chips) == {"full_page + raw_bytes", "css: #a", "full_page"}
    assert json.loads(chips["full_page + raw_bytes"]["value"]) == document
    assert chips["full_page + raw_bytes"]["frequency"] == 2


@pytest.mark.asyncio
async def test_suggest_specs_keeps_specs_apart_by_ignore_selectors(client, session):
    """Two specs differing only in ``ignore_selectors`` are two suggestions (#378).

    Grouped by algorithm and selector alone, the chip carried whichever came first,
    so picking "css: #main" could silently add, or drop, the other's exclusions.
    """
    session.add(Domain(name="ignoreme.example.com"))
    await session.flush()
    plain = {"algorithm": "css", "selector": "#main"}
    stripped = {**plain, "ignore_selectors": [".stamp", "#ad"]}
    for path, extraction in (("a", plain), ("b", stripped)):
        session.add(
            InfoSource(
                url=f"https://ignoreme.example.com/{path}",
                source_specs=[{"schema_version": 1, "extraction": extraction, "fingerprint": {}}],
                domain_name="ignoreme.example.com",
            )
        )
    await session.flush()

    r = await client.get(
        "/dashboard/register/suggest-specs?url=https://ignoreme.example.com/c",
        headers=_HEADERS,
    )
    island = re.search(r'<script type="application/json">(.*?)</script>', r.text, re.S)
    chips = {c["label"]: json.loads(c["value"])[0]["extraction"] for c in json.loads(island[1])}
    assert chips == {"css: #main": plain, 'css: #main, ignoring [".stamp", "#ad"]': stripped}


@pytest.mark.asyncio
async def test_suggest_specs_labels_tell_ignore_lists_apart(client, session):
    """``["div .a"]`` and ``["div", ".a"]`` need distinct labels: the chips key on them (CR 1)."""
    session.add(Domain(name="labelme.example.com"))
    await session.flush()
    for path, ignore in (("a", ["div .a"]), ("b", ["div", ".a"]), ("c", [".préface"])):
        extraction = {"algorithm": "css", "selector": "#main", "ignore_selectors": ignore}
        session.add(
            InfoSource(
                url=f"https://labelme.example.com/{path}",
                source_specs=[{"schema_version": 1, "extraction": extraction, "fingerprint": {}}],
                domain_name="labelme.example.com",
            )
        )
    await session.flush()

    r = await client.get(
        "/dashboard/register/suggest-specs?url=https://labelme.example.com/d",
        headers=_HEADERS,
    )
    island = re.search(r'<script type="application/json">(.*?)</script>', r.text, re.S)
    labels = {c["label"] for c in json.loads(island[1])}
    assert len(labels) == 3
    assert 'css: #main, ignoring [".préface"]' in labels  # readable, not \u-escaped (CR 9)


# ---------------------------------------------------------------------------
# Happy path — POST /dashboard/register (atomic submit)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_register_creates_info_item_source_binding(client, session):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://atomictest.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Atomic Test Item",
            "description": "",
        },
    )
    # Should redirect to the detail page
    assert resp.status_code == 303
    location = resp.headers.get("location", "")
    assert "/dashboard/info-items/" in location

    # Verify data was created
    item_rows = list(
        (await session.execute(select(InfoItem).where(InfoItem.name == "Atomic Test Item")))
        .scalars()
        .all()
    )
    assert len(item_rows) == 1
    item = item_rows[0]

    # InfoSource exists
    src_rows = list(
        (
            await session.execute(
                select(InfoSource).where(InfoSource.url == "https://atomictest.example.com/page")
            )
        )
        .scalars()
        .all()
    )
    assert len(src_rows) >= 1

    # Binding exists
    binding = (
        await session.execute(
            select(InfoItemSource).where(
                InfoItemSource.info_item_id == item.info_item_id,
                InfoItemSource.deactivated_at.is_(None),
            )
        )
    ).scalar_one()
    assert binding is not None


@pytest.mark.asyncio
async def test_register_emits_primary_changed_once(client, session):
    """Registration is a first assignment: one event, no old (archiver#390)."""
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://emittest.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Emit Test Item",
            "description": "",
        },
    )
    assert resp.status_code == 303
    item = (
        await session.execute(select(InfoItem).where(InfoItem.name == "Emit Test Item"))
    ).scalar_one()
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()

    payloads = (
        await session.execute(
            select(ChangesOutboxRow.payload).where(ChangesOutboxRow.topic == "info.changes")
        )
    ).scalars()
    events = [p for p in payloads if p.get("event_type") == "info_item_primary_changed"]
    assert len(events) == 1
    assert events[0]["info_item_id"] == str(item.info_item_id)
    assert events[0]["old_info_source_id"] is None
    assert events[0]["new_info_source_id"] == str(binding.info_source_id)


@pytest.mark.asyncio
async def test_register_sets_owner_from_dashboard_user(client, session):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://ownertest.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Owner Test Item",
            "description": "",
        },
    )
    assert resp.status_code == 303

    # Get the created item
    item_rows = list(
        (await session.execute(select(InfoItem).where(InfoItem.name == "Owner Test Item")))
        .scalars()
        .all()
    )
    assert item_rows
    # owner should be set from current user (via ext-reg user ID)
    assert item_rows[0].owner is not None


# ---------------------------------------------------------------------------
# Cadence and pause state are recorded locally (#50, #60, archiver#142)
#
# These asserted the values forwarded on the provisioning call until archiver#142
# deleted it. They assert the same operator intent one layer down — the columns
# the announcement is built from — which is now the only path to Watcher. The
# behaviour under test never changed; only the place it is observable did.
# ---------------------------------------------------------------------------


async def _item_after_register(session, name: str):
    row = (await session.execute(select(InfoItem).where(InfoItem.name == name))).scalar_one()
    return row


@pytest.mark.asyncio
async def test_register_records_selected_cadence(client, session):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://cadence.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Cadence Item",
            "description": "",
            "cadence": "6h",
        },
    )
    assert resp.status_code == 303
    item = await _item_after_register(session, "Cadence Item")
    assert item.watch_spec["interval"] == "6h"


@pytest.mark.asyncio
async def test_register_omits_cadence_when_absent(client, session):
    """No cadence field → no interval, which spells "consumer applies its own"."""
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://cadencedefault.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Cadence Default Item",
            "description": "",
        },
    )
    assert resp.status_code == 303
    item = await _item_after_register(session, "Cadence Default Item")
    assert item.watch_spec.get("interval") is None


async def _register_with_cadence(client, slug: str, **cadence):
    return await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": f"https://{slug}.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": f"Cadence {slug}",
            "description": "",
            **cadence,
        },
    )


async def _no_item(session, name: str) -> bool:
    return (
        await session.execute(select(InfoItem).where(InfoItem.name == name))
    ).scalar_one_or_none() is None


@pytest.mark.asyncio
async def test_register_refuses_an_unoffered_cadence(client, session):
    """An unrecognised value is never fabricated into a default - nor, since
    archiver#614, silently dropped: the wizard says so at step 3."""
    resp = await _register_with_cadence(client, "cadencebad", cadence="banana")

    assert resp.status_code == 422
    assert "not one of the offered cadences" in resp.text
    assert await _no_item(session, "Cadence cadencebad")


@pytest.mark.asyncio
async def test_register_records_a_sub_hourly_step(client, session):
    """archiver#614: #612's WSL XML item wanted 15m at registration."""
    resp = await _register_with_cadence(client, "cadence15m", cadence="15m")

    assert resp.status_code == 303
    item = await _item_after_register(session, "Cadence cadence15m")
    assert item.watch_spec["interval"] == "15m"


@pytest.mark.asyncio
async def test_register_records_a_typed_other_interval(client, session):
    resp = await _register_with_cadence(
        client, "cadenceother", cadence="other", cadence_other="45m"
    )

    assert resp.status_code == 303
    item = await _item_after_register(session, "Cadence cadenceother")
    assert item.watch_spec["interval"] == "45m"


@pytest.mark.asyncio
async def test_register_refuses_other_under_a_minute_at_step_3(client, session):
    resp = await _register_with_cadence(client, "cadencefast", cadence="other", cadence_other="30s")

    assert resp.status_code == 422
    assert await _no_item(session, "Cadence cadencefast")
    assert "at most once a minute" in resp.text
    assert 'x-data="registerWizard(3)"' in resp.text
    # The field lives in a collapsed <details>: an error there must open it.
    assert re.search(r"<details[^>]*\sopen>", resp.text)
    assert '<option value="other" selected>Other…</option>' in resp.text
    other = resp.text.split('name="cadence_other"')[1].split(">")[0]
    assert 'value="30s"' in other
    assert 'aria-invalid="true"' in other


@pytest.mark.asyncio
async def test_register_active_when_checkbox_present(client, session):
    """Checked → explicitly active (archiver#158).

    The registry holds the opinion rather than deferring to the consumer's
    default, which is what makes the first announcement match the form.
    """
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://active.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Active Item",
            "description": "",
            "watch_active": "on",
        },
    )
    assert resp.status_code == 303
    item = await _item_after_register(session, "Active Item")
    assert item.watch_active is True


@pytest.mark.asyncio
async def test_register_paused_when_checkbox_absent(client, session):
    """Unchecked checkbox sends nothing → registered paused."""
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://paused.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "Paused Item",
            "description": "",
        },
    )
    assert resp.status_code == 303
    item = await _item_after_register(session, "Paused Item")
    assert item.watch_active is False


@pytest.mark.asyncio
async def test_register_preserves_paused_choice_on_validation_error(client):
    # Blank name re-renders step 3; an unchecked "watch active" must stay unchecked.
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://pausedsticky.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "",
            "description": "",
        },
    )
    assert resp.status_code == 422
    assert 'id="reg-watch-active"' in resp.text
    # Unchecked on submit → no `checked` attribute on re-render.
    assert 'x-ref="watchActiveInput" checked>' not in resp.text


@pytest.mark.asyncio
async def test_register_get_defaults_watch_active_checked(client):
    resp = await client.get("/dashboard/register", headers=_HEADERS)
    assert resp.status_code == 200
    assert 'x-ref="watchActiveInput" checked>' in resp.text
    # Unchecked stops the schedule only; the first retrieval is queued anyway (#714).
    assert "Watch for changes" in resp.text
    assert (
        "Either way, registering queues one retrieval, unless the source's file is already "
        "kept or it isn't extracted." in " ".join(resp.text.split())
    )
    assert "paused" not in resp.text


@pytest.mark.asyncio
async def test_register_preserves_cadence_on_validation_error(client):
    # Blank name re-renders step 3; the chosen cadence must stay selected.
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://cadencesticky.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "",
            "description": "",
            "cadence": "6h",
        },
    )
    assert resp.status_code == 422
    assert '<option value="6h" selected>' in resp.text


@pytest.mark.asyncio
async def test_register_preserves_an_other_cadence_on_validation_error(client):
    """A blank name re-renders step 3; Other… and what was typed stay put."""
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://cadencestickyother.example.com/page",
            "source_specs": _VALID_SPEC,
            "name": "",
            "description": "",
            "cadence": "other",
            "cadence_other": "45m",
        },
    )
    assert resp.status_code == 422
    assert '<option value="other" selected>Other…</option>' in resp.text
    assert 'value="45m"' in resp.text.split('name="cadence_other"')[1].split(">")[0]


# ---------------------------------------------------------------------------
# Invalid URL re-renders step 1
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_register_invalid_url_rerenders(client):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "not-a-valid-url",
            "source_specs": _VALID_SPEC,
            "name": "Bad URL Item",
            "description": "",
        },
    )
    assert resp.status_code in (200, 422)
    assert "url" in resp.text.lower()


# ---------------------------------------------------------------------------
# Invalid specs re-renders step 2
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_register_invalid_specs_rerenders(client):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://goodurl.example.com/page",
            "source_specs": "not valid json",
            "name": "Bad Spec Item",
            "description": "",
        },
    )
    assert resp.status_code in (200, 422)


@pytest.mark.asyncio
async def test_register_blank_specs_is_refused(client, session):
    """Blank is not ``[]`` (archiver#696): an empty box never registers a
    not-extracted item by accident."""
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data={
            "url": "https://blank-specs.example.com/page",
            "source_specs": "",
            "name": "Blank Spec Item",
            "description": "",
        },
    )
    assert resp.status_code == 422
    assert "Enter a JSON array" in resp.text
    assert (
        await session.scalar(select(InfoItem).where(InfoItem.name == "Blank Spec Item"))
    ) is None


# ---------------------------------------------------------------------------
# Redirect from /dashboard/info-items/new → /dashboard/register
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_info_items_new_redirects_to_register(client):
    r = await client.get("/dashboard/info-items/new", headers=_HEADERS, follow_redirects=False)
    assert r.status_code == 301
    assert "/dashboard/register" in r.headers.get("location", "")


# ---------------------------------------------------------------------------
# POST /dashboard/register/preview  (HTMX partial)
# ---------------------------------------------------------------------------

_PREVIEW_HTML = (
    b"<html><head><title>My Preview Page</title></head>"
    b"<body><div>extracted content</div></body></html>"
)

_PREVIEW_HTML_NO_TITLE = b"<html><body><div>extracted content</div></body></html>"

_PREVIEW_SPEC = '[{"schema_version":1,"extraction":{"algorithm":"full_page"},"fingerprint":{}}]'


class _StubFetcher:
    def __init__(
        self,
        content: bytes,
        content_type: str = "text/html",
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        self._content = content
        self._content_type = content_type
        self._status_code = status_code
        self._headers = headers or {}

    async def execute(self, effect) -> FetchResult:
        return FetchResult(
            content=self._content,
            status_code=self._status_code,
            headers={"content-type": self._content_type} | self._headers,
            duration_ms=5,
            fetcher_used="http",
        )


@pytest.mark.asyncio
async def test_preview_returns_retrieval_success(client):
    """Happy path: retrieval + extraction render status messages."""
    original = app.state.fetch_driver
    app.state.fetch_driver = _StubFetcher(_PREVIEW_HTML)
    try:
        r = await client.post(
            "/dashboard/register/preview",
            headers=_HEADERS,
            data={"url": "https://example.com/page", "source_specs": _PREVIEW_SPEC},
        )
    finally:
        app.state.fetch_driver = original
    assert r.status_code == 200
    assert "Retrieval successful" in r.text
    assert "Extraction successful" in r.text


@pytest.mark.asyncio
async def test_preview_shows_suggested_name_from_page_title(client):
    """When the page has a <title>, the partial shows a Suggested name line."""
    original = app.state.fetch_driver
    app.state.fetch_driver = _StubFetcher(_PREVIEW_HTML)
    try:
        r = await client.post(
            "/dashboard/register/preview",
            headers=_HEADERS,
            data={"url": "https://example.com/page", "source_specs": _PREVIEW_SPEC},
        )
    finally:
        app.state.fetch_driver = original
    assert r.status_code == 200
    assert "My Preview Page" in r.text


@pytest.mark.asyncio
async def test_preview_no_suggested_name_when_no_title(client):
    """When the page has no <title>, the Suggested name line is absent."""
    original = app.state.fetch_driver
    app.state.fetch_driver = _StubFetcher(_PREVIEW_HTML_NO_TITLE)
    try:
        r = await client.post(
            "/dashboard/register/preview",
            headers=_HEADERS,
            data={"url": "https://example.com/page", "source_specs": _PREVIEW_SPEC},
        )
    finally:
        app.state.fetch_driver = original
    assert r.status_code == 200
    assert "Suggested name" not in r.text


# One name for the presence and absence checks: an absence check on wording the page no
# longer uses would pass whatever it said (#733).
_NO_TEXT_MATCHED = "The selector matched no text: no content extracted."

_EMPTY_MATCH_HTML = (
    b'<html><body><p class="empty" title=""></p><p class="empty" title=" "> </p></body></html>'
)


async def _preview(client, fetcher: _StubFetcher, *extractions: str):
    original = app.state.fetch_driver
    app.state.fetch_driver = fetcher
    specs = [f'{{"schema_version":1,"extraction":{e},"fingerprint":{{}}}}' for e in extractions]
    spec = f"[{','.join(specs)}]"
    try:
        return await client.post(
            "/dashboard/register/preview",
            headers=_HEADERS,
            data={"url": "https://example.com/page", "source_specs": spec},
        )
    finally:
        app.state.fetch_driver = original


@pytest.mark.asyncio
async def test_preview_shows_jsonpath_matches_on_json(client):
    """co-core 0.38 extracts JSON (cannobserv#354, #356): the excerpt is the matched node."""
    fetcher = _StubFetcher(b'{"items": [{"title": "Agenda"}]}', "application/json")
    r = await _preview(client, fetcher, '{"algorithm":"jsonpath","selector":"$.items[*].title"}')
    assert r.status_code == 200
    assert "Extraction successful" in r.text
    assert "Agenda" in r.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("content", "content_type", "extraction"),
    [
        (b'{"a": 1}', "application/json", '{"algorithm":"jsonpath","selector":"$.nope"}'),
        (_PREVIEW_HTML, "text/html", '{"algorithm":"css","selector":".nope"}'),
        (_EMPTY_MATCH_HTML, "text/html", '{"algorithm":"css","selector":".empty"}'),
        (_EMPTY_MATCH_HTML, "text/html", '{"algorithm":"xpath","selector":"//p"}'),
        (_EMPTY_MATCH_HTML, "text/html", '{"algorithm":"xpath","selector":"//p/@title"}'),
        (b"<r><a/><a> </a></r>", "application/xml", '{"algorithm":"xpath","selector":"//a"}'),
        (b'["", " "]', "application/json", '{"algorithm":"jsonpath","selector":"$[*]"}'),
    ],
    ids=[
        "jsonpath-no-match",
        "css-no-match",
        "css-empty-match",
        "xpath-empty-match",
        "xpath-empty-attributes",
        "xml-empty-match",
        "jsonpath-empty-match",
    ],
)
async def test_preview_says_a_selector_matched_no_text(client, content, content_type, extraction):
    """Zero chunks is not an error (processor#37), but must not read as a good empty page (#356).

    Zero chunks can't tell a miss from a match with no text, so the message is true of
    both (#733).
    """
    r = await _preview(client, _StubFetcher(content, content_type), extraction)
    assert r.status_code == 200
    assert _NO_TEXT_MATCHED in r.text
    assert "Extraction successful" not in r.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "extraction",
    ['{"algorithm":"full_page"}', '{"algorithm":"css","selector":""}'],
    ids=["full_page", "empty-css"],
)
async def test_preview_with_no_selector_says_no_content(client, extraction):
    """No selector to blame: ``full_page``, or an empty css selector (the whole page; CR 5)."""
    r = await _preview(client, _StubFetcher(b"<html><body></body></html>"), extraction)
    assert "No content extracted" in r.text
    assert _NO_TEXT_MATCHED not in r.text


@pytest.mark.asyncio
async def test_preview_excerpt_skips_matches_with_no_text(client):
    """Three empty matches before one with text read as "No content extracted" (#718 CR 3)."""
    fetcher = _StubFetcher(b'["", "", "", "Agenda"]', "application/json")
    r = await _preview(client, fetcher, '{"algorithm":"jsonpath","selector":"$[*]"}')
    assert "Extraction successful" in r.text
    assert "Agenda" in r.text
    assert "No content extracted" not in r.text


_IMAGE = _StubFetcher(b"\x89PNG not text", "image/png")


@pytest.mark.asyncio
async def test_preview_of_a_file_with_no_text_points_to_raw_bytes(client):
    """A scan, Word file or image under ``full_page`` alone would never be kept (#714 D1)."""
    r = await _preview(client, _IMAGE, '{"algorithm":"full_page"}')
    assert "No content extracted" in r.text
    assert "add a <code>raw_bytes</code> spec after <code>full_page</code>" in r.text


@pytest.mark.asyncio
async def test_preview_says_raw_bytes_takes_over(client):
    """The preview runs the first spec only, so it says what the second one does."""
    r = await _preview(client, _IMAGE, '{"algorithm":"full_page"}', '{"algorithm":"raw_bytes"}')
    assert "No readable text, so <code>raw_bytes</code> compares this file by its digest" in r.text
    assert "No content extracted" not in r.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extractions", "error"),
    [
        (
            ('{"algorithm":"css","selector":".target"}', '{"algorithm":"raw_bytes"}'),
            "/source_specs/1/extraction/algorithm: raw_bytes must be the only spec",
        ),
        (
            ('{"algorithm":"full_page"}', '{"algorithm":"raw_bytes","selector":"h1"}'),
            "/source_specs/1/extraction: ",
        ),
    ],
    ids=["after-a-selector", "invalid-fallback"],
)
async def test_preview_refuses_a_fallback_that_saving_would(client, extractions, error):
    """The preview runs the first spec only, so it judges the rest before it fetches (#714)."""
    r = await _preview(client, _StubFetcher(_PREVIEW_HTML), *extractions)
    assert error in r.text
    assert "Retrieval successful" not in r.text


@pytest.mark.asyncio
async def test_preview_of_an_unreadable_file_points_to_raw_bytes_alone(client):
    """A PDF that won't open is an error, so it never reaches a ``raw_bytes`` fallback (#714)."""
    broken = _StubFetcher(b"%PDF-1.4 broken", "application/pdf")
    hint = "use <code>raw_bytes</code> as the only spec"

    failed = await _preview(client, broken, '{"algorithm":"full_page"}')
    refused = await _preview(client, broken, '{"algorithm":"css","selector":"h1"}')

    assert hint in failed.text
    assert hint not in refused.text


@pytest.mark.asyncio
async def test_preview_of_raw_bytes_shows_the_digest(client):
    r = await _preview(client, _IMAGE, '{"algorithm":"raw_bytes"}')
    assert "Extraction successful" in r.text
    assert f"sha256:{hashlib.sha256(_IMAGE._content).hexdigest()}" in r.text


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/dashboard/register", "/dashboard/info-sources/new"])
async def test_the_spec_forms_name_raw_bytes(client, path):
    r = await client.get(path, headers=_HEADERS)
    assert "raw_bytes" in r.text


_CHALLENGE_PAGE = (
    b"<html><head><title>Just a moment...</title></head>"
    b"<body><div class='target'>Enable JavaScript and cookies to continue</div></body></html>"
)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("extraction", "untested"),
    [
        ('{"algorithm":"css","selector":".target"}', "The selector was not tested."),
        ('{"algorithm":"css","selector":".nope"}', "The selector was not tested."),
        ('{"algorithm":"full_page"}', "The spec was not tested."),
    ],
    ids=["css-matching-the-challenge", "css-missing", "full_page"],
)
async def test_preview_of_a_bot_challenge_is_one_status_error(client, extraction, untested):
    """A 403 challenge is a fetch failure, not a selector miss or an excerpt (#473)."""
    fetcher = _StubFetcher(_CHALLENGE_PAGE, status_code=403, headers={"cf-mitigated": "challenge"})
    r = await _preview(client, fetcher, extraction)
    assert r.status_code == 200
    expected = (
        "The target answered HTTP 403 Forbidden (Cloudflare bot challenge): "
        f"nothing to extract. {untested}"
    )
    assert expected in r.text
    assert r.text.count('class="text-sm text-danger"') == 1
    assert "Ask the site's owner to allowlist it, or use another source." in r.text
    for absent in (
        "Retrieval successful",
        "Extraction successful",
        _NO_TEXT_MATCHED,
        "No content extracted",
        "Just a moment",
        "Enable JavaScript",
        "Fingerprint",
    ):
        assert absent not in r.text


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [404, 503])
async def test_preview_of_an_error_status_names_it(client, status_code):
    fetcher = _StubFetcher(_PREVIEW_HTML, status_code=status_code)
    r = await _preview(client, fetcher, '{"algorithm":"full_page"}')
    assert f"The target answered HTTP {status_code} " in r.text
    assert "Cloudflare" not in r.text
    assert "allowlist" not in r.text
    assert "Retrieval successful" not in r.text
    assert "My Preview Page" not in r.text  # no suggested name from an error page


@pytest.mark.asyncio
async def test_preview_returns_error_partial_on_invalid_spec(client):
    r = await client.post(
        "/dashboard/register/preview",
        headers=_HEADERS,
        data={"url": "https://example.com/page", "source_specs": "not json"},
    )
    assert r.status_code == 200
    assert "Invalid source_specs" in r.text


@pytest.mark.asyncio
async def test_preview_renders_a_spec_refusal_as_path_and_message(client):
    """An invalid xpath is refused (#317); the operator sees co-core's message, not a dict repr."""
    original = app.state.fetch_driver
    app.state.fetch_driver = _StubFetcher(_PREVIEW_HTML)
    spec = (
        '[{"schema_version":1,"extraction":{"algorithm":"xpath","selector":"//div["},'
        '"fingerprint":{}}]'
    )
    try:
        r = await client.post(
            "/dashboard/register/preview",
            headers=_HEADERS,
            data={"url": "https://example.com/page", "source_specs": spec},
        )
    finally:
        app.state.fetch_driver = original
    assert r.status_code == 200
    assert "/extraction: " in r.text
    assert "{&#39;path&#39;" not in r.text and "{'path'" not in r.text


# ---------------------------------------------------------------------------
# Case B: reuse the existing unbound InfoSource by default (archiver#51)
# ---------------------------------------------------------------------------

_FULL_PAGE = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
_CSS = {
    "schema_version": 1,
    "extraction": {"algorithm": "css", "selector": "#a"},
    "fingerprint": {},
}
# Stored before a schema tightening: css without its selector (#164).
_STALE = {"schema_version": 1, "extraction": {"algorithm": "css"}, "fingerprint": {}}


async def _unbound(session, url: str, specs: list[dict], revisions: int = 0) -> InfoSource:
    src = InfoSource(url=url, source_specs=specs)
    session.add(src)
    await session.flush()
    for n in range(revisions):
        session.add(
            SourceRevision(
                info_source_id=src.info_source_id,
                content_fingerprint=f"fp-{src.info_source_id}-{n}",
                captured_at=datetime(2026, 10, 1 + n, tzinfo=UTC),
            )
        )
    await session.flush()
    return src


def _choices(html: str) -> dict[str, bool]:
    out = {}
    for tag in re.findall(r'<input[^>]*name="source_choice"[^>]*>', html):
        value = re.search(r'value="([^"]*)"', tag).group(1)
        out[value] = bool(re.search(r"\schecked\b", tag))
    return out


def _submit(url: str, **extra) -> dict:
    return {
        "url": url,
        "source_specs": json.dumps([_FULL_PAGE]),
        "name": extra.pop("name", "Case B Item"),
        "description": "",
        **extra,
    }


async def _sources_at(session, url: str) -> list[InfoSource]:
    return list((await session.execute(select(InfoSource).where(InfoSource.url == url))).scalars())


async def _items_named(session, name: str) -> list[InfoItem]:
    return list((await session.execute(select(InfoItem).where(InfoItem.name == name))).scalars())


@pytest.mark.asyncio
async def test_url_check_case_b_one_source_is_preselected(client, session):
    src = await _unbound(session, "https://reuse1.example.com/p", [_CSS], revisions=3)

    r = await client.get(
        "/dashboard/register/url-check?url=https://reuse1.example.com/p", headers=_HEADERS
    )
    assert r.status_code == 200
    assert _choices(r.text) == {str(src.info_source_id): True, "new": False}
    assert "3 earlier revisions will appear" in r.text
    assert "css: #a" in r.text
    island = _dispatch_island(r.text)
    assert island["case"] == "B"
    assert island["source_choice"] == str(src.info_source_id)
    candidate = island["candidates"][str(src.info_source_id)]
    assert json.loads(candidate["specs"]) == [_CSS]
    assert candidate["revisions"] == 3


@pytest.mark.asyncio
async def test_url_check_case_b_several_sources_preselect_none(client, session):
    a = await _unbound(session, "https://reuse2.example.com/p", [_FULL_PAGE])
    b = await _unbound(session, "https://reuse2.example.com/p", [_CSS], revisions=1)

    r = await client.get(
        "/dashboard/register/url-check?url=https://reuse2.example.com/p", headers=_HEADERS
    )
    assert _choices(r.text) == {
        str(a.info_source_id): False,
        str(b.info_source_id): False,
        "new": False,
    }
    assert "1 earlier revision will appear" in r.text
    assert _dispatch_island(r.text)["source_choice"] == ""


@pytest.mark.asyncio
async def test_url_check_case_b_flags_a_stored_spec_the_schema_rejects(client, session):
    await _unbound(session, "https://reuse3.example.com/p", [_STALE])

    r = await client.get(
        "/dashboard/register/url-check?url=https://reuse3.example.com/p", headers=_HEADERS
    )
    assert "fails the current schema" in r.text
    assert "selector" in r.text


@pytest.mark.asyncio
async def test_register_case_b_reuses_the_one_source(client, session):
    url = "https://reuse4.example.com/p"
    src = await _unbound(session, url, [_FULL_PAGE], revisions=2)

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(src.info_source_id)),
    )
    assert resp.status_code == 303
    assert [s.info_source_id for s in await _sources_at(session, url)] == [src.info_source_id]
    (item,) = await _items_named(session, "Case B Item")
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    assert binding.info_source_id == src.info_source_id

    payloads = (
        await session.execute(
            select(ChangesOutboxRow.payload).where(ChangesOutboxRow.topic == "info.changes")
        )
    ).scalars()
    events = [p for p in payloads if p.get("event_type") == "info_item_primary_changed"]
    assert len(events) == 1
    assert events[0]["old_info_source_id"] is None
    assert events[0]["new_info_source_id"] == str(src.info_source_id)


@pytest.mark.asyncio
async def test_register_case_b_saves_edited_specs_onto_the_reused_source(client, session):
    url = "https://reuse5.example.com/p"
    src = await _unbound(session, url, [_FULL_PAGE])

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(src.info_source_id), source_specs=json.dumps([_CSS])),
    )
    assert resp.status_code == 303
    await session.refresh(src)
    assert src.source_specs == [_CSS]


@pytest.mark.asyncio
async def test_register_case_b_unchosen_is_refused(client, session):
    url = "https://reuse6.example.com/p"
    a = await _unbound(session, url, [_FULL_PAGE])
    await _unbound(session, url, [_CSS])

    resp = await client.post("/dashboard/register", headers=_HEADERS, data=_submit(url))
    assert resp.status_code == 422
    assert "registerWizard(1)" in resp.text
    assert "Choose" in resp.text
    assert await _items_named(session, "Case B Item") == []
    assert len(await _sources_at(session, url)) == 2
    # The card re-renders server-side, still with nothing chosen.
    assert _choices(resp.text)[str(a.info_source_id)] is False


@pytest.mark.asyncio
async def test_register_case_b_opt_out_creates_a_new_source(client, session):
    url = "https://reuse7.example.com/p"
    src = await _unbound(session, url, [_FULL_PAGE])

    resp = await client.post(
        "/dashboard/register", headers=_HEADERS, data=_submit(url, source_choice="new")
    )
    assert resp.status_code == 303
    sources = await _sources_at(session, url)
    assert len(sources) == 2
    (item,) = await _items_named(session, "Case B Item")
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    assert binding.info_source_id != src.info_source_id


@pytest.mark.asyncio
async def test_register_case_b_refuses_a_stored_spec_the_schema_rejects(client, session):
    url = "https://reuse8.example.com/p"
    src = await _unbound(session, url, [_STALE])

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(src.info_source_id), source_specs=json.dumps([_STALE])),
    )
    assert resp.status_code == 422
    assert "registerWizard(2)" in resp.text
    assert "selector" in resp.text
    assert await _items_named(session, "Case B Item") == []
    # The operator's choice survives the re-render.
    assert _choices(resp.text)[str(src.info_source_id)] is True
    await session.refresh(src)
    assert src.source_specs == [_STALE]


@pytest.mark.asyncio
async def test_register_case_b_source_bound_since_the_check_is_a_409(client, session):
    url = "https://reuse9.example.com/p"
    src = await _unbound(session, url, [_FULL_PAGE])
    other = InfoItem(name="Got There First")
    session.add(other)
    await session.flush()
    await bind_info_source(
        session, info_item_id=other.info_item_id, info_source_id=src.info_source_id
    )
    await session.flush()

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(src.info_source_id)),
    )
    assert resp.status_code == 409
    assert "Got There First" in resp.text
    assert "Submit again to create a new source" in resp.text
    assert await _items_named(session, "Case B Item") == []


@pytest.mark.asyncio
async def test_register_case_b_choice_must_be_a_source_at_this_url(client, session):
    url = "https://reuse10.example.com/p"
    await _unbound(session, url, [_FULL_PAGE])
    elsewhere = await _unbound(session, "https://reuse10.example.com/other", [_FULL_PAGE])

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(elsewhere.info_source_id)),
    )
    assert resp.status_code == 422
    assert await _items_named(session, "Case B Item") == []


@pytest.mark.asyncio
async def test_register_review_names_the_information_source(client):
    r = await client.get("/dashboard/register", headers=_HEADERS)
    assert 'x-text="sourceChoiceLabel"' in r.text


@pytest.mark.asyncio
async def test_url_check_case_b_reports_a_malformed_stored_spec(client, session):
    """A stored element that is not an object is a spec error, not a 500 (CR 3)."""
    await _unbound(session, "https://reuse11.example.com/p", ["not-a-spec"])

    r = await client.get(
        "/dashboard/register/url-check?url=https://reuse11.example.com/p", headers=_HEADERS
    )
    assert r.status_code == 200
    assert "fails the current schema" in r.text
    assert "/source_specs/0" in r.text


@pytest.mark.parametrize(
    ("specs", "summary"),
    [
        ([_CSS], "css: #a"),
        ([_FULL_PAGE], "full_page"),
        ([_CSS, _FULL_PAGE], "2 specs (css + full_page)"),
        (["not-a-spec"], "?"),
    ],
)
def test_specs_summary_matches_the_wizards(specs, summary):
    """The card's server-side summary mirrors the wizard's ``selectorSummary`` (CR 7)."""
    assert _specs_summary(specs) == summary


def test_the_status_line_never_raises_on_an_unexpected_spec():
    """CR 4: the card's error handler must not itself raise if the spec lacks ``extraction``."""
    exc = TargetHttpError(404, challenge=False)
    assert _target_http_error_line(exc, {}).endswith("The spec was not tested.")
    assert _target_http_error_line(exc, {"extraction": None}).endswith("The spec was not tested.")


class _UnreachableFetcher:
    async def execute(self, effect) -> FetchResult:
        raise httpx.ConnectError("[Errno -2] Name or service not known")


@pytest.mark.asyncio
async def test_preview_of_an_unreachable_target_says_so(client):
    """CR 7: the transport failure reads like the status refusal beside it, not raw httpx text."""
    r = await _preview(client, _UnreachableFetcher(), '{"algorithm":"full_page"}')
    assert (
        "The target could not be reached ([Errno -2] Name or service not known): "
        "nothing to extract." in r.text
    )
    assert r.text.count('class="text-sm text-danger"') == 1
    assert "Retrieval successful" not in r.text


# ---------------------------------------------------------------------------
# Organization: defaulted from the orgs linked on the URL's domain (archiver#471)
# ---------------------------------------------------------------------------

_OTHER_ID = "01JPM00000000000000000000C"
_WSLCB_LABEL = f"{WSLCB_NAME} (WSLCB)"


@pytest.fixture
def power_map():
    pm = FakePowerMap(org())
    app.dependency_overrides[get_power_map] = lambda: pm
    yield pm
    app.dependency_overrides.pop(get_power_map, None)


@pytest.fixture
def no_power_map():
    app.dependency_overrides[get_power_map] = lambda: None
    yield
    app.dependency_overrides.pop(get_power_map, None)


async def _org_linked_on(session, domain: str, pm_org_id: str = WSLCB_ID, **values) -> None:
    """An item on ``domain`` linked to ``pm_org_id``, its snapshot stored once."""
    if await session.get(PmOrganization, pm_org_id) is None:
        now = datetime.now(UTC)
        session.add(
            PmOrganization(
                pm_org_id=pm_org_id,
                name=values.get("name", WSLCB_NAME),
                acronym=values.get("acronym", "WSLCB"),
                active=True,
                pm_updated_at=now,
                checked_at=now,
            )
        )
        await session.flush()  # no relationship orders the FK's insert
    item = InfoItem(name=f"Linked on {domain}", rep_fields={}, pm_org_id=pm_org_id)
    source = InfoSource(url=f"https://{domain}/{ULID()}", source_specs=[], domain_name=domain)
    session.add_all([item, source])
    await session.flush()
    session.add(
        InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id)
    )
    await session.flush()


def _org_submit(url: str, **extra) -> dict:
    return {
        "url": url,
        "source_specs": _VALID_SPEC,
        "name": extra.pop("name", "Org Item"),
        "description": "",
        **extra,
    }


def _hidden_org(html: str) -> str:
    tag = re.search(r'<input[^>]*name="pm_org_id"[^>]*>', html).group(0)
    return re.search(r'value="([^"]*)"', tag).group(1)


def _org_input_value(html: str) -> str:
    tag = re.search(r'<input[^>]*id="reg-org-input"[^>]*>', html).group(0)
    return re.search(r'value="([^"]*)"', tag).group(1)


@pytest.mark.asyncio
async def test_url_check_one_linked_org_is_the_default(client, session, power_map):
    await _org_linked_on(session, "lcb.wa.gov")
    await _org_linked_on(session, "lcb.wa.gov")

    r = await client.get(
        "/dashboard/register/url-check?url=https://lcb.wa.gov/new", headers=_HEADERS
    )

    assert _dispatch_island(r.text)["org_default"] == {
        "pm_org_id": WSLCB_ID,
        "label": _WSLCB_LABEL,
    }
    # The suggestions ride along out of band, into the step-3 type-ahead.
    assert re.search(r'id="reg-org-results"[^>]*hx-swap-oob', r.text)
    assert "Linked to 2 items on this domain" in r.text
    assert power_map.calls == []


@pytest.mark.asyncio
async def test_url_check_two_linked_orgs_preselect_none(client, session, power_map):
    await _org_linked_on(session, "leg.wa.gov")
    await _org_linked_on(session, "leg.wa.gov", _OTHER_ID, name="Office of Program Research")

    r = await client.get(
        "/dashboard/register/url-check?url=https://leg.wa.gov/bill", headers=_HEADERS
    )

    assert _dispatch_island(r.text)["org_default"] is None
    assert f'data-pm-org-id="{WSLCB_ID}"' in r.text
    assert f'data-pm-org-id="{_OTHER_ID}"' in r.text


@pytest.mark.asyncio
async def test_url_check_a_domain_with_no_linked_org_has_no_default(client, session, power_map):
    r = await client.get(
        "/dashboard/register/url-check?url=https://unlinked.example.com/p", headers=_HEADERS
    )

    assert _dispatch_island(r.text)["org_default"] is None
    assert 'role="option"' not in r.text


@pytest.mark.asyncio
async def test_url_check_with_power_map_dormant_offers_no_org(client, session, no_power_map):
    await _org_linked_on(session, "lcb.wa.gov")

    r = await client.get(
        "/dashboard/register/url-check?url=https://lcb.wa.gov/new", headers=_HEADERS
    )

    assert _dispatch_island(r.text)["org_default"] is None
    assert "hx-swap-oob" not in r.text


@pytest.mark.asyncio
async def test_step_three_offers_the_organization_type_ahead(client, power_map):
    r = await client.get("/dashboard/register", headers=_HEADERS)

    assert re.search(r'<input[^>]*id="reg-org-input"[^>]*role="combobox"', r.text)
    assert re.search(r'<input[^>]*id="reg-org-input"[^>]*aria-describedby="reg-org-hint"', r.text)
    assert 'name="pm_org_id"' in r.text
    assert 'data-enter-submits="false"' in r.text


@pytest.mark.asyncio
async def test_step_three_says_linking_is_unavailable_when_dormant(client, no_power_map):
    r = await client.get("/dashboard/register", headers=_HEADERS)

    assert "Power Map not configured: linking is unavailable." in r.text
    assert 'id="reg-org-input"' not in r.text
    assert 'name="pm_org_id"' not in r.text
    assert 'for="reg-org-input"' not in r.text  # no label pointing at a missing control


@pytest.mark.asyncio
async def test_register_with_an_org_creates_the_item_linked(client, session, power_map):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule", pm_org_id=WSLCB_ID, q=_WSLCB_LABEL),
    )

    assert resp.status_code == 303
    (item,) = await _items_named(session, "Org Item")
    assert resp.headers["location"] == f"/dashboard/info-items/{item.info_item_id}"
    assert item.pm_org_id == WSLCB_ID
    assert "org" not in (item.rep_fields or {})
    snapshot = await session.get(PmOrganization, WSLCB_ID)
    assert snapshot is not None and snapshot.name == WSLCB_NAME
    assert power_map.calls == [("get_org", WSLCB_ID, None)]


@pytest.mark.asyncio
async def test_register_with_the_org_cleared_creates_it_unlinked(client, session, power_map):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule2", pm_org_id="", q=""),
    )

    assert resp.status_code == 303
    (item,) = await _items_named(session, "Org Item")
    assert item.pm_org_id is None
    assert power_map.calls == []


@pytest.mark.asyncio
async def test_register_with_an_org_power_map_lacks_reopens_step_three(client, session, power_map):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule3", pm_org_id=_OTHER_ID, q="Typed Board"),
    )

    assert resp.status_code == 422
    assert "registerWizard(3)" in resp.text
    assert "Power Map has no such organization" in resp.text
    # A screen reader reaching the field hears why it was refused.
    assert re.search(r'<p id="reg-org-error"[^>]*>\s*Power Map has no such', resp.text)
    assert re.search(
        r'<input[^>]*id="reg-org-input"[^>]*aria-describedby="reg-org-error reg-org-hint"',
        resp.text,
    )
    assert await _items_named(session, "Org Item") == []
    assert await _sources_at(session, "https://lcb.wa.gov/rule3") == []


@pytest.mark.asyncio
async def test_register_with_an_unnamed_org_reopens_step_three(client, session, power_map):
    power_map.plant(org(pm_org_id=_OTHER_ID, name=None))

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule4", pm_org_id=_OTHER_ID, q="Nameless"),
    )

    assert resp.status_code == 422
    assert "registerWizard(3)" in resp.text
    assert "no name" in resp.text
    assert await _items_named(session, "Org Item") == []
    assert await _sources_at(session, "https://lcb.wa.gov/rule4") == []


@pytest.mark.asyncio
async def test_case_b_with_an_unnamed_org_leaves_the_source_unbound(client, session, power_map):
    """apply_org_snapshot's own refusal undoes the savepoint: no item, no bind, old specs."""
    power_map.plant(org(pm_org_id=_OTHER_ID, name=None))
    url = "https://lcb.wa.gov/reuse-unnamed"
    src = await _unbound(session, url, [_FULL_PAGE], revisions=1)
    source_id, specs_before = src.info_source_id, list(src.source_specs)
    edited = json.dumps([_CSS])  # an edit the rolled-back savepoint must undo

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(source_id), pm_org_id=_OTHER_ID, source_specs=edited),
    )

    assert resp.status_code == 422
    assert "registerWizard(3)" in resp.text
    assert "no name" in resp.text
    assert await _items_named(session, "Case B Item") == []
    bindings = await session.scalars(
        select(InfoItemSource).where(InfoItemSource.info_source_id == source_id)
    )
    assert bindings.all() == []
    reloaded = await session.get(InfoSource, source_id, populate_existing=True)
    assert reloaded.source_specs == specs_before


@pytest.mark.asyncio
async def test_register_with_power_map_down_creates_it_unlinked_and_says_so(
    client, session, power_map
):
    power_map.unavailable = PowerMapUnavailableError("request timed out")

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule5", pm_org_id=WSLCB_ID, q=_WSLCB_LABEL),
    )

    assert resp.status_code == 303
    (item,) = await _items_named(session, "Org Item")
    assert item.pm_org_id is None
    assert resp.headers["location"] == (
        f"/dashboard/info-items/{item.info_item_id}?org_link=unavailable"
    )


@pytest.mark.asyncio
async def test_register_with_power_map_dormant_creates_it_unlinked_and_says_so(
    client, session, no_power_map
):
    """A tab opened before Power Map went dormant still sends its choice."""
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule6", pm_org_id=WSLCB_ID, q=_WSLCB_LABEL),
    )

    assert resp.status_code == 303
    (item,) = await _items_named(session, "Org Item")
    assert item.pm_org_id is None
    assert resp.headers["location"].endswith("?org_link=not-configured")


@pytest.mark.asyncio
async def test_register_with_power_map_dormant_and_no_org_says_nothing(
    client, session, no_power_map
):
    resp = await client.post(
        "/dashboard/register", headers=_HEADERS, data=_org_submit("https://lcb.wa.gov/rule7")
    )

    assert resp.status_code == 303
    assert "?" not in resp.headers["location"]


@pytest.mark.asyncio
async def test_register_case_b_reuse_with_an_org_links_it(client, session, power_map):
    url = "https://lcb.wa.gov/reuse-org"
    src = await _unbound(session, url, [_FULL_PAGE], revisions=1)

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_submit(url, source_choice=str(src.info_source_id), pm_org_id=WSLCB_ID),
    )

    assert resp.status_code == 303
    (item,) = await _items_named(session, "Case B Item")
    assert item.pm_org_id == WSLCB_ID
    binding = (
        await session.execute(
            select(InfoItemSource).where(InfoItemSource.info_item_id == item.info_item_id)
        )
    ).scalar_one()
    assert binding.info_source_id == src.info_source_id


@pytest.mark.asyncio
async def test_a_refused_submit_keeps_the_org_choice(client, session, power_map):
    await _org_linked_on(session, "lcb.wa.gov")

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule8", name="", pm_org_id=WSLCB_ID, q=_WSLCB_LABEL),
    )

    assert resp.status_code == 422
    assert power_map.calls == []  # refused before Power Map is asked
    assert _hidden_org(resp.text) == WSLCB_ID
    assert _org_input_value(resp.text) == _WSLCB_LABEL
    # The re-render's island carries no default: the choice above is the
    # operator's, and a cleared default must stay cleared.
    assert "org_default" not in _dispatch_island(resp.text)
    # The step-3 list opens on the domain's suggestions, rendered in place.
    assert "hx-swap-oob" not in resp.text
    assert f'data-pm-org-id="{WSLCB_ID}"' in resp.text


@pytest.mark.asyncio
async def test_a_refused_submit_keeps_a_cleared_org_cleared(client, session, power_map):
    await _org_linked_on(session, "lcb.wa.gov")

    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/rule9", name="", pm_org_id="", q=""),
    )

    assert resp.status_code == 422
    assert _hidden_org(resp.text) == ""
    assert "org_default" not in _dispatch_island(resp.text)


# ---------------------------------------------------------------------------
# A refused field names its error to assistive tech (archiver#600)
# ---------------------------------------------------------------------------


def _open_tag(html: str, element_id: str) -> str:
    """The opening tag carrying ``id="…"``, whatever its attribute order."""
    match = re.search(rf'<[a-z]+\b[^>]*\bid="{re.escape(element_id)}"[^>]*>', html)
    assert match, f"no element with id={element_id!r}"
    return match.group(0)


def _refused(**fields) -> dict:
    return {
        "url": "https://aria.example.com/page",
        "source_specs": _VALID_SPEC,
        "name": "Aria Item",
        "description": "",
        **fields,
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fields", "control", "error", "message", "error_class"),
    [
        (
            {"url": "not-a-valid-url"},
            "reg-url",
            "reg-url-error",
            "URL must have scheme and host",
            "form-input--error",
        ),
        (
            {"source_specs": "not json"},
            "reg-source-specs",
            "reg-source-specs-error",
            "Invalid source_specs",
            "form-textarea--error",
        ),
        ({"name": ""}, "reg-name", "reg-name-error", "Name is required.", "form-input--error"),
    ],
    ids=["url", "source_specs", "name"],
)
async def test_a_refused_field_is_described_by_its_error(
    client, fields, control, error, message, error_class
):
    resp = await client.post("/dashboard/register", headers=_HEADERS, data=_refused(**fields))

    assert resp.status_code == 422
    error_tag = _open_tag(resp.text, error)
    assert error_tag.startswith("<p ")
    # The boosted 422 swaps the whole page and moves no focus: the alert speaks.
    assert 'role="alert"' in error_tag
    assert re.search(rf'id="{error}"[^>]*>\s*{re.escape(message)}\S', resp.text)
    tag = _open_tag(resp.text, control)
    assert f'aria-describedby="{error}"' in tag
    assert 'aria-invalid="true"' in tag
    assert error_class in tag


@pytest.mark.asyncio
async def test_an_unchosen_case_b_group_is_described_by_its_error(client, session):
    url = "https://aria-reuse.example.com/p"
    await _unbound(session, url, [_FULL_PAGE])
    await _unbound(session, url, [_CSS])

    resp = await client.post("/dashboard/register", headers=_HEADERS, data=_submit(url))

    assert resp.status_code == 422
    assert 'role="alert"' in _open_tag(resp.text, "reg-source-choice-error")
    assert re.search(r'<fieldset[^>]*aria-describedby="reg-source-choice-error"', resp.text)


@pytest.mark.asyncio
async def test_a_refused_org_is_marked_invalid(client, session, power_map):
    resp = await client.post(
        "/dashboard/register",
        headers=_HEADERS,
        data=_org_submit("https://lcb.wa.gov/aria", pm_org_id=_OTHER_ID, q="Typed Board"),
    )

    assert resp.status_code == 422
    assert 'aria-invalid="true"' in _open_tag(resp.text, "reg-org-input")
    assert 'role="alert"' in _open_tag(resp.text, "reg-org-error")


@pytest.mark.asyncio
async def test_one_refused_field_leaves_the_others_undescribed(client):
    """Only the refused field points at an error: no reference to an id that isn't there."""
    resp = await client.post("/dashboard/register", headers=_HEADERS, data=_refused(name=""))

    assert resp.status_code == 422
    for control in ("reg-url", "reg-source-specs"):
        tag = _open_tag(resp.text, control)
        assert "aria-describedby" not in tag
        assert "aria-invalid" not in tag
    assert 'id="reg-url-error"' not in resp.text
    assert 'id="reg-source-specs-error"' not in resp.text


@pytest.mark.asyncio
async def test_a_fresh_wizard_describes_no_field_by_an_error(client, power_map):
    r = await client.get("/dashboard/register", headers=_HEADERS)

    assert "aria-invalid" not in r.text
    assert not re.search(r'id="reg-[a-z-]+-error"', r.text)
    for control in ("reg-url", "reg-source-specs", "reg-name"):
        assert "aria-describedby" not in _open_tag(r.text, control)
    assert 'aria-describedby="reg-org-hint"' in _open_tag(r.text, "reg-org-input")


@pytest.mark.asyncio
async def test_the_url_checks_case_b_card_has_no_error_to_point_at(client, session):
    """The htmx card renders without the wizard's ``errors``: no reference, no crash."""
    url = "https://aria-card.example.com/p"
    await _unbound(session, url, [_FULL_PAGE])

    r = await client.get(f"/dashboard/register/url-check?url={url}", headers=_HEADERS)

    assert r.status_code == 200
    assert "<fieldset" in r.text
    assert "aria-describedby" not in r.text
