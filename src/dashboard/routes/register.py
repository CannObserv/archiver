"""Dashboard — Information Item registration flow.

4-step wizard rendered by ``register/index.html``.  All four steps live in one
template; Alpine.js ``registerWizard`` manages client-side step navigation.
The final POST submits all fields atomically in a single transaction:
``get_or_create_domain`` (inside ``create_info_source``) + ``create_info_source``
+ ``InfoItem`` + ``InfoItemSource`` binding are all flushed before a single
``session.commit()``. That commit's announcement is the whole of the hand-off to
Watcher — there is no provisioning call (archiver#142).

Case B (sources at the URL, none bound) reuses one by default (archiver#51):
the operator's ``source_choice`` names it, its specs are saved through
``update_info_source_specs`` in place of ``create_info_source``, and the bind
refuses a source some item took since the check (409). ``source_choice=new``
keeps the create path.

The Organization (archiver#471) is a step-3 type-ahead that opens on the orgs
already linked on the URL's exact host; with exactly one, the url-check
pre-selects it. The submit re-derives everything: it asks Power Map for the
chosen org only after ending its validation reads (#405), then writes create +
bind + link in one transaction. Power Map unavailable or dormant registers the
item unlinked and says so after the 303 (``?org_link=``); an org Power Map lacks,
or one with no name, re-opens step 3 with a 422.

HTMX partials:
  GET  /dashboard/register/url-check     — domain badge + Case A/B/C card
  GET  /dashboard/register/suggest-specs — sortableChips with full-spec values
  POST /dashboard/register/preview       — live extraction preview
"""

from __future__ import annotations

import json
from collections import Counter
from typing import Any

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession
from ulid import ULID

from src.api.deps import get_db_session, get_power_map
from src.core.models import InfoItem, InfoItemSource, InfoSource, SourceRevision
from src.core.models.domain import Domain
from src.core.power_map import OrgSnapshot, PowerMapClient, PowerMapUnavailableError
from src.core.power_map.snapshots import OrgUnnamedError
from src.core.services.registry_announcement import announce_info_item
from src.core.source_spec_schema.families import raw_bytes_order_errors
from src.core.source_spec_schema.validator import ValidationError, validate_source_spec
from src.core.tools.bind_info_source import InfoSourceAlreadyBoundError, bind_info_source
from src.core.tools.create_info_source import (
    InvalidSourceSpecError,
    InvalidUrlError,
    MixedAlgorithmFamilyError,
    create_info_source,
)
from src.core.tools.link_org import (
    OrgNotFoundError,
    PowerMapNotConfiguredError,
    apply_org_link,
    fetch_linkable_org,
)
from src.core.tools.preview_extraction import (
    ExtractionFailedError,
    SourceSpecValidationError,
    preview_extraction,
)
from src.core.tools.target_fetch import TargetHttpError, TargetUnreachableError
from src.core.tools.update_info_source_specs import (
    InvalidSourceSpecError as UpdateInvalidSpecError,
)
from src.core.tools.update_info_source_specs import (
    MixedAlgorithmFamilyError as UpdateMixedFamilyError,
)
from src.core.tools.update_info_source_specs import update_info_source_specs
from src.core.url_canonicalization import canonicalize_url, source_hostname
from src.core.watch_spec_schema.validator import DEFAULT_WATCH_SPEC
from src.dashboard.cadence import (
    CADENCE_LABELS,
    DEFAULT_CADENCE,
    CadenceRefused,
    resolve_cadence,
)
from src.dashboard.deps import get_dashboard_user
from src.dashboard.org_row import OrgOption, domain_org_options
from src.dashboard.specs_field import SpecsFieldError, parse_specs_field
from src.dashboard.templating import dashboard_templates

router = APIRouter(prefix="/dashboard/register")

_templates = dashboard_templates()

# Expose the cadence vocabulary (#50) to every register template render so the
# dropdown options and default are rendered from a single source.
_templates.env.globals["cadence_labels"] = CADENCE_LABELS
_templates.env.globals["default_cadence"] = DEFAULT_CADENCE


