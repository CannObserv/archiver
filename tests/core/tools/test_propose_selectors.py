"""Unit tests for src/core/tools/propose_selectors.py: the fetch leg's refusals (#473)."""

import httpx
import pytest
from co_core.effects.fetch import FetchResult

from src.core.tools import propose_selectors as propose_module
from src.core.tools.preview_extraction import preview_extraction
from src.core.tools.propose_selectors import propose_selectors
from src.core.tools.target_fetch import TargetHttpError, TargetUnreachableError

HTML = b"<html><body><h1 class='page-title'>Active Licenses</h1></body></html>"


def _stub_fetcher(
    content: bytes = HTML,
    *,
    status_code: int = 200,
    headers: dict[str, str] | None = None,
    raise_exc: Exception | None = None,
):
    class _Stub:
        async def execute(self, effect) -> FetchResult:
            if raise_exc is not None:
                raise raise_exc
            return FetchResult(
                content=content,
                status_code=status_code,
                headers={"content-type": "text/html"} | (headers or {}),
                duration_ms=5,
                fetcher_used="http",
            )

    return _Stub()


@pytest.fixture
def parse_calls(monkeypatch) -> list[bytes]:
    """Spy on the parse: a refused fetch must never be read for selectors."""
    calls: list[bytes] = []
    original = propose_module.BeautifulSoup

    def _spy(markup, *args, **kwargs):
        calls.append(markup)
        return original(markup, *args, **kwargs)

    monkeypatch.setattr(propose_module, "BeautifulSoup", _spy)
    return calls


@pytest.mark.asyncio
async def test_a_2xx_page_yields_candidates(parse_calls):
    candidates = await propose_selectors(_stub_fetcher(), "https://example.com", "Active Licenses")
    assert candidates[0].selector == "h1.page-title"
    assert parse_calls == [HTML]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "exc", [httpx.ConnectError("nope"), httpx.TimeoutException("slow")], ids=["connect", "timeout"]
)
async def test_a_transport_error_raises_target_unreachable(exc, parse_calls):
    with pytest.raises(TargetUnreachableError):
        await propose_selectors(_stub_fetcher(raise_exc=exc), "https://example.com", "x")
    assert parse_calls == []


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "headers", "challenge"),
    [
        (403, {"cf-mitigated": "challenge"}, True),
        (403, {}, False),
        (404, {}, False),
        (503, {}, False),
        (304, {}, False),
    ],
    ids=["403-challenge", "403", "404", "503", "304"],
)
async def test_a_non_2xx_raises_target_http_error_and_is_never_parsed(
    status_code, headers, challenge, parse_calls
):
    with pytest.raises(TargetHttpError) as exc_info:
        await propose_selectors(
            _stub_fetcher(b"<p>Just a moment...</p>", status_code=status_code, headers=headers),
            "https://example.com",
            "Just a moment",
        )
    assert exc_info.value.status_code == status_code
    assert exc_info.value.challenge is challenge
    assert parse_calls == []


@pytest.mark.asyncio
async def test_an_empty_description_never_fetches():
    """Unchanged: no description, no fetch, no refusal."""
    assert await propose_selectors(_stub_fetcher(raise_exc=AssertionError()), "u", "") == []


# --- #2: per media type, each candidate checked by preview_extraction ---------------------

URL = "https://example.com/source"


