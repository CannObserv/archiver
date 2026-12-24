"""Heuristic selector proposal for SourceSpec authoring, per media type (#2).

The body's media type picks the algorithm, by the rule ``preview_extraction`` and
Processor dispatch on (``resolve_dispatch_essence`` + ``extractor_for_essence``),
so every candidate pairs with an ``extraction.algorithm`` its extractor honours:

- **HTML** gives ``css``, **XML** (RSS and Atom included) ``xpath``, **JSON**
  ``jsonpath``.
- **PDF, CSV and XLSX** take ``full_page`` only. Their one candidate is that hint:
  an empty ``selector``, proposed when the full-page extract contains the
  description.
- **A type with no text** (a Word file, a zip, an image) gives ``[]``: ``raw_bytes``
  is its algorithm, and a digest matches no description (#714).

Each proposer matches the description as a case-insensitive substring of the text
the extractor would give, keeps the tightest match (a shallow child dedupe), and
scores it in [0, 1]. A score ranks the candidates of one body, which all share one
algorithm. It is not comparable across algorithms. No match, or a body its parser
refuses, gives ``[]``: ``preview_extraction`` is the tool that reports a parse failure.

Out of scope here: an ``algorithm`` the caller picks (xpath on HTML), render-then-
replay stability checks, and learned ranking.
"""

import asyncio
import json
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass

from bs4 import BeautifulSoup, Tag
from co_core.pure.extract import (
    extraction_config_from_spec,
    extraction_overrides_for_essence,
    resolve_dispatch_essence,
)
from co_core.pure.extract.dispatch import extractor_for_essence
from co_core.pure.extract.html import BOILERPLATE_TAGS, HtmlExtractor
from co_core.pure.extract.json_ import JsonExtractor
from co_core.pure.extract.xml_feed import XmlExtractor
from co_core_aio.fetch import AsyncFetchDriver
from lxml import etree

from src.core.tools.target_fetch import content_type, fetch_2xx