# ---------------------------------------------------------------------------
# GET /dashboard/register  (step 1 landing)
# ---------------------------------------------------------------------------


@router.get("", response_class=HTMLResponse)
async def register_step1(
    request: Request,
    user=Depends(get_dashboard_user),
    power_map: PowerMapClient | None = Depends(get_power_map),
) -> HTMLResponse:
    """Step 1: URL input."""
    return _templates.TemplateResponse(
        request,
        "register/index.html",
        {"user": user, "errors": {}, **_org_field(power_map is not None, [])},
    )


# ---------------------------------------------------------------------------
# GET /dashboard/register/url-check  (HTMX partial)
# ---------------------------------------------------------------------------


@router.get("/url-check", response_class=HTMLResponse)
async def url_check(
    request: Request,
    url: str = "",
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
    power_map: PowerMapClient | None = Depends(get_power_map),
) -> HTMLResponse:
    """HTMX partial: domain badge + Case A/B/C card for the given URL.

    With Power Map configured it also carries the host's org suggestions, out of
    band into step 3's type-ahead, and the island's ``org_default``: the one org
    when exactly one is linked on the host, else ``None`` (archiver#471).
    """
    if not url:
        return HTMLResponse("")

    # Try to canonicalize; if it fails return an error partial
    try:
        canonical = canonicalize_url(url)
    except ValueError:
        return _templates.TemplateResponse(
            request,
            "register/_url_check.html",
            {"user": user, "error": "Invalid URL — must include scheme and host.", "url": url},
        )

    check = await _check_url(session, canonical)
    # One reusable source is the default; with several, nothing is chosen for
    # the operator (archiver#51).
    candidates = check["candidates"]
    choice = str(candidates[0]["source"].info_source_id) if len(candidates) == 1 else ""
    card = _card(check, choice)
    options = await _org_options(session, power_map is not None, check["hostname"])
    # Only this response defaults the org. A re-render's island leaves it out:
    # the choice it renders is the operator's, and a cleared default stays so.
    card["island"]["org_default"] = (
        {"pm_org_id": options[0].pm_org_id, "label": options[0].label}
        if len(options) == 1
        else None
    )
    return _templates.TemplateResponse(
        request,
        "register/_url_check.html",
        {
            "user": user,
            **card,
            **_org_field(power_map is not None, options),
            "org_oob": power_map is not None,
        },
    )


async def _org_options(session: AsyncSession, configured: bool, hostname: str) -> list[OrgOption]:
    """The host's org suggestions; none when Power Map is dormant, as nothing could link."""
    if not configured or not hostname:
        return []
    return await domain_org_options(session, [hostname])


def _org_field(configured: bool, options: list[OrgOption]) -> dict[str, Any]:
    """Step 3's Organization field: the shape ``power_map/_org_options.html`` reads."""
    return {"power_map_configured": configured, "org_options": options, "org_status": None}


NEW_SOURCE = "new"


