"""The Replication section on InfoItem detail, in real Chromium (archiver#654).

What the HTML tests can't see:

- **Earlier runs** is a button-toggled row (a ``<details>`` can't span a table
  row), so its keyboard behaviour is the button's: Enter and Space toggle it,
  and ``aria-expanded`` follows. Its open state lives on the section, which no
  swap replaces, so a poll tick that re-renders the table keeps the row open,
  and htmx gives the toggle its focus back by id.
- A Path fields group's Escape restores the stored values and focuses Edit,
  and its read-only path line keeps the space after "Path".
- The Add flow and an open history fit a phone: the page never scrolls sideways.
"""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import async_sessionmaker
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
from tests.browser.conftest import NARROW, PHONE, OpenPage, htmx_bound

T0 = datetime(2026, 5, 2, tzinfo=UTC)
_ORG_PATH = "organizations/{org.title_slug}/{source_revision.id}.{source_revision.ext}"


@dataclass
class Seeded:
    item_id: str
    aid: str
    free_spec_id: str


def _spec(name: str, *required: str) -> RepSpec:
    return RepSpec(
        provider="gcs",
        name=name,
        schema_version=1,
        document={
            "provider": "gcs",
            "credentials_alias": "gcs-publication",
            "path_template": _ORG_PATH,
            "required_fields": list(required),
        },
    )


@pytest.fixture
async def seeded(test_engine) -> AsyncIterator[Seeded]:
    """An item with one destination, two finished runs and one still open
    (so the section polls), plus a spec not yet assigned. Deleted afterwards."""
    factory = async_sessionmaker(test_engine, expire_on_commit=False)
    async with factory() as s:
        item = InfoItem(name="WSLCB - Replication", rep_fields={"org": {"title": "WSLCB"}})
        source = InfoSource(url=f"https://example.com/{ULID()}", source_specs=[])
        spec = _spec("Org Layout", "org.title_slug")
        free = _spec("Second Layout", "org.title_slug")
        s.add_all([item, source, spec, free])
        await s.flush()
        s.add(InfoItemSource(info_item_id=item.info_item_id, info_source_id=source.info_source_id))
        revision = SourceRevision(
            info_source_id=source.info_source_id,
            content_fingerprint="sha256:" + "c" * 64,
            captured_at=T0,
            content_cache_uri="file:///blobs/c.bin",
            content_cache_expires_at=datetime.now(UTC) + timedelta(days=6),
            source_media_type="text/html",
        )
        assignment = InfoItemRepSpec(
            info_item_id=item.info_item_id, rep_spec_id=spec.rep_spec_id, activated_at=T0
        )
        s.add_all([revision, assignment])
        await s.flush()
        runs = [
            ("cmd-browser-1", T0 + timedelta(minutes=1), "complete"),
            ("cmd-browser-2", T0 + timedelta(minutes=2), "complete"),
            ("cmd-browser-3", datetime.now(UTC), "requested"),
        ]
        for cid, issued, state in runs:
            s.add(
                ReplicationCommand(
                    command_id=cid,
                    info_item_rep_spec_id=assignment.id,
                    source_revision_id=revision.source_revision_id,
                    info_source_id=source.info_source_id,
                    provider="gcs",
                    credentials_alias="gcs-publication",
                    destination=f"organizations/wslcb/{cid}.html",
                    media_type="text/html",
                    state=state,
                    trigger="manual",
                    issued_at=issued,
                    closed_at=issued if state == "complete" else None,
                )
            )
        await s.commit()
        ids = (item.info_item_id, source.info_source_id, assignment.id)
        specs = (spec.rep_spec_id, free.rep_spec_id)
        seeded = Seeded(str(item.info_item_id), str(assignment.id), str(free.rep_spec_id))
    try:
        yield seeded
    finally:
        async with factory() as s:
            await s.execute(
                delete(ReplicationCommand).where(ReplicationCommand.info_item_rep_spec_id == ids[2])
            )
            await s.execute(delete(InfoItemRepSpec).where(InfoItemRepSpec.info_item_id == ids[0]))
            await s.execute(delete(SourceRevision).where(SourceRevision.info_source_id == ids[1]))
            await s.execute(delete(InfoItemSource).where(InfoItemSource.info_item_id == ids[0]))
            await s.execute(delete(InfoSource).where(InfoSource.info_source_id == ids[1]))
            await s.execute(delete(RepSpec).where(RepSpec.rep_spec_id.in_(specs)))
            await s.execute(delete(InfoItem).where(InfoItem.info_item_id == ids[0]))
            await s.commit()


async def _overflow(page) -> int:
    return await page.evaluate(
        "document.documentElement.scrollWidth - document.documentElement.clientWidth"
    )