def _minimal_pdf(text: str) -> bytes:
    """A one-page PDF whose only text is ``text``, in Helvetica; pypdf reads it back."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R "
        b"/Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n" % len(stream) + stream + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


HTML_PAGE = b"""<html><head><title>Board Agenda</title>
<script>var banner = 'Board Agenda';</script></head><body>
<header><h1 class="site">Board Agenda</h1></header>
<nav><a href="/agenda">Board Agenda</a></nav>
<main><div id="9lives"><p class="a:b">Board Agenda for May 2027</p></div>
<span class="x">Board <b>Agenda</b> archive</span></main>
<noscript>Board Agenda</noscript><footer>Board Agenda</footer></body></html>"""

RSS_FEED = (
    b'<?xml version="1.0"?><rss version="2.0" xmlns:dc="http://purl.org/dc/elements/1.1/">'
    b"<channel><title>Rulemaking</title><link>https://example.com/</link>"
    b"<item><guid>r-1</guid><title>Notice of hearing on WAC 314-55</title>"
    b"<dc:creator>Rules Coordinator</dc:creator></item>"
    b"<item><guid>r-2</guid><title>Adopted rule WAC 314-12</title></item>"
    b"</channel></rss>"
)

ATOM_FEED = (
    b'<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom">'
    b"<title>Board updates</title><id>urn:feed</id><updated>2027-01-01T00:00:00Z</updated>"
    b"<entry><title>Special meeting announced</title><id>urn:e1</id>"
    b"<updated>2027-01-01T00:00:00Z</updated><summary>Agenda posted</summary></entry>"
    b"<entry><title>Minutes approved</title><id>urn:e2</id>"
    b"<updated>2027-01-02T00:00:00Z</updated></entry></feed>"
)

# Shaped like WSL's GetPrefiledLegislation (#612): a default namespace on a SOAP-style
# array, never an Atom or RSS root. Synthetic: stored bodies live in content.blobs.
WSL_SHAPED = (
    b'<?xml version="1.0" encoding="utf-8"?>'
    b'<ArrayOfLegislationInfo xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
    b'xmlns="http://WSLWebServices.leg.wa.gov/">'
    b"<LegislationInfo><Biennium>2027-28</Biennium><BillId>HB 1001</BillId>"
    b"<BillNumber>1001</BillNumber><ShortDescription>Concerning cannabis retail licenses"
    b"</ShortDescription></LegislationInfo>"
    b"<LegislationInfo><Biennium>2027-28</Biennium><BillId>SB 5002</BillId>"
    b"<BillNumber>5002</BillNumber><ShortDescription>Concerning hemp</ShortDescription>"
    b"</LegislationInfo></ArrayOfLegislationInfo>"
)

XML_WITH_IDS = (
    b'<?xml version="1.0"?><registry><record id="r-17">Acme Farms LLC</record>'
    b'<record id="deadbeef1234">Acme Farms annex</record></registry>'
)

JSON_API = (
    b'{"meta": {"source": "WSLCB  rules\\n desk"}, "count": 31455,'
    b' "items": [{"title": "Rule making notice", "id": 1, "open": true},'
    b' {"title": "Hearing on rule 314-55", "id": 2}],'
    b' "it\'s": {"note": "a quoted key: hearing room B"}}'
)


async def _assert_preview_finds(candidate, content: bytes, content_type: str, description: str):
    """The oracle: the candidate, paired with its algorithm, previews the description."""
    extraction = {"algorithm": candidate.algorithm}
    if candidate.algorithm != "full_page":
        extraction["selector"] = candidate.selector
    result = await preview_extraction(
        _stub_fetcher(content, headers={"content-type": content_type}),
        URL,
        {"schema_version": 1, "extraction": extraction, "fingerprint": {}},
    )
    texts = [c.text.lower() for c in result.chunks]
    assert any(description.lower() in t for t in texts), (candidate, texts)


async def _propose(content: bytes, content_type: str, description: str, top_k: int = 25):
    return await propose_selectors(
        _stub_fetcher(content, headers={"content-type": content_type}),
        URL,
        description,
        top_k=top_k,
    )


class TestHtml:
    """HTML gives css, the ranking as before, on the DOM the extractor keeps."""

    @pytest.mark.asyncio
    async def test_every_candidate_is_css_and_previews_the_description(self):
        candidates = await _propose(HTML_PAGE, "text/html; charset=utf-8", "Board Agenda")
        assert candidates
        for c in candidates:
            assert c.algorithm == "css"
            await _assert_preview_finds(c, HTML_PAGE, "text/html", "Board Agenda")

    @pytest.mark.asyncio
    async def test_boilerplate_the_extractor_strips_is_never_proposed(self):
        """HtmlExtractor drops header/nav/footer/script/noscript before selecting."""
        selectors = {c.selector for c in await _propose(HTML_PAGE, "text/html", "Board Agenda")}
        assert not selectors & {"script", "noscript", "footer", "h1.site", "a"}

    @pytest.mark.asyncio
    async def test_an_id_or_class_that_is_not_a_css_identifier_is_escaped(self):
        html = (
            b"<html><body><p class='a:b'>Board Agenda</p>"
            b"<div id='9lives'>Board Agenda here</div></body></html>"
        )
        candidates = await _propose(html, "text/html", "Board Agenda")
        assert {c.selector for c in candidates} == {r"p.a\:b", r"#\39 lives"}
        for c in candidates:
            await _assert_preview_finds(c, html, "text/html", "Board Agenda")

    @pytest.mark.asyncio
    async def test_json_served_as_text_plain_goes_to_html_as_preview_does(self):
        candidates = await _propose(JSON_API, "text/plain", "Hearing on rule")
        assert candidates
        assert {c.algorithm for c in candidates} == {"css"}


class TestXml:
    """XML, RSS and Atom give xpath; co-core has no namespace map, so local-name()."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("body", "content_type", "description", "expected"),
        [
            (
                RSS_FEED,
                "application/rss+xml",
                "hearing on WAC",
                "/*[local-name()='rss']/*[local-name()='channel']"
                "/*[local-name()='item']/*[local-name()='title']",
            ),
            (
                RSS_FEED,
                "application/rss+xml",
                "rules coordinator",
                "/*[local-name()='rss']/*[local-name()='channel']"
                "/*[local-name()='item']/*[local-name()='creator']",
            ),
            (
                ATOM_FEED,
                "application/atom+xml",
                "special meeting",
                "/*[local-name()='feed']/*[local-name()='entry']/*[local-name()='title']",
            ),
            (
                WSL_SHAPED,
                "text/xml; charset=utf-8",
                "cannabis retail",
                "/*[local-name()='ArrayOfLegislationInfo']/*[local-name()='LegislationInfo']"
                "/*[local-name()='ShortDescription']",
            ),
        ],
        ids=["rss", "rss-dc-namespace", "atom-default-namespace", "wsl-shaped"],
    )
    async def test_the_tightest_element_gets_a_local_name_path(
        self, body, content_type, description, expected
    ):
        candidates = await _propose(body, content_type, description)
        assert [c.selector for c in candidates] == [expected]
        assert candidates[0].algorithm == "xpath"
        await _assert_preview_finds(candidates[0], body, content_type, description)

    @pytest.mark.asyncio
    async def test_a_stable_id_attribute_addresses_the_element(self):
        candidates = await _propose(XML_WITH_IDS, "application/xml", "Acme Farms")
        selectors = [c.selector for c in candidates]
        # The hashed id is no address: that record falls back to its path, ranked lower.
        assert selectors == [
            "//*[local-name()='record'][@id='r-17']",
            "/*[local-name()='registry']/*[local-name()='record']",
        ]
        assert candidates[0].stability_score > candidates[1].stability_score
        for c in candidates:
            await _assert_preview_finds(c, XML_WITH_IDS, "application/xml", "Acme Farms")

    @pytest.mark.asyncio
    async def test_a_malformed_body_proposes_nothing(self):
        assert await _propose(b"<feed><entry>Agenda", "application/atom+xml", "Agenda") == []


