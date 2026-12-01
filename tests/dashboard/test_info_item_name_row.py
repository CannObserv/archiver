"""The Overview's name, editable in place (archiver#474).

The ``<h1>`` beside a row-level Edit, flipping by ``editableField`` to an input,
Cancel and Save. ``PUT …/{id}/name`` stores the trimmed name through
``rename_info_item`` and answers with the row plus a top-level ``<title>``, which
htmx lifts into ``document.title``. A blank or over-long name is a 422 into the
row's inline error, leaving the typed value on screen. Dashboard only: no API
route (operator, 2026-12-01).

**What a rename does not touch** is a test here too: the rep bag, the RepSpec
assignments and the outbox - a rename announces nothing on ``info.registry``.
"""

import logging
import re
from datetime import UTC, datetime

import pytest
from sqlalchemy import func, select

from src.core.models import (
    AppUser,
    ChangesOutboxRow,
    InfoItem,
    InfoItemRepSpec,
    RepSpec,
)
from src.dashboard.routes import info_items as info_items_routes

_HEADERS = {"X-ExeDev-UserID": "ext-name", "X-ExeDev-Email": "name@example.com"}
_LOGGER = "src.dashboard.routes.info_items"


async def _item(session, name: str = "WSLCB - Rules", **values) -> InfoItem:
    item = InfoItem(name=name, **values)
    session.add(item)
    await session.flush()
    return item


def _detail(item: InfoItem) -> str:
    return f"/dashboard/info-items/{item.info_item_id}"


def _put(item_or_id) -> str:
    item_id = getattr(item_or_id, "info_item_id", item_or_id)
    return f"/dashboard/info-items/{item_id}/name"


def _title(html: str) -> str:
    (title,) = re.findall(r"<title>(.*?)</title>", html, re.S)
    return title


def _renamed(caplog) -> list[logging.LogRecord]:
    return [r for r in caplog.records if r.getMessage() == "info item renamed"]


# --- The row on the page ---


_HEADING = '<h1 class="entity-card__title" id="info-item-heading" tabindex="-1">'


def _between(html: str, start: str, end: str) -> str:
    return html[html.index(start) : html.index(end)]


@pytest.mark.asyncio
async def test_the_heading_is_plain_and_carries_no_control(client, session):
    """#583: no Edit beside the <h1>; the name is edited in its own row."""
    item = await _item(session)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert r.status_code == 200
    assert _HEADING + "WSLCB - Rules</h1>" in r.text
    header = _between(r.text, 'class="entity-card__header"', 'class="detail-grid"')
    assert "Edit" not in header
    assert "hx-swap-oob" not in header


@pytest.mark.asyncio
async def test_the_name_is_a_field_row_first_in_the_overview_grid(client, session):
    """#583: the Organization row's shape - a label, a readout spanning the row,
    Edit at its right in .field-row__actions - first in the .detail-grid."""
    item = await _item(session)

    r = await client.get(_detail(item), headers=_HEADERS)

    grid = r.text[r.text.index('class="detail-grid"') :]
    assert grid.index('id="ii-name"') < grid.index('id="ii-org"')
    row = _between(grid, 'id="ii-name"', 'id="ii-org"')
    assert "detail-grid__item--full" in r.text[r.text.index('id="ii-name"') - 80 :][:200]
    assert 'class="field-row-group" x-data="editableField"' in row
    assert (
        '<label class="field-row__label" id="ii-name-label" for="ii-name-input">Name</label>' in row
    )
    assert '<div class="field-row__readout">WSLCB - Rules</div>' in row
    actions = row[row.index('class="field-row__actions"') :]
    assert 'aria-label="Edit name"' in actions[: actions.index("</div>")]