async def test_earlier_runs_toggles_from_the_keyboard(open_page: OpenPage, seeded: Seeded) -> None:
    page = await open_page(f"/dashboard/info-items/{seeded.item_id}")
    toggle = page.locator(f"#rs-history-toggle-{seeded.aid}")
    history = page.locator(f"#rs-history-{seeded.aid}")

    assert await toggle.get_attribute("aria-controls") == f"rs-history-{seeded.aid}"
    assert await toggle.get_attribute("aria-expanded") == "false"
    assert not await history.is_visible()

    await toggle.focus()
    await page.keyboard.press("Enter")
    await page.wait_for_function(
        "(id) => document.getElementById(id).getAttribute('aria-expanded') === 'true'",
        arg=f"rs-history-toggle-{seeded.aid}",
    )
    await history.wait_for(state="visible")
    assert await history.get_by_text("cmd-browser-1").is_visible()

    await page.keyboard.press("Space")
    await page.wait_for_function(
        "(id) => document.getElementById(id).getAttribute('aria-expanded') === 'false'",
        arg=f"rs-history-toggle-{seeded.aid}",
    )
    await history.wait_for(state="hidden")
    assert await page.evaluate("document.activeElement.id") == f"rs-history-toggle-{seeded.aid}"


async def test_an_open_history_and_its_focus_survive_a_poll(
    open_page: OpenPage, seeded: Seeded
) -> None:
    """The latest run is still open, so the table re-renders every 2 s."""
    page = await open_page(f"/dashboard/info-items/{seeded.item_id}")
    toggle_id = f"rs-history-toggle-{seeded.aid}"
    await page.locator(f"#{toggle_id}").focus()
    await page.keyboard.press("Enter")
    await page.wait_for_function(
        "(id) => document.getElementById(id).getAttribute('aria-expanded') === 'true'",
        arg=toggle_id,
    )
    # Mark the elements this render owns: a tick replaces them.
    await page.evaluate("(id) => document.getElementById(id).dataset.before = '1'", toggle_id)

    await page.wait_for_function(
        "(id) => { const t = document.getElementById(id); return t && !t.dataset.before; }",
        arg=toggle_id,
        timeout=6_000,
    )
    await page.wait_for_function(
        "(id) => document.getElementById(id).getAttribute('aria-expanded') === 'true'",
        arg=toggle_id,
    )

    assert await page.locator(f"#rs-history-{seeded.aid}").is_visible()
    assert await page.evaluate("document.activeElement.id") == toggle_id


async def test_escape_in_a_path_fields_group_restores_it_and_focuses_edit(
    open_page: OpenPage, seeded: Seeded
) -> None:
    page = await open_page(f"/dashboard/info-items/{seeded.item_id}")
    await htmx_bound(page, f"#rf-group-{seeded.aid}")
    # The read-only path line is a flex row: "Path" and the path must not
    # become two flex items, which drops the space between them.
    readout = page.locator(f"#rf-group-{seeded.aid} .field-row__readout")
    assert (await readout.inner_text()).startswith("Path organizations/wslcb/")

    await page.locator(f"#rf-edit-{seeded.aid}").click()
    field = page.locator(f"#rf-group-{seeded.aid} form input[type=text]").first
    await page.wait_for_function("() => document.activeElement.tagName === 'INPUT'")
    assert await field.input_value() == "WSLCB"
    await page.keyboard.type(" changed")

    await page.keyboard.press("Escape")

    await page.wait_for_function(
        "(id) => document.activeElement.id === id", arg=f"rf-edit-{seeded.aid}"
    )
    assert await field.input_value() == "WSLCB"
    assert not await page.locator(f"#rf-form-{seeded.aid}").is_visible()


@pytest.mark.parametrize("width", [PHONE, NARROW])
async def test_the_add_flow_and_an_open_history_fit_a_phone(
    open_page: OpenPage, seeded: Seeded, width: int
) -> None:
    page = await open_page(f"/dashboard/info-items/{seeded.item_id}", width=width)

    await page.locator(f"#rs-history-toggle-{seeded.aid}").click()
    await page.locator(f"#rs-history-{seeded.aid}").wait_for(state="visible")
    assert await _overflow(page) == 0

    await page.locator("#ii-add-destination").click()
    await page.wait_for_function("() => document.activeElement.id === 'ii-add-spec'")
    # htmx binds the select's hx-get in a settle task after the swap that
    # focused it (#606): a change before then goes nowhere.
    await page.wait_for_function(
        """() => { const d = document.getElementById('ii-add-spec')['htmx-internal-data'];
                   return d && d.firstInitCompleted; }"""
    )
    await page.locator("#ii-add-spec").select_option(seeded.free_spec_id)
    await htmx_bound(page, "#ii-rep-spec-picker")

    assign = page.locator("#rf-add-form").get_by_role("button", name="Assign Second Layout")
    box = await assign.bounding_box()
    assert box is not None and box["x"] + box["width"] <= width
    assert await page.locator("#rf-add-path").is_visible()
    assert await _overflow(page) == 0