class TestJson:
    """JSON gives jsonpath: the leaf's normalized path, and [*] for an indexed one."""

    @pytest.mark.asyncio
    async def test_an_indexed_leaf_gives_its_wildcard_path_ranked_above_its_exact_path(self):
        candidates = await _propose(JSON_API, "application/json", "hearing on rule")
        assert [c.selector for c in candidates] == [
            "$['items'][*]['title']",
            "$['items'][1]['title']",
        ]
        assert {c.algorithm for c in candidates} == {"jsonpath"}
        assert candidates[0].sample_text == "Hearing on rule 314-55"
        for c in candidates:
            await _assert_preview_finds(c, JSON_API, "application/json", "hearing on rule")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("description", "expected"),
        [
            ("wslcb rules desk", "$['meta']['source']"),  # whitespace-normalized, as chunked
            ("31455", "$['count']"),  # an integer leaf
            ("hearing room", "$['it\\'s']['note']"),  # an escaped member name
        ],
        ids=["string", "integer", "quoted-key"],
    )
    async def test_an_unindexed_leaf_gives_one_path(self, description, expected):
        candidates = await _propose(JSON_API, "application/ld+json", description)
        assert [c.selector for c in candidates] == [expected]
        await _assert_preview_finds(candidates[0], JSON_API, "application/ld+json", description)

    @pytest.mark.asyncio
    async def test_a_boolean_or_a_key_is_never_matched(self):
        assert await _propose(JSON_API, "application/json", "true") == []
        assert await _propose(JSON_API, "application/json", "items") == []

    @pytest.mark.asyncio
    async def test_a_malformed_body_proposes_nothing(self):
        assert await _propose(b'{"items": [', "application/json", "items") == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("constant", [b"NaN", b"Infinity", b"-Infinity", b"1e400"])
    async def test_a_body_json_extractor_refuses_proposes_nothing(self, constant):
        """co-core refuses NaN, Infinity and an out-of-range float: nothing would preview (CR 4)."""
        body = b'{"title": "hearing on rule", "n": ' + constant + b"}"
        assert await _propose(body, "application/json", "hearing") == []

    @pytest.mark.asyncio
    async def test_nesting_deeper_than_the_recursion_limit_proposes_nothing_and_never_500s(self):
        """json.loads takes 1400 levels; a recursive walk raised (CR 1). co-core evaluates
        a jsonpath recursively too, so a path that deep would not preview: none is proposed."""
        depth = 1400
        body = b'{"a":' * depth + b'"needle"' + b"}" * depth
        assert await _propose(body, "application/json", "needle") == []

    @pytest.mark.asyncio
    async def test_a_leaf_at_the_depth_cap_is_proposed_and_previews(self):
        depth = 256
        body = b'{"a":' * depth + b'"needle"' + b"}" * depth
        (c,) = await _propose(body, "application/json", "needle")
        assert c.selector == "$" + "['a']" * depth
        await _assert_preview_finds(c, body, "application/json", "needle")