@pytest.mark.asyncio
async def test_the_form_puts_to_the_route_with_the_columns_limit(client, session):
    item = await _item(session)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert f'hx-put="{_put(item)}"' in r.text
    assert 'hx-target="#ii-name"' in r.text
    assert 'hx-target-422="#ii-name-error"' in r.text
    assert 'id="ii-name-error"' in r.text
    assert 'maxlength="200"' in r.text
    assert 'x-ref="field"' in r.text  # editableField's Cancel restores it
    assert 'value="WSLCB - Rules"' in r.text


@pytest.mark.asyncio
async def test_the_full_page_carries_no_focus_script_or_extra_title(client, session):
    item = await _item(session)

    r = await client.get(_detail(item), headers=_HEADERS)

    assert r.text.count("<title>") == 1
    assert 'getElementById("info-item-heading")' not in r.text


# --- PUT …/name ---


@pytest.mark.asyncio
async def test_a_rename_stores_the_trimmed_name_and_answers_the_row(client, session):
    item = await _item(session)

    r = await client.put(_put(item), headers=_HEADERS, data={"name": "  WSLCB - Board Rules "})

    assert r.status_code == 200
    assert 'id="ii-name"' in r.text
    assert '<div class="field-row__readout">WSLCB - Board Rules</div>' in r.text
    # The <h1> follows out of band (#583): it sits outside the row.
    assert (
        '<h1 class="entity-card__title" id="info-item-heading" tabindex="-1"'
        ' hx-swap-oob="true">WSLCB - Board Rules</h1>'
    ) in r.text
    # Focus back on the heading: the Save that was clicked is gone.
    assert 'getElementById("info-item-heading")' in r.text
    await session.refresh(item)
    assert item.name == "WSLCB - Board Rules"


@pytest.mark.asyncio
async def test_the_answer_carries_the_title_the_page_would_render(client, session):
    item = await _item(session)

    r = await client.put(_put(item), headers=_HEADERS, data={"name": "New & <improved>"})
    page = await client.get(_detail(item), headers=_HEADERS)

    assert _title(r.text) == _title(page.text)
    assert _title(r.text) == "New &amp; &lt;improved&gt; - Cannabis Observer"
    # Top level, before the row: htmx lifts only a top-level <title>.
    assert r.text.lstrip().startswith("<title>")


@pytest.mark.asyncio
async def test_a_rename_logs_old_new_and_the_actor_by_id(client, session, caplog):
    item = await _item(session)

    with caplog.at_level(logging.INFO, logger=_LOGGER):
        r = await client.put(_put(item), headers=_HEADERS, data={"name": "New name"})

    assert r.status_code == 200
    user = await session.scalar(select(AppUser).where(AppUser.external_id == "ext-name"))
    (record,) = _renamed(caplog)
    assert record.levelno == logging.INFO
    assert record.info_item_id == str(item.info_item_id)
    assert (record.old_name, record.new_name) == ("WSLCB - Rules", "New name")
    assert record.surface == "dashboard"
    assert record.changed_by == str(user.id)
    assert "name@example.com" not in repr(record.__dict__)


@pytest.mark.asyncio
async def test_the_same_name_is_a_quiet_no_op(client, session, caplog):
    stamp = datetime(2026, 1, 1, tzinfo=UTC)
    item = await _item(session, updated_at=stamp)

    with caplog.at_level(logging.INFO, logger=_LOGGER):
        r = await client.put(_put(item), headers=_HEADERS, data={"name": " WSLCB - Rules "})

    assert r.status_code == 200
    assert ">WSLCB - Rules</h1>" in r.text  # the out-of-band heading, unchanged
    assert _renamed(caplog) == []
    await session.refresh(item)
    assert item.updated_at == stamp