async def _check_url(session: AsyncSession, canonical: str) -> dict[str, Any]:
    """Classify a canonical URL: Case A (a source is bound), B (sources, none bound), new.

    The url-check card's context. Case B also lists each source as a reuse
    candidate (archiver#51): its revision count, a specs summary, and any
    errors the current schema finds in its stored specs (#164).
    """
    hostname = source_hostname(canonical) or ""
    domain_row = (
        await session.execute(select(Domain).where(Domain.name == hostname))
    ).scalar_one_or_none()
    src_rows = list(
        (
            await session.execute(
                select(InfoSource)
                .where(InfoSource.url == canonical)
                .order_by(InfoSource.info_source_id)
            )
        )
        .scalars()
        .all()
    )

    bound_items: list[InfoItem] = []
    candidates: list[dict[str, Any]] = []
    if src_rows:
        source_ids = [s.info_source_id for s in src_rows]
        item_ids = (
            await session.execute(
                select(InfoItemSource.info_item_id).where(
                    InfoItemSource.info_source_id.in_(source_ids),
                    InfoItemSource.deactivated_at.is_(None),
                )
            )
        ).scalars()
        bound_items = list(
            (
                await session.execute(
                    select(InfoItem).where(InfoItem.info_item_id.in_(set(item_ids)))
                )
            )
            .scalars()
            .all()
        )
        if not bound_items:
            counts = dict(
                (
                    await session.execute(
                        select(SourceRevision.info_source_id, func.count())
                        .where(SourceRevision.info_source_id.in_(source_ids))
                        .group_by(SourceRevision.info_source_id)
                    )
                ).all()
            )
            candidates = [_candidate(src, counts.get(src.info_source_id, 0)) for src in src_rows]

    if bound_items:
        case = "A"  # URL registered + bound
    elif src_rows:
        case = "B"  # URL exists but unbound
    else:
        case = "new"

    return {
        "url": canonical,
        "hostname": hostname,
        "domain": domain_row,
        "case": case,
        "bound_items": bound_items,
        "existing_sources": src_rows,
        "candidates": candidates,
        "error": None,
    }


def _card(check: dict[str, Any], choice: str) -> dict[str, Any]:
    """The card's context: *check*, the checked ``source_choice``, and the data island.

    The island carries each candidate's stored specs and revision count, so
    the wizard can pre-fill step 2 and the review without another request.
    """
    island: dict[str, Any] = {
        "hostname": check["hostname"],
        "case": check["case"],
        "domain_known": check["domain"] is not None,
    }
    if check["case"] == "B":
        island["source_choice"] = choice
        island["candidates"] = {
            str(c["source"].info_source_id): {"specs": c["specs_json"], "revisions": c["revisions"]}
            for c in check["candidates"]
        }
    return {**check, "source_choice": choice, "island": island}


def _candidate(src: InfoSource, revisions: int) -> dict[str, Any]:
    specs = list(src.source_specs or [])
    # A stored element may predate validation altogether (#164): report it, don't 500.
    errors: list[str] = []
    for i, spec in enumerate(specs):
        if not isinstance(spec, dict):
            errors.append(f"/source_specs/{i}: not an object")
            continue
        errors += [
            f"/source_specs/{i}{e['path']}: {e['message']}" for e in validate_source_spec(spec)[1]
        ]
    return {
        "source": src,
        "revisions": revisions,
        "summary": _specs_summary(specs),
        "specs_json": json.dumps(specs),
        "spec_errors": errors,
    }


def _specs_summary(specs: list[dict]) -> str:
    """The wizard's ``selectorSummary`` server-side: ``css: #a``, ``full_page``, ``2 specs (…)``."""
    extractions = [(s.get("extraction") or {}) if isinstance(s, dict) else {} for s in specs]
    algos = [e.get("algorithm", "?") for e in extractions]
    if len(specs) != 1:
        return f"{len(specs)} specs ({' + '.join(algos)})"
    selector = extractions[0].get("selector")
    return f"{algos[0]}: {selector}" if selector else algos[0]


# ---------------------------------------------------------------------------
# GET /dashboard/register/suggest-specs  (HTMX partial)
# ---------------------------------------------------------------------------


