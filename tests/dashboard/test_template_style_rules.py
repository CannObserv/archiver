"""Structural tripwires for the styling rules docs/STYLE.md states in prose.

A rule that lives only in a doc is one an unrelated commit can undo without
anything noticing — which is exactly how the inline margin this guard forbids
reached `domains/detail.html` in the first place (archiver#176).
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

_TEMPLATES = Path(__file__).resolve().parents[2] / "src" / "dashboard" / "templates"

# Components whose own class owns their outer spacing. An inline margin on one
# of these is either a no-op that collapses against the neighbour's margin, or a
# sign the neighbour is missing one and the fix belongs in the stylesheet.
_SPACING_OWNING_CLASSES = ("section-heading", "pagination")


def _tag_pattern(css_class: str) -> re.Pattern[str]:
    """Opening tag carrying ``css_class``, non-greedy to the first `>`.

    Non-greedy so one match is one tag rather than a run of them, and the class
    is matched inside the attribute value so `pagination` does not also catch a
    hypothetical `pagination__btn`.
    """
    return re.compile(rf"<[a-zA-Z][^>]*\bclass=\"[^\"]*\b{css_class}\b[^\"]*\"[^>]*>")


_SECTION_HEADING_TAG = _tag_pattern("section-heading")


def _template_files() -> list[Path]:
    return sorted(_TEMPLATES.rglob("*.html"))


def test_templates_exist() -> None:
    """Non-vacuity: a guard that walks nothing passes forever."""
    files = _template_files()
    assert len(files) > 20, f"expected the dashboard template tree, found {len(files)}"
    for css_class in _SPACING_OWNING_CLASSES:
        pattern = _tag_pattern(css_class)
        assert any(pattern.search(f.read_text()) for f in files), (
            f"no .{css_class} found — the guard below would be vacuous"
        )


@pytest.mark.parametrize("css_class", _SPACING_OWNING_CLASSES)
def test_no_inline_margin_on_spacing_owning_class(css_class: str) -> None:
    """These classes own their spacing; templates must not override it inline.

    Spacing above a `.section-heading` or a `.pagination` comes from the
    preceding element's bottom margin — `.entity-card`, and since archiver#182
    the `.table-scroll` wrapping every `.data-table` rather than the table
    itself — or from the class itself. An inline `margin-top` is therefore
    either a no-op that collapses against the neighbour's margin, or a sign the
    neighbour is missing one and the fix belongs in the stylesheet. Both cases
    are real: the `.section-heading` override removed in archiver#176 was the
    former, and the `.data-table` rule added in the same issue was the latter.
    See docs/STYLE.md § Data display.
    """
    pattern = _tag_pattern(css_class)
    offenders = []
    for path in _template_files():
        for tag in pattern.findall(path.read_text()):
            if re.search(r"style=\"[^\"]*margin", tag):
                offenders.append(f"{path.relative_to(_TEMPLATES)} :: {tag}")

    assert not offenders, f"inline margin on .{css_class}:\n  " + "\n  ".join(offenders)


_HEADER_WITH_SECTION_HEADING = re.compile(
    r"class=\"[^\"]*\bentity-section__header\b[^\"]*\"[^>]*>\s*"
    r"<h[1-6][^>]*\bclass=\"[^\"]*\bsection-heading\b"
)


def test_no_section_heading_inside_an_entity_section_header() -> None:
    """The two are alternatives, never nested (docs/STYLE.md, archiver#271).

    `.section-heading` draws its own rule under a bare heading; the flex
    `.entity-section__header` draws one under the whole header row. Nested, every
    section showed two rules, and the heading's own bottom margin sat it off the
    row's centre line beside the action. In the header, the title is
    `.entity-section__title`.
    """
    offenders = [
        str(path.relative_to(_TEMPLATES))
        for path in _template_files()
        if _HEADER_WITH_SECTION_HEADING.search(path.read_text())
    ]
    assert not offenders, "section-heading inside entity-section__header:\n  " + "\n  ".join(
        offenders
    )


# ---------------------------------------------------------------------------
# The Watcher panel's layout contract (archiver#181)
#
# Two things about this panel are load-bearing and invisible in the markup, so
# an unrelated commit can undo either without a template diff showing it.
# ---------------------------------------------------------------------------

_CSS = Path(__file__).resolve().parents[2] / "src" / "dashboard" / "static" / "dashboard.css"


def _media_blocks(css: str) -> list[str]:
    r"""Every ``@media`` block's body, brace-matched.

    A regex cannot do this: `@media[^{]*\{` stops at the first brace, so it only
    ever sees the block's *first* rule. The likeliest way a viewport breakpoint
    comes back is somebody adding a selector to an existing block, which is
    exactly the case that pattern misses (CR round 3, finding 14).
    """
    blocks = []
    for start in (m.end() for m in re.finditer(r"@media[^{]*\{", css)):
        depth, i = 1, start
        while i < len(css) and depth:
            depth += (css[i] == "{") - (css[i] == "}")
            i += 1
        blocks.append(css[start : i - 1])
    return blocks


def _rule(selector: str, css: str) -> str:
    """The declaration block for ``selector``, or "" when it has no rule.

    Anchored at a line start so `.detail-row` does not also match
    `.watch-panel__header + .detail-row`.
    """
    match = re.search(
        rf"^{re.escape(selector)}\s*\{{(.*?)\}}",
        css,
        re.M | re.S,
    )
    return match.group(1) if match else ""


def test_the_header_is_in_flow_and_wraps_with_no_gutter_on_the_rows() -> None:
    """Two header controls since archiver#485, so the header is a row of its own.

    Out of flow (#181) it cost no vertical space, but only through a
    ``padding-right`` gutter on every row sized for one button. Pause plus
    Check now needed about twice that, turning the authored grid 1-up early and
    starving a phone-width panel. In flow, right-aligned and wrapping, the
    rows get the panel's full width back - so no gutter rule may survive.
    """
    css = _CSS.read_text()
    header = _rule(".watch-panel__header", css)

    assert "position: absolute" not in header
    # Nothing in the panel is positioned now, so neither is the panel (CR 5).
    assert "position" not in _rule(".watch-panel", css)
    assert "flex-wrap: wrap" in header
    assert "justify-content: flex-end" in header
    assert not _rule(".watch-panel__header ~ .detail-row", css)
    assert not _rule(".watch-panel__header + .detail-row", css)


def test_the_detail_row_wraps_on_its_container_not_the_viewport() -> None:
    """3 -> 2 -> 1 columns driven by the space the row actually has.

    The first attempt used viewport media queries, which cannot see the fixed
    sidebar: at a 1000px viewport the content column is ~555px, so a row keyed
    to `min-width: 900px` still laid out three columns and overflowed. `auto-fit`
    reads the container instead, so the sidebar is accounted for by construction.
    """
    css = _CSS.read_text()
    base = _rule(".detail-row", css)

    assert "grid-template-columns" in base
    assert "auto-fit" in base, "column count must follow the container, not the viewport"
    # `min(100%, …)` keeps the track from exceeding a container narrower than the
    # floor itself, which is what turns the last step into a clean single column
    # instead of an overflow.
    assert "min(100%," in base
    # The floor is a custom property so a screen with longer or terser values can
    # retune it without editing the shared rule (CR round 3, finding 16).
    assert "var(--detail-row-min" in base

    offenders = [b for b in _media_blocks(css) if re.search(r"(^|[,{}\s])\.detail-row\b", b)]
    assert not offenders, (
        "a viewport media query on .detail-row reintroduces the sidebar blind spot"
    )


def test_the_content_column_can_shrink_below_its_contents() -> None:
    """The defect behind the clipped topbar and the page-wide scrollbar.

    `.main-content` is a flex item, and a flex item defaults to
    `min-width: auto` - it will not shrink below its content's min-content
    width. A `.data-table` has a large one, so the table's width became the
    page's width: the fixed topbar (sized to the viewport) then ended
    mid-content and the whole document scrolled sideways.
    """
    css = _CSS.read_text()
    main = _rule(".main-content", css)

    assert "min-width: 0" in main, "a flex item that cannot shrink widens the page"
    assert "overflow-x" in main, "something still has to contain a table wider than the column"


# ---------------------------------------------------------------------------
# Every data table scrolls in its own box (archiver#182)
#
# `.data-table` has a large min-content width and will not shrink below it. Left
# unwrapped it pushed the width outward until something contained it - which,
# before archiver#181, was nothing, so the table's width became the page's. #181
# stopped that at `.main-content`, but a column-wide scroll takes every sibling
# with it. The table is the thing that overflows, so the table is what scrolls.
# ---------------------------------------------------------------------------

_DATA_TABLE_TAG = re.compile(r"<table[^>]*\bclass=\"[^\"]*\bdata-table\b[^\"]*\"[^>]*>")
_SCROLL_TAG = re.compile(r"<div[^>]*\bclass=\"[^\"]*\btable-scroll\b[^\"]*\"[^>]*>")
_SCROLL_OPEN = re.compile(_SCROLL_TAG.pattern + r"\s*$", re.S)


def _data_table_sites() -> list[tuple[Path, str]]:
    """(path, text-before-the-tag) for every `.data-table` in the template tree."""
    sites = []
    for path in _template_files():
        text = path.read_text()
        for match in _DATA_TABLE_TAG.finditer(text):
            sites.append((path, text[: match.start()]))
    return sites


def test_data_tables_exist() -> None:
    """Non-vacuity: a guard that walks nothing passes forever."""
    assert len(_data_table_sites()) > 10


def test_every_data_table_sits_in_a_scroll_container() -> None:
    """The wrapper must open immediately before the table, nothing between.

    Checked positionally rather than by counting, because a file with two tables
    and one wrapper would satisfy a count while leaving one table unwrapped.
    """
    offenders = [
        str(path.relative_to(_TEMPLATES))
        for path, before in _data_table_sites()
        if not _SCROLL_OPEN.search(before)
    ]
    assert not offenders, "`.data-table` outside a `.table-scroll`:\n  " + "\n  ".join(offenders)


def test_the_scroll_container_is_reachable_by_keyboard() -> None:
    """A scrollable region that only a mouse can scroll fails WCAG 2.1.1.

    Browsers give keyboard scrolling to a scroll container only when it can take
    focus, so the wrapper carries `tabindex="0"`; focusable *and* unnamed is its
    own defect, so it carries a role and a label too. Static rather than applied
    by script: without JS the tab stop is a harmless extra, while without the
    tab stop the content is unreachable.
    """
    required = ('tabindex="0"', 'role="region"', "aria-label")
    seen, unreachable = 0, []
    for path in _template_files():
        for tag in _SCROLL_TAG.findall(path.read_text()):
            seen += 1
            if any(bit not in tag for bit in required):
                unreachable.append(f"{path.relative_to(_TEMPLATES)} :: {tag[:80]}")
    assert not unreachable, "scroll container not keyboard-reachable:\n  " + "\n  ".join(
        unreachable
    )
    # Non-vacuity: deleting every wrapper must not turn this into a pass.
    assert seen > 10, f"expected a wrapper per data table, found {seen}"


def test_the_scroll_container_actually_scrolls() -> None:
    """The class the templates lean on has to carry the overflow."""
    assert "overflow-x" in _rule(".table-scroll", _CSS.read_text())


def test_the_wrapper_owns_the_spacing_below_a_table() -> None:
    """A BFC traps its child's bottom margin, so the wrapper must carry it.

    `overflow-x: auto` makes `.table-scroll` a block formatting context, and per
    CSS 2.1 10.6.3 the last child's bottom margin then cannot collapse out of
    it. Leaving the margin on `.data-table` meant it sat *inside* the wrapper and
    the following element's `margin-top` added to it instead of collapsing with
    it - the gap under every paginated table doubled (CR round 4, finding 17).
    The wrapper is the block-level box in flow now, so the wrapper owns the
    margin and collapses the way the table used to.
    """
    css = _CSS.read_text()

    assert "margin-bottom" in _rule(".table-scroll", css), (
        "the wrapper must own the gap below it, or the table's is trapped inside"
    )
    assert "margin-bottom" not in _rule(".data-table", css), (
        "a margin here is trapped by the wrapper's BFC and stacks with the next "
        "element's instead of collapsing against it"
    )

    # Inline margins are trapped the same way, and beat the stylesheet.
    offenders = []
    for path, before in _data_table_sites():
        tag = _DATA_TABLE_TAG.search(path.read_text()[len(before) :])
        if tag and re.search(r"style=\"[^\"]*margin-bottom", tag.group(0)):
            offenders.append(str(path.relative_to(_TEMPLATES)))
    assert not offenders, "inline margin-bottom trapped inside a scroll wrapper:\n  " + "\n  ".join(
        offenders
    )


# ---------------------------------------------------------------------------
# The entity-card header's content column can shrink (archiver#185)
#
# The same class of defect as `.main-content` above, one level down: a flex item
# defaults to `min-width: auto` and will not go below its content's min-content
# width. The header had one child until #185 gave it an action slot, so nothing
# competed for the width and the floor never showed. It does now - and the
# InfoSource title is a URL in `<code>`, whose min-content width is the whole
# URL.
# ---------------------------------------------------------------------------


def test_the_header_content_column_can_shrink_below_its_contents() -> None:
    """Otherwise a long title pushes the action slot out of the card.

    Both halves are load-bearing: `min-width: 0` lets the flex item shrink, and
    a wrap opportunity inside the title lets its content follow. Without the
    second the box narrows and the URL simply overflows it.
    """
    css = _CSS.read_text()

    assert "min-width: 0" in _rule(".entity-card__header > :first-child", css), (
        "the title column must shrink, or the action slot beside it is pushed out"
    )
    title = _rule(".entity-card__title", css)
    assert "overflow-wrap: anywhere" in title, (
        "a URL has no soft wrap opportunity; without one the narrowed box overflows"
    )


_SETS_COLOUR = re.compile(r"(?:^|[;\s])color\s*:")
_APPROVED_LINK_HOVER = "a:where(:not(.badge)):hover"


def _all_rules(css: str) -> list[tuple[str, str]]:
    """Every innermost ``selectors { declarations }`` pair, ``@media`` bodies included.

    ``[^{}]`` cannot span a brace, so an at-rule's own ``{`` ends its prelude and
    the rules inside it match on their own.
    """
    css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
    return [(m.group(1).strip(), m.group(2)) for m in re.finditer(r"([^{}]+)\{([^{}]*)\}", css)]


def _split_selectors(selectors: str) -> list[str]:
    """A selector list split on its top-level commas - not those inside ``:where(...)``."""
    parts, depth, current = [], 0, ""
    for ch in selectors:
        depth += (ch == "(") - (ch == ")")
        if ch == "," and depth == 0:
            parts.append(current)
            current = ""
        else:
            current += ch
    return [" ".join(p.split()) for p in [*parts, current] if p.strip()]


def _generic_link_hover_colours(css: str) -> list[str]:
    """Selectors that recolour a hovered anchor without naming a class of their own.

    Only the subject compound matters (``.main-content a:hover`` targets every
    link in it). One with a class qualifier - ``.topbar__brand``, say - is that
    component's own hover; ``.badge`` does not count as one, since recolouring a
    badge is exactly the bug.
    """
    found = []
    for selectors, declarations in _all_rules(css):
        if not _SETS_COLOUR.search(declarations):
            continue
        for selector in _split_selectors(selectors):
            subject = re.split(r"\s*[\s>+~]\s*", selector)[-1]
            top_level = re.sub(r"\([^()]*\)", "", subject)
            if not re.match(r"a(?![\w-])", top_level) or ":hover" not in top_level:
                continue
            classes = set(re.findall(r"\.([\w-]+)", top_level)) - {"badge"}
            if not classes:
                found.append(selector)
    return found


def test_a_badge_link_keeps_its_variant_colour_on_hover() -> None:
    """The one generic link-hover colour skips badges; a badge link underlines.

    A bare ``a:hover`` (0,1,1) outranks ``.badge--danger`` (0,1,0): a red
    "dead-lettered" badge turned brand purple under the pointer. Since archiver#271
    links both bus badges in every state, the hover colour skips every badge link
    and an underline is their affordance. Scanned across every rule and selector
    list, so ``a:hover, a:active {...}`` or ``.main-content a:hover`` cannot bring
    the recolour back unseen.
    """
    css = _CSS.read_text()
    assert _generic_link_hover_colours(css) == [_APPROVED_LINK_HOVER]
    assert "underline" in _rule("a.badge:hover", css)


def test_the_global_link_hover_stays_at_element_specificity() -> None:
    """``:where()`` keeps the global link hover at (0,1,1), as a bare ``a:hover`` was.

    ``a:not(.badge):hover`` - the first cut - is (0,2,1). It beat every class-level
    hover written to beat (0,1,1): the topbar brand turned brand-dark on the
    brand-coloured bar (about 1.3:1, the name all but gone) and the sidebar links
    lost their hover colour. The scan above admits only the ``:where()`` spelling;
    this pins the two hovers it exists to protect.
    """
    css = _CSS.read_text()
    for selector in (".topbar__brand:hover", ".sidebar__link:hover"):
        assert _SETS_COLOUR.search(_rule(selector, css)), f"{selector} must still set its colour"


def test_the_link_hover_scan_sees_each_way_back_in() -> None:
    """Non-vacuity for the scan: each spelling the earlier tests missed is caught."""
    clean = _CSS.read_text()
    for regression in (
        "a:hover,\na:active { color: red; }",
        "a:is(:not(.badge)):hover { color: red; }",
        ".main-content a:hover { color: red; }",
        "a.badge:hover { color: red; }",
    ):
        assert _generic_link_hover_colours(clean + "\n" + regression) != [_APPROVED_LINK_HOVER], (
            regression
        )
    assert _generic_link_hover_colours(clean + "\na:hover { background-color: red; }") == [
        _APPROVED_LINK_HOVER
    ], "background-color is not color"


# ---------------------------------------------------------------------------
# Register step 2 stacks, and a long selector chip wraps (archiver#484)
#
# Step 2 was a `1fr 1fr` grid. A `1fr` track's minimum is its min-content
# width, and `.btn` is `white-space: nowrap`, so the longest chip set the
# suggestions column's width and pushed the spec editor off the page.
# ---------------------------------------------------------------------------

_REGISTER = _TEMPLATES / "register" / "index.html"
_SUGGESTIONS = _TEMPLATES / "register" / "_spec_suggestions.html"


def _step_two(html: str) -> str:
    """Step 2's markup: from its comment to step 3's."""
    start = html.index("{# --- Step 2: Selector --- #}")
    return html[start : html.index("{# --- Step 3", start)]


def test_register_step_two_stacks_suggestions_over_the_editor() -> None:
    step = _step_two(_REGISTER.read_text())

    assert "grid-template-columns" not in step, "side by side lets a chip widen the page"
    assert re.search(r"<div[^>]*\bclass=\"[^\"]*\bstack\b", step), "the blocks stack"
    order = [
        'id="spec-suggestions-panel"',
        'id="reg-source-specs"',
        "Preview extraction →",
        'id="preview-result"',
        "← Back",
    ]
    positions = [step.index(marker) for marker in order]
    assert positions == sorted(positions), "help → suggestions → editor → preview → Back/Next"


def test_a_stack_is_a_single_column_with_a_gap() -> None:
    rule = _rule(".stack", _CSS.read_text())

    assert "display: flex" in rule
    assert "flex-direction: column" in rule
    assert "gap: var(--space-" in rule


def test_a_selector_chip_label_wraps_and_its_count_stays_whole() -> None:
    chip = _SUGGESTIONS.read_text()
    assert re.search(r"<button[^>]*\bclass=\"[^\"]*\bselector-chip\b", chip)
    assert 'class="selector-chip__label"' in chip
    assert re.search(r"class=\"[^\"]*\bselector-chip__count\b", chip)

    css = _CSS.read_text()
    button = _rule(".selector-chip", css)
    assert "max-width: 100%" in button, "a chip is never wider than its strip"
    label = _rule(".selector-chip__label", css)
    assert "white-space: normal" in label
    # `anywhere`, not `break-word`: only `anywhere` lowers the min-content size,
    # which is what lets the chip narrow (see `.entity-section__title`).
    assert "overflow-wrap: anywhere" in label
    assert "min-width: 0" in label
    count = _rule(".selector-chip__count", css)
    assert "white-space: nowrap" in count
    assert "flex-shrink: 0" in count, "the ×N badge stays visible"


def test_the_chip_fix_leaves_btn_alone() -> None:
    """#484: no change to `.btn` for the dashboard's other buttons."""
    assert "white-space: nowrap" in _rule(".btn", _CSS.read_text())


# ---------------------------------------------------------------------------
# `.btn--ghost` is the topbar's alone (archiver#635)
#
# STYLE.md said so in prose for months while 40 page-surface uses accumulated:
# on a page a ghost button has no border or fill, so it reads as plain text.
# ---------------------------------------------------------------------------

_GHOST_TAG = _tag_pattern("btn--ghost")
_TOPBAR = re.compile(r"<header class=\"topbar\".*?</header>", re.S)
_JINJA_COMMENT = re.compile(r"\{#.*?#\}", re.S)
_STATIC = _TEMPLATES.parent / "static"


def _ghost_lines(text: str) -> list[str]:
    """Each line naming `btn--ghost` outside a Jinja comment.

    A bare substring, not `_tag_pattern`: that regex stops at the first `>`, so
    `<button x-show="n > 0" class="btn btn--ghost">` slipped past it (CR 1).
    A substring also sees a class built in a Jinja expression.
    """
    text = _JINJA_COMMENT.sub("", text)
    return [line.strip() for line in text.splitlines() if "btn--ghost" in line]


def test_the_scan_sees_past_a_greater_than_and_not_into_a_comment() -> None:
    """The cases the tag regex missed are caught; a comment is not an offender."""
    assert _ghost_lines('<button x-show="n > 0" class="btn btn--ghost">')
    assert _ghost_lines('<a {% if a > b %}hidden{% endif %} class="btn btn--ghost">')
    assert _ghost_lines("<a class=\"btn {{ 'btn--ghost' if x }}\">")
    assert not _ghost_lines("{# STYLE.md reserves `.btn--ghost` for the topbar #}")


def test_the_topbar_keeps_its_ghost_buttons() -> None:
    """Non-vacuity: the drawer toggle, theme toggle and Sign out are found."""
    topbar = _TOPBAR.search((_TEMPLATES / "base.html").read_text())
    assert topbar, 'no <header class="topbar"> in base.html — the guard below is blind'
    assert len(_GHOST_TAG.findall(topbar.group(0))) == 3


def test_no_ghost_button_on_a_page_surface() -> None:
    """Page actions use `.btn--secondary`; only the brand-coloured topbar is ghost.

    See docs/STYLE.md § Buttons. Scripts are checked too, so a button built in
    JS cannot bring the class back by another route.
    """
    offenders = []
    for path in _template_files():
        text = path.read_text()
        if path.name == "base.html":
            text = _TOPBAR.sub("", text)
        rel = path.relative_to(_TEMPLATES)
        offenders += [f"{rel} :: {line}" for line in _ghost_lines(text)]
    offenders += [
        str(path.relative_to(_STATIC))
        for path in sorted(_STATIC.rglob("*.js"))
        if "vendor" not in path.relative_to(_STATIC).parts and "btn--ghost" in path.read_text()
    ]
    assert not offenders, "btn--ghost off the topbar:\n  " + "\n  ".join(offenders)


def test_a_filter_bar_label_keeps_its_column_without_has() -> None:
    """The column sits on the plain rule; ``:has()`` only opts caption-only labels out.

    A browser without ``:has()`` drops a whole rule that uses it. With the column
    behind ``:has()`` every filter bar lost caption-above-control; inverted, such a
    browser loses only #641's fix and shows the old stacked ``*`` (CR 2).
    """
    css = _CSS.read_text()
    assert "flex-direction: column" in _rule(".filter-card label", css)
    assert "display: block" in _rule(".filter-card label:not(:has(input, select, textarea))", css)
    assert not _rule(".filter-card label:has(input, select, textarea)", css)