class TestFullPageOnly:
    """PDF, CSV and XLSX take full_page only: the one candidate is the hint."""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("body", "content_type"),
        [
            (_minimal_pdf("Notice of Hearing on rule 314-55"), "application/pdf"),
            (b"notice,rule\nNotice of Hearing on rule,314-55\n", "text/csv"),
        ],
        ids=["pdf", "csv"],
    )
    async def test_a_match_gives_one_full_page_candidate(self, body, content_type):
        candidates = await _propose(body, content_type, "hearing on rule")
        assert len(candidates) == 1
        (c,) = candidates
        assert (c.algorithm, c.selector, c.stability_score) == ("full_page", "", 1.0)
        assert "hearing on rule" in c.sample_text.lower()
        await _assert_preview_finds(c, body, content_type, "hearing on rule")

    @pytest.mark.asyncio
    async def test_no_match_gives_no_candidate(self):
        pdf = _minimal_pdf("Notice of Hearing on rule 314-55")
        assert await _propose(pdf, "application/pdf", "board agenda") == []

    @pytest.mark.asyncio
    async def test_the_sample_is_a_window_on_the_match_in_a_long_page(self):
        body = b"notice\n" + b"preamble " * 100 + b"Notice of Hearing on rule 314-55\n"
        (c,) = await _propose(body, "text/csv", "hearing on rule")
        assert "hearing on rule" in c.sample_text.lower()
        assert len(c.sample_text) <= 200


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("body", "content_type", "description"),
    [
        (
            b"<html><body><p class='n'>Agenda one</p><p class='n'>Agenda two</p></body></html>",
            "text/html",
            "agenda",
        ),
        (
            ATOM_FEED.replace(b"Minutes approved", b"Special meeting moved"),
            "application/atom+xml",
            "special meeting",
        ),
    ],
    ids=["css", "xpath"],
)
async def test_a_selector_matched_twice_is_proposed_once(body, content_type, description):
    """Every like-placed element gives the same selector: one candidate, its best score."""
    selectors = [c.selector for c in await _propose(body, content_type, description)]
    assert len(selectors) == len(set(selectors)) == 1


@pytest.mark.asyncio
async def test_tied_candidates_keep_document_order():
    """As before the dedupe: a tie ranks the earlier element first (CR 2)."""
    html = b"<html><body><p>agenda one</p><span>agenda two</span></body></html>"
    selectors = [c.selector for c in await _propose(html, "text/html", "agenda")]
    assert selectors == ["p", "span"]