@router.get("/suggest-specs", response_class=HTMLResponse)
async def suggest_specs(
    request: Request,
    url: str = "",
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
) -> HTMLResponse:
    """HTMX partial: top-5 selector suggestions from same domain as URL."""
    hostname = ""
    if url:
        try:
            canonical = canonicalize_url(url)
            hostname = source_hostname(canonical) or ""
        except ValueError:
            pass

    suggestions: list[dict] = []
    if hostname:
        src_rows = list(
            (
                await session.execute(
                    select(InfoSource).where(
                        InfoSource.domain_name == hostname,
                    )
                )
            )
            .scalars()
            .all()
        )
        # Count (algorithm, selector, ignore_selectors) combos; keep a representative
        # for each. ignore_selectors is in the key so a chip never carries another
        # spec's exclusions (#378). A chip is one spec, except a document's
        # [full_page, raw_bytes]: either half alone is the wrong spec (#714 D1).
        counter: Counter = Counter()
        specs_by_key: dict[tuple, list[dict]] = {}
        for src in src_rows:
            for chip_specs in _chip_specs(src.source_specs or []):
                key = tuple(_spec_key(spec) for spec in chip_specs)
                counter[key] += 1
                specs_by_key.setdefault(
                    key,
                    [
                        {
                            "schema_version": spec.get("schema_version", 1),
                            "extraction": spec.get("extraction", {}),
                            "fingerprint": spec.get("fingerprint", {}),
                        }
                        for spec in chip_specs
                    ],
                )

        for key, freq in counter.most_common(5):
            label = " + ".join(_spec_label(*part) for part in key)
            value = json.dumps(specs_by_key[key])
            suggestions.append({"label": label, "frequency": freq, "value": value})

    return _templates.TemplateResponse(
        request,
        "register/_spec_suggestions.html",
        {"user": user, "suggestions": suggestions, "hostname": hostname},
    )


def _chip_specs(specs: list[dict]) -> list[list[dict]]:
    """A source's specs as chips: one each, or the whole list when it ends in ``raw_bytes``."""
    if specs and specs[-1].get("extraction", {}).get("algorithm") == "raw_bytes":
        return [specs]
    return [[spec] for spec in specs]


def _spec_key(spec: dict) -> tuple[str, str, tuple[str, ...]]:
    ext = spec.get("extraction", {})
    return (
        ext.get("algorithm", ""),
        ext.get("selector", "") or "",
        tuple(ext.get("ignore_selectors") or ()),
    )


def _spec_label(algorithm: str, selector: str, ignore: tuple[str, ...]) -> str:
    label = f"{algorithm}: {selector}" if selector else algorithm
    if ignore:
        # As JSON: a selector may hold spaces or commas, and the chips key on the label.
        label += f", ignoring {json.dumps(list(ignore), ensure_ascii=False)}"
    return label


# ---------------------------------------------------------------------------
# POST /dashboard/register/preview  (HTMX partial)
# ---------------------------------------------------------------------------