_VOLATILE_TOKEN = re.compile(
    # Any class beginning with hash- / hash_ — these are typically deploy-scoped.
    r"^hash[-_].+$"
    # Bare hex tokens of 8+ chars (build hashes).
    r"|^[0-9a-f]{8,}$"
    # Digit-only tokens of 6+ chars.
    r"|^[0-9]{6,}$"
    # Embedded 8+-char hex blob anywhere in the class name (CSS-modules, webpack).
    r"|.*[-_][0-9a-f]{8,}.*",
    re.IGNORECASE,
)
_SAMPLE_MAX_LEN = 200
# co-core evaluates a jsonpath recursively, so a path near Python's recursion limit
# (about 990 segments, measured) fails to preview; no real API nests this deep (CR 1).
_JSONPATH_MAX_DEPTH = 256
_FULL_PAGE_SPEC = {"schema_version": 1, "extraction": {"algorithm": "full_page"}, "fingerprint": {}}
# RFC 9535 §2.7: the escapes a normalized path's member name uses inside single quotes.
_JSONPATH_ESCAPES = {"\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}


@dataclass(frozen=True)
class SelectorCandidate:
    """One ranked selector candidate, the algorithm it pairs with, sample text and score."""

    selector: str
    algorithm: str
    sample_text: str
    stability_score: float


def _is_volatile(class_name: str) -> bool:
    """True when ``class_name`` looks generated/hashed.

    Patterns covered: lone hex strings ≥ 8 chars, ``hash-…`` prefixes,
    and digit-only tokens ≥ 6 chars.
    """
    return bool(_VOLATILE_TOKEN.match(class_name))


def _normalize(text: str) -> str:
    """Collapse whitespace to one space and strip, as co-core's chunk text does."""
    return re.sub(r"\s+", " ", text).strip()


def _proximity(description: str, text: str) -> float:
    """``len(description) / len(text)``, clamped to [0, 1]: 1 when the text is the description.

    Ranks a tight match above an ancestor that holds the description plus 10× as much.
    """
    return min(len(description) / max(len(text), 1), 1.0) if text else 0.0


def _clamp(score: float) -> float:
    return max(0.0, min(1.0, score))


# --- HTML: css ---------------------------------------------------------------------------


def _build_selector(tag: Tag) -> str:
    """Build a CSS selector for ``tag``: ``#id`` > ``tag.class`` > ``tag``.

    Stops at the first stable identifier — id wins outright; otherwise the
    first non-volatile class is used; otherwise the bare tag name. Keeps
    selectors short and human-readable for operator review. Each identifier is
    CSS-escaped, so ``a:b`` or an id starting with a digit still compiles.
    """
    escape = tag.css.escape
    if tag.get("id"):
        return f"#{escape(tag['id'])}"
    classes = [c for c in (tag.get("class") or []) if not _is_volatile(c)]
    if classes:
        return f"{escape(tag.name)}.{escape(classes[0])}"
    return escape(tag.name)


def _stability_score(tag: Tag, sample_text: str, description: str) -> float:
    """Compute a css candidate's stability score in [0, 1].

    Components:
    - base: 0.1 for any matching tag
    - id match: +0.4 (tags with ids are usually deliberate landmarks)
    - any non-volatile class: +0.3
    - text length proximity to description: +0.2 (shorter == tighter match)
    - volatility penalty: −0.3 if any class looks generated
    """
    score = 0.1
    classes = tag.get("class") or []
    if tag.get("id"):
        score += 0.4
    if any(not _is_volatile(c) for c in classes):
        score += 0.3
    # Volatility penalty: even if there's a stable class, the tag's overall
    # selector is shakier when *any* class is volatile.
    if any(_is_volatile(c) for c in classes):
        score -= 0.3
    return _clamp(score + 0.2 * _proximity(description, sample_text))


def _propose_css(content: bytes, description: str) -> list[SelectorCandidate]:
    """css candidates from the DOM ``HtmlExtractor`` selects from: boilerplate stripped."""
    soup = BeautifulSoup(content, "lxml")
    # HtmlExtractor decomposes these before any selector runs, so a match inside one
    # (an <h1> in <header>, a <script> string) would preview to nothing.
    for tag in soup.find_all(BOILERPLATE_TAGS):
        tag.decompose()
    needle = description.lower()

    candidates: list[SelectorCandidate] = []
    for tag in soup.find_all(True):
        text = tag.get_text(" ", strip=True)
        if not text or needle not in text.lower():
            continue
        # Skip ancestors whose selected text is dominated by descendants we
        # already considered — we want the tightest containing element.
        # The dedup is intentionally SHALLOW (recursive=False): only direct
        # children are checked. Deeper match paths (e.g. <section><div><h1>)
        # may produce both grandparent + leaf candidates; the text-length-
        # proximity term in _stability_score keeps the leaf ranked higher,
        # and operators verify with preview_extraction before persisting.
        if any(
            child.get_text(" ", strip=True) and needle in child.get_text(" ", strip=True).lower()
            for child in tag.find_all(True, recursive=False)
        ):
            continue
        candidates.append(
            SelectorCandidate(
                selector=_build_selector(tag),
                algorithm="css",
                sample_text=text[:_SAMPLE_MAX_LEN],
                stability_score=_stability_score(tag, text, description),
            )
        )
    return candidates


# --- XML: xpath --------------------------------------------------------------------------


def _xml_text(element: etree._Element) -> str:
    """An element's text as ``XmlExtractor`` chunks an xpath match."""
    return _normalize(" ".join(element.itertext()))


def _xpath_literal(value: str) -> str | None:
    """``value`` as an XPath 1.0 string literal; ``None`` when it holds both quotes."""
    if "'" not in value:
        return f"'{value}'"
    if '"' not in value:
        return f'"{value}"'
    return None


def _local_step(element: etree._Element) -> str:
    """One location step matching ``element`` by local name, whatever its namespace."""
    return f"*[local-name()='{etree.QName(element).localname}']"


def _build_xpath(element: etree._Element) -> tuple[str, bool]:
    """An xpath for ``element`` and whether it is addressed by a stable ``id``.

    ``XmlExtractor`` runs an xpath with no namespace map, so every step matches by
    ``local-name()``: a default namespace (Atom, a SOAP-style array) breaks a bare
    ``//entry``. A stable ``id`` attribute addresses the element anywhere; otherwise
    the absolute path of local names, without positions, so it selects the element
    and its like-placed siblings (every feed item's title), as ``tag.class`` does.
    """
    element_id = element.get("id")
    if element_id and not _is_volatile(element_id):
        literal = _xpath_literal(element_id)
        if literal is not None:
            return f"//{_local_step(element)}[@id={literal}]", True
    steps = [_local_step(el) for el in reversed([element, *element.iterancestors()])]
    return "/" + "/".join(steps), False


def _propose_xpath(content: bytes, description: str) -> list[SelectorCandidate]:
    """xpath candidates for an XML body; a body that won't parse gives none.

    Score components:
    - base: 0.4 for a path of local names (an XML document has no generated
      class names to shake it)
    - stable ``id`` attribute: +0.4
    - text length proximity to description: +0.2
    """
    parser = etree.XMLParser(resolve_entities=False, no_network=True, load_dtd=False)
    try:
        root = etree.fromstring(content, parser=parser)
    except etree.XMLSyntaxError:
        return []
    needle = description.lower()

    candidates: list[SelectorCandidate] = []
    for element in root.iter(tag=etree.Element):
        text = _xml_text(element)
        if not text or needle not in text.lower():
            continue
        # The same shallow dedupe as css: keep the tightest matching element.
        if any(needle in _xml_text(child).lower() for child in element.iterchildren(etree.Element)):
            continue
        selector, by_id = _build_xpath(element)
        score = 0.4 + (0.4 if by_id else 0.0) + 0.2 * _proximity(description, text)
        candidates.append(
            SelectorCandidate(
                selector=selector,
                algorithm="xpath",
                sample_text=text[:_SAMPLE_MAX_LEN],
                stability_score=_clamp(score),
            )
        )
    return candidates


# --- JSON: jsonpath ----------------------------------------------------------------------


def _json_leaves(document: object) -> Iterator[tuple[tuple, str]]:
    """``(path, chunk text)`` for each string or integer leaf, in document order.

    The text is what ``JsonExtractor`` chunks for the node: a string
    whitespace-normalized, an integer its literal. Booleans, nulls, floats and keys
    are never matched. Iterative: ``json.loads`` accepts nesting deeper than
    Python's recursion limit, and so does co-core's extractor (CR 1).
    """
    stack: list[tuple[tuple, object]] = [((), document)]
    while stack:
        path, node = stack.pop()
        if isinstance(node, dict):
            children = [((*path, key), value) for key, value in node.items()]
        elif isinstance(node, list):
            children = [((*path, index), value) for index, value in enumerate(node)]
        else:
            if isinstance(node, str):
                yield path, _normalize(node)
            elif isinstance(node, int) and not isinstance(node, bool):
                yield path, str(node)
            continue
        stack.extend(reversed(children))  # popped first-child-first: document order


def _escape_member(name: str) -> str:
    """A member name escaped for a normalized path's single quotes (RFC 9535 §2.7)."""
    out = []
    for char in name:
        if char in ("'", "\\"):
            out.append("\\" + char)
        elif char in _JSONPATH_ESCAPES:
            out.append(_JSONPATH_ESCAPES[char])
        elif ord(char) < 0x20:
            out.append(f"\\u{ord(char):04x}")
        else:
            out.append(char)
    return "".join(out)


def _jsonpath(path: tuple, *, wildcard: bool = False) -> str:
    """The RFC 9535 normalized path for ``path``; with ``wildcard``, every index ``[*]``."""
    segments = [
        ("[*]" if wildcard else f"[{s}]") if isinstance(s, int) else f"['{_escape_member(s)}']"
        for s in path
    ]
    return "$" + "".join(segments)


def _refuse_constant(name: str) -> float:
    """Refuse ``NaN`` and ``Infinity``, as ``JsonExtractor`` does: RFC 8259 has no spelling."""
    raise ValueError(f"{name} is not JSON")


def _finite_float(literal: str) -> float:
    """A float literal, refused when out of range (``1e400``), as ``JsonExtractor`` does."""
    value = float(literal)
    if not math.isfinite(value):
        raise ValueError(f"{literal} is out of range for a float")
    return value


def _propose_jsonpath(content: bytes, description: str) -> list[SelectorCandidate]:
    """jsonpath candidates for a JSON body; a body that won't parse, or that
    ``JsonExtractor`` refuses (``NaN``, ``Infinity``, an out-of-range float), gives none.

    Each matching leaf gives its exact normalized path (``$['items'][1]['title']``)
    and, when the path holds an array index, its ``[*]`` form too
    (``$['items'][*]['title']``, every item's title, as ``tag.class`` selects every
    like element); ``propose_selectors`` keeps one candidate per selector. A leaf
    deeper than ``_JSONPATH_MAX_DEPTH`` is not proposed: its path would not preview.

    Score components:
    - base: 0.6 for a structural path (no generated names to shake it)
    - positional penalty: −0.15 per array index (a reordered list moves it);
      the ``[*]`` form has none
    - text length proximity to description: +0.2
    """
    try:
        document = json.loads(content, parse_constant=_refuse_constant, parse_float=_finite_float)
    except (ValueError, RecursionError):
        return []
    needle = description.lower()

    candidates: list[SelectorCandidate] = []
    for path, text in _json_leaves(document):
        if not text or needle not in text.lower() or len(path) > _JSONPATH_MAX_DEPTH:
            continue
        proximity = 0.2 * _proximity(description, text)
        indices = sum(isinstance(s, int) for s in path)
        forms = [(_jsonpath(path), 0.6 - 0.15 * indices + proximity)]
        if indices:
            forms.insert(0, (_jsonpath(path, wildcard=True), 0.6 + proximity))
        for selector, score in forms:
            candidates.append(
                SelectorCandidate(
                    selector=selector,
                    algorithm="jsonpath",
                    sample_text=text[:_SAMPLE_MAX_LEN],
                    stability_score=_clamp(score),
                )
            )
    return candidates


# --- PDF, CSV, XLSX: full_page -----------------------------------------------------------


def _window(text: str, start: int) -> str:
    """Up to ``_SAMPLE_MAX_LEN`` chars of ``text`` around ``start``, the match in view."""
    begin = max(0, min(start - _SAMPLE_MAX_LEN // 4, len(text) - _SAMPLE_MAX_LEN))
    return text[begin : begin + _SAMPLE_MAX_LEN]


def _propose_full_page(
    content: bytes, essence: str | None, description: str
) -> list[SelectorCandidate]:
    """One ``full_page`` candidate when the full-page extract contains the description.

    Extracts with the config ``preview_extraction`` builds for a ``full_page`` spec.
    The score is 1.0: a full-page spec has no selector to rot.
    """
    config = extraction_config_from_spec(_FULL_PAGE_SPEC) | extraction_overrides_for_essence(
        essence
    )
    try:
        extraction = extractor_for_essence(essence).extract(content, config=config)
    except ValueError:  # the body won't parse
        return []
    needle = description.lower()
    for chunk in extraction.chunks:
        found = chunk.text.lower().find(needle)
        if found >= 0:
            return [
                SelectorCandidate(
                    selector="",
                    algorithm="full_page",
                    sample_text=_window(chunk.text, found),
                    stability_score=1.0,
                )
            ]
    return []


def _propose(content: bytes, essence: str | None, description: str) -> list[SelectorCandidate]:
    """Dispatch on the extractor the essence gets: the CPU-bound leg, run in a thread."""
    extractor = extractor_for_essence(essence)
    if isinstance(extractor, HtmlExtractor):
        return _propose_css(content, description)
    if isinstance(extractor, XmlExtractor):
        return _propose_xpath(content, description)
    if isinstance(extractor, JsonExtractor):
        return _propose_jsonpath(content, description)
    return _propose_full_page(content, essence, description)


async def propose_selectors(
    driver: AsyncFetchDriver,
    url: str,
    description: str,
    *,
    top_k: int = 5,
) -> list[SelectorCandidate]:
    """Fetch ``url`` and return up to ``top_k`` ranked candidates for its media type.

    Empty match set returns ``[]`` (not an error). Operators always verify the
    chosen candidate via ``preview_extraction``, with its ``algorithm``, before
    persisting a SourceSpec.

    Raises:
        TargetUnreachableError: if the HTTP fetch fails.
        TargetHttpError: if the target answered a non-2xx: selectors proposed from
            an error page or a bot challenge are noise (#473).
    """
    if not description:
        return []
    fetch_result = await fetch_2xx(driver, url)
    essence = resolve_dispatch_essence(content_type(fetch_result.headers), url)
    # A PDF or spreadsheet extract can take seconds; the loop also runs the bus.
    candidates = await asyncio.to_thread(_propose, fetch_result.content, essence, description)
    candidates.sort(key=lambda c: c.stability_score, reverse=True)
    # Like-placed elements (every feed entry's title, every ``p.n``) share a selector:
    # propose it once, at its best score.
    # The sort is stable, so the first seen is the best score and ties stay in document order.
    unique: dict[str, SelectorCandidate] = {}
    for c in candidates:
        unique.setdefault(c.selector, c)
    return list(unique.values())[:top_k]