@pytest.mark.parametrize(
    ("posted", "said"),
    [("", "blank"), ("   ", "blank"), ("x" * 201, "200"), ("a\x00b", "control character")],
)
@pytest.mark.asyncio
async def test_a_blank_or_over_long_name_is_an_inline_error(client, session, caplog, posted, said):
    item = await _item(session)

    with caplog.at_level(logging.INFO, logger=_LOGGER):
        r = await client.put(_put(item), headers=_HEADERS, data={"name": posted})

    assert r.status_code == 422
    assert 'id="ii-name-error"' in r.text
    assert said in r.text
    assert "<title>" not in r.text
    assert _renamed(caplog) == []
    await session.refresh(item)
    assert item.name == "WSLCB - Rules"


@pytest.mark.asyncio
async def test_a_missing_name_field_is_the_blank_refusal(client, session):
    item = await _item(session)

    r = await client.put(_put(item), headers=_HEADERS, data={})

    assert r.status_code == 422
    assert "blank" in r.text


@pytest.mark.asyncio
async def test_an_unknown_item_is_a_404(client, session):
    r = await client.put(
        _put("01ARZ3NDEKTSV4RRFFQ69G5FAV"), headers=_HEADERS, data={"name": "New name"}
    )

    assert r.status_code == 404


@pytest.mark.asyncio
async def test_an_archived_item_can_be_renamed(client, session):
    item = await _item(session, archived_at=datetime.now(UTC))

    r = await client.put(_put(item), headers=_HEADERS, data={"name": "New name"})

    assert r.status_code == 200
    await session.refresh(item)
    assert item.name == "New name"


# --- What a rename does not touch ---


@pytest.mark.asyncio
async def test_a_rename_leaves_the_bag_the_assignments_and_the_bus_alone(
    client, session, bind_source
):
    bag = {"info_item": {"name": "Rules"}, "org": {"acronym": "WSLCB"}}
    item = await _item(session, rep_fields=bag)
    await bind_source(session, item, slug="rename-no-touch")
    spec = RepSpec(
        provider="gcs",
        name="Rename Layout",
        schema_version=1,
        document={
            "provider": "gcs",
            "version": 1,
            "credentials_alias": "default",
            "bucket": "test-bucket",
            "required_fields": ["info_item.name_slug"],
            "path_template": "items/{info_item.name_slug}/{source_revision.id}.html",
        },
    )
    session.add(spec)
    await session.flush()
    assignment = InfoItemRepSpec(
        info_item_id=item.info_item_id,
        rep_spec_id=spec.rep_spec_id,
        activated_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    session.add(assignment)
    await session.flush()
    outbox_before = await session.scalar(select(func.count()).select_from(ChangesOutboxRow))
    generation_before = item.announcement_generation

    r = await client.put(_put(item), headers=_HEADERS, data={"name": "WSLCB - Board Rules"})

    assert r.status_code == 200
    await session.refresh(item)
    await session.refresh(assignment)
    assert item.name == "WSLCB - Board Rules"
    assert item.rep_fields == bag
    assert item.announcement_generation == generation_before
    assert (assignment.activated_at, assignment.deactivated_at) == (
        datetime(2026, 1, 1, tzinfo=UTC),
        None,
    )
    assert (
        await session.scalar(select(func.count()).select_from(ChangesOutboxRow))
    ) == outbox_before


@pytest.mark.asyncio
async def test_a_refusal_renders_with_no_transaction_left_open(client, session, monkeypatch):
    """CR 3 (#405): the refusal ends ``_resolve_item``'s read before it renders,
    as the tags row's does, so no transaction is held across render and send."""
    item = await _item(session)
    await session.commit()
    session.expunge_all()  # else _resolve_item answers from memory, opening nothing
    seen: list[bool] = []
    real = info_items_routes._templates.TemplateResponse

    def _spy(request, name, *args, **kwargs):
        if name == "info_items/_name_error.html":
            seen.append(session.in_transaction())
        return real(request, name, *args, **kwargs)

    monkeypatch.setattr(info_items_routes._templates, "TemplateResponse", _spy)

    r = await client.put(_put(item), headers=_HEADERS, data={"name": "   "})

    assert r.status_code == 422
    assert seen == [False]