@router.post("/preview", response_class=HTMLResponse)
async def preview(
    request: Request,
    url: str = Form(default=""),
    source_specs: str = Form(default=""),
    user=Depends(get_dashboard_user),
) -> HTMLResponse:
    """HTMX partial: attempt preview extraction and return result."""
    fetch_driver = getattr(request.app.state, "fetch_driver", None)
    if fetch_driver is None:
        return HTMLResponse(
            '<p class="text-muted">Preview unavailable — fetch driver not initialised.</p>'
        )

    try:
        canonical = canonicalize_url(url)
    except ValueError:
        return HTMLResponse('<p class="text-muted text-sm">Invalid URL.</p>')

    try:
        specs = json.loads(source_specs)
        if not isinstance(specs, list) or not specs:
            raise ValueError("empty")
        spec = specs[0]
    except (json.JSONDecodeError, ValueError):
        return HTMLResponse('<p class="text-muted text-sm">Invalid source_specs JSON.</p>')

    if fallback_errors := _fallback_errors(specs):
        return _templates.TemplateResponse(
            request,
            "register/_preview_result.html",
            {
                "user": user,
                "errors": [f"{e['path']}: {e['message']}" for e in fallback_errors],
            },
        )

    try:
        result = await preview_extraction(fetch_driver, canonical, spec)
        # The first three with text: empty matches may come before them (#718 CR 3).
        with_text = [c.text[:200] for c in result.chunks if c.text]
        text_preview = "\n".join(with_text[:3])[:500]
        suggested_name = result.page_title[:200]
        # Zero chunks under a selector is a miss, or matches with no text (#733), not an
        # empty page (#356): Processor publishes both as an empty extraction rather than
        # an error (processor#37). An empty css selector is the whole page, so it has
        # nothing to miss (CR 5).
        empty_selection = not result.chunks and bool(spec["extraction"].get("selector"))
        # Only the first spec is previewed, so a file with no text needs to say what
        # raw_bytes does about it, or would do (archiver#714 D1).
        no_text = not result.chunks and spec["extraction"]["algorithm"] == "full_page"

        return _templates.TemplateResponse(
            request,
            "register/_preview_result.html",
            {
                "user": user,
                "text_preview": text_preview,
                "empty_selection": empty_selection,
                "no_text": no_text,
                "raw_bytes_next": no_text and _ends_in_raw_bytes(specs),
                "fingerprint": (result.computed_fingerprint or "")[:24],
                "errors": [],
                "suggested_name": suggested_name,
            },
        )
    except Exception as exc:  # noqa: BLE001
        if isinstance(exc, SourceSpecValidationError):
            errors = [f"{err['path']}: {err['message']}" for err in exc.errors]
        elif isinstance(exc, TargetHttpError):
            errors = [_target_http_error_line(exc, spec)]
        elif isinstance(exc, TargetUnreachableError):
            errors = [f"The target could not be reached ({exc}): nothing to extract."]
        else:
            errors = [str(exc)]
        return _templates.TemplateResponse(
            request,
            "register/_preview_result.html",
            {
                "user": user,
                "text_preview": "",
                "fingerprint": "",
                "errors": errors,
                "challenge": isinstance(exc, TargetHttpError) and exc.challenge,
                # An error never reaches a raw_bytes fallback, as an empty file does (#714).
                "unreadable": isinstance(exc, ExtractionFailedError)
                and spec["extraction"]["algorithm"] == "full_page",
                "suggested_name": "",
            },
        )


def _fallback_errors(specs: list[Any]) -> list[ValidationError]:
    """Why saving would refuse the specs after the first, which the preview never runs.

    Empty when the first is itself invalid: ``preview_extraction`` reports that one.
    A mix of families is still found on save.
    """
    errors = [
        {"path": f"{i}{e['path']}", "message": e["message"]}
        for i, spec in enumerate(specs[1:], start=1)
        for e in validate_source_spec(spec)[1]
    ]
    if not errors and validate_source_spec(specs[0])[0]:
        errors = [{**e, "path": e["path"].lstrip("/")} for e in raw_bytes_order_errors(specs)]
    return [{**e, "path": f"/source_specs/{e['path']}"} for e in errors]


def _ends_in_raw_bytes(specs: list[dict[str, Any]]) -> bool:
    """For a list ``_fallback_errors`` passed, so every spec in it is valid."""
    return specs[-1]["extraction"]["algorithm"] == "raw_bytes"


def _target_http_error_line(exc: TargetHttpError, spec: dict[str, Any]) -> str:
    """One line for a refused fetch (#473): the status, and what went untested.

    With no selector (``full_page``, or an empty one) there is no selector to blame.
    The spec was validated before the fetch, but this runs in the error handler,
    so it reads defensively rather than raise there.
    """
    untested = "selector" if (spec.get("extraction") or {}).get("selector") else "spec"
    return (
        f"The target answered {exc.status_line}: nothing to extract. The {untested} was not tested."
    )


# ---------------------------------------------------------------------------
# POST /dashboard/register  (atomic submit)
# ---------------------------------------------------------------------------


async def _rerender(
    request: Request,
    session: AsyncSession,
    user,
    *,
    status_code: int,
    step: int,
    errors: dict[str, str],
    url: str,
    form: dict[str, str],
    power_map_configured: bool,
) -> HTMLResponse:
    """Re-open the wizard at *step*, every field sticky, the url-check card included.

    htmx fetches the card only on the URL's ``change``, so without the include
    a re-render would drop the Case B choice the operator made (archiver#51).
    The org choice is sticky too, its list rendered in place (archiver#471).
    """
    context: dict[str, Any] = {
        "user": user,
        "errors": errors,
        "url_value": url,
        "source_specs_value": form["source_specs"],
        "name_value": form["name"],
        "description_value": form["description"],
        "cadence_value": form["cadence"],
        "cadence_other_value": form["cadence_other"],
        "watch_active_value": bool(form["watch_active"]),
        "org_value": form["pm_org_id"],
        "org_label_value": form["q"],
        "initial_step": step,
        **_org_field(power_map_configured, []),
    }
    try:
        canonical = canonicalize_url(url)
    except ValueError:
        canonical = None
    if canonical is not None:
        check = await _check_url(session, canonical)
        context |= {**_card(check, form["source_choice"]), "url_checked": True}
        context["org_options"] = await _org_options(
            session, power_map_configured, check["hostname"]
        )
    return _templates.TemplateResponse(
        request, "register/index.html", context, status_code=status_code
    )


@router.post("")
async def register_submit(
    request: Request,
    url: str = Form(default=""),
    source_specs: str = Form(default=""),
    name: str = Form(default=""),
    description: str = Form(default=""),
    cadence: str = Form(default=""),
    cadence_other: str = Form(default=""),
    watch_active: str = Form(default=""),
    source_choice: str = Form(default=""),
    pm_org_id: str = Form(default=""),
    q: str = Form(default=""),
    user=Depends(get_dashboard_user),
    session: AsyncSession = Depends(get_db_session),
    power_map: PowerMapClient | None = Depends(get_power_map),
):
    """Atomic: create (or, in Case B, reuse) the source → create InfoItem → bind → link → 303.

    ``pm_org_id`` is the step-3 choice and ``q`` the type-ahead's text, its
    label, kept only to re-render it.
    """
    form = {
        "source_specs": source_specs,
        "name": name,
        "description": description,
        "cadence": cadence,
        "cadence_other": cadence_other,
        "watch_active": watch_active,
        "source_choice": source_choice,
        "pm_org_id": pm_org_id,
        "q": q,
    }

    async def rerender(status_code: int, step: int, field: str, message: str, at: str = url):
        return await _rerender(
            request,
            session,
            user,
            status_code=status_code,
            step=step,
            errors={field: message},
            url=at,
            form=form,
            power_map_configured=power_map is not None,
        )

    # 1. Validate URL
    try:
        canonical_url = canonicalize_url(url)
    except ValueError as exc:
        return await rerender(422, 1, "url", str(exc))

    # 2. Parse source_specs
    try:
        specs = parse_specs_field(source_specs)
    except SpecsFieldError as exc:
        return await rerender(422, 2, "source_specs", f"Invalid source_specs: {exc}", canonical_url)

    # 3. Validate name, then the cadence (archiver#614): a listed value, or
    # Other… held to the grammar and a one-minute floor. Blank (no field) leaves
    # the column default, "delegate to the consumer's own default".
    if not name.strip():
        return await rerender(422, 3, "name", "Name is required.", canonical_url)
    try:
        interval = resolve_cadence(cadence, cadence_other)
    except CadenceRefused as e:
        return await rerender(422, 3, "cadence", str(e), canonical_url)

    # 4. Case B: which source? The server re-derives the case rather than trust
    # the card the client last saw (archiver#51).
    reuse: InfoSource | None = None
    if source_choice and source_choice != NEW_SOURCE:
        try:
            reuse = await session.get(InfoSource, ULID.from_str(source_choice))
        except ValueError:
            reuse = None
        if reuse is None or reuse.url != canonical_url:
            return await rerender(
                422,
                1,
                "source_choice",
                "The chosen Information Source is not at this URL.",
                canonical_url,
            )
    elif not source_choice and (await _check_url(session, canonical_url))["case"] == "B":
        return await rerender(
            422,
            1,
            "source_choice",
            "Choose an existing Information Source to reuse, or create a new one.",
            canonical_url,
        )

    # 5. The org: asked of Power Map with no transaction open (#405), so the
    # write below never holds a row, or Case B's source lock, across HTTP.
    org: OrgSnapshot | None = None
    org_link_notice = ""
    if pm_org_id.strip():
        await session.commit()
        try:
            org = await fetch_linkable_org(power_map, pm_org_id.strip())
        except PowerMapNotConfiguredError:
            org_link_notice = "not-configured"
        except PowerMapUnavailableError:
            org_link_notice = "unavailable"
        except OrgNotFoundError:
            return await rerender(
                422, 3, "pm_org_id", "Power Map has no such organization.", canonical_url
            )

    # 6. Atomic creation. Cadence and watch state are Archiver's own as of the
    # control-plane cutover (archiver#158): they are written here, *before* the
    # announcement, so the item's very first `info.registry` frame carries the
    # policy the operator actually chose — which, since archiver#142, is the only
    # frame there is. Registration no longer provisions anything over HTTP; the
    # announcement below *is* the registration as far as Watcher is concerned.
    owner_id = user.external_id if hasattr(user, "external_id") else None
    item = InfoItem(
        name=name.strip(),
        description=description.strip() or None,
        owner=owner_id,
        # No interval leaves the column default standing, which spells
        # "delegate to the consumer's own default" — never fabricate a cadence
        # the operator did not pick. An unrecognised one was refused above.
        watch_spec=(
            {"schema_version": 1, "interval": interval} if interval else dict(DEFAULT_WATCH_SPEC)
        ),
        watch_active=bool(watch_active),
    )

    # One savepoint, so any refusal below leaves no source, item, bind or spec
    # edit behind, and the re-render still has the request's loaded rows.
    try:
        async with session.begin_nested():
            if reuse is None:
                src = await create_info_source(session, url=canonical_url, source_specs=specs)
                session.add(item)
                await session.flush()
                # Bind: emits info_item_primary_changed (archiver#390). Both rows
                # were flushed above, so the tool's refusals cannot fire here.
                await bind_info_source(
                    session, info_item_id=item.info_item_id, info_source_id=src.info_source_id
                )
            else:
                # The source is unbound, so its edited specs affect no other
                # item; the bind locks it and refuses one bound since the check
                # (archiver#51).
                await update_info_source_specs(
                    session, info_source_id=reuse.info_source_id, source_specs=specs
                )
                session.add(item)
                await session.flush()
                await bind_info_source(
                    session,
                    info_item_id=item.info_item_id,
                    info_source_id=reuse.info_source_id,
                    require_unbound_source=True,
                )
            if org is not None:
                # A new item has no assignments: no refusal or move can fire.
                # The one refusal left is apply_org_snapshot's (no name).
                await apply_org_link(session, info_item_id=item.info_item_id, org=org)
    except InvalidUrlError as exc:
        return await rerender(422, 1, "url", str(exc))
    except (
        InvalidSourceSpecError,
        MixedAlgorithmFamilyError,
        UpdateInvalidSpecError,
        UpdateMixedFamilyError,
    ) as exc:
        return await rerender(422, 2, "source_specs", str(exc), canonical_url)
    except InfoSourceAlreadyBoundError:
        return await rerender(
            409,
            1,
            "source_choice",
            "That Information Source was bound to another Information Item after the "
            "URL check (listed below). Submit again to create a new source at this URL.",
            canonical_url,
        )
    except OrgUnnamedError:
        return await rerender(
            422, 3, "pm_org_id", "That Power Map organization has no name to use.", canonical_url
        )

    await announce_info_item(session, item.info_item_id)
    await session.commit()
    await session.refresh(item)

    target = f"/dashboard/info-items/{item.info_item_id}"
    if org_link_notice:
        # The detail page turns this into a toast (org_row.ORG_LINK_NOTICES).
        target += f"?org_link={org_link_notice}"
    return RedirectResponse(url=target, status_code=303)
