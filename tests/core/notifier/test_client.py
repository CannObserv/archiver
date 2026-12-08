"""The Notifier adapter (archiver#368, #367): it lists channels and makes one kind of dispatch.

Notifier is ``httpx2_wire`` here, for every test: never the network, never a real
key. The SDK runs on httpx2 since notifier v0.4.0 (#520), which respx can't see,
and its transport failures are httpx2's exceptions: the tests raise those.
The adapter's calls are ``GET /api/v1/channels`` and, since #367,
``POST /api/v1/dispatch`` through ``dispatch_composed`` alone. Everything that
is not the answer asked for (a rejected key, a 5xx, a refused connection, a
body that is not channels) raises ``NotifierUnavailable``, whose text never
carries the key.
"""

import json
import logging

import httpx2
import jinja2
import pytest

from src.core.notifier.client import (
    DISPATCH_TIMEOUT_SECONDS,
    TIMEOUT_SECONDS,
    Channel,
    Dispatched,
    Notifier,
    NotifierUnavailable,
    announce,
)
from src.core.notifier.gate import NotifierConfig

BASE = "http://notifier.test:9001"
KEY = "nk_test-0123456789abcdef"
CHANNELS = f"{BASE}/api/v1/channels"
DISPATCH = f"{BASE}/api/v1/dispatch"
CHANNEL_ID = "01M5APS9R7A0QEDB9522MRA4CT"


def _channel(cid: str, name: str, masked: str, **extra) -> dict:
    return {
        "id": cid,
        "name": name,
        "tenant_id": "01M5APS4GQBN671G050RD82Y44",
        "apprise_url_masked": masked,
        "channel_hint": None,
        "created_at": "2026-10-19T00:00:00Z",
        "updated_at": "2026-10-19T00:00:00Z",
        **extra,
    }


@pytest.fixture
async def notifier():
    client = Notifier(NotifierConfig(base_url=BASE, api_key=KEY, key_source="environment"))
    yield client
    await client.aclose()


async def test_lists_the_tenants_channels_by_name(httpx2_wire, notifier) -> None:
    route = httpx2_wire.route(
        "GET",
        CHANNELS,
        httpx2.Response(
            200,
            json=[
                _channel("01M5APS9R7A0QEDB9522MRA4CV", "dev-sink-failing", "sink://***"),
                _channel("01M5APS9R7A0QEDB9522MRA4CT", "dev-sink", "syslog://***"),
            ],
        ),
    )
    channels = await notifier.list_channels()
    assert channels == [
        Channel(id="01M5APS9R7A0QEDB9522MRA4CT", name="dev-sink", kind="syslog"),
        Channel(id="01M5APS9R7A0QEDB9522MRA4CV", name="dev-sink-failing", kind="sink"),
    ]
    assert route.last.headers["X-API-Key"] == KEY


@pytest.mark.parametrize(
    ("masked", "kind"),
    [("slack://***", "slack"), ("mailgun://***", "mailgun"), ("***", "unknown"), ("", "unknown")],
)
async def test_the_kind_is_the_masked_urls_scheme(httpx2_wire, notifier, masked, kind) -> None:
    httpx2_wire.route("GET", CHANNELS, httpx2.Response(200, json=[_channel("01A", "c", masked)]))
    (channel,) = await notifier.list_channels()
    assert channel.kind == kind


async def test_the_masked_url_itself_is_not_kept(httpx2_wire, notifier) -> None:
    httpx2_wire.route(
        "GET", CHANNELS, httpx2.Response(200, json=[_channel("01A", "c", "slack://T0***")])
    )
    (channel,) = await notifier.list_channels()
    assert "T0" not in repr(channel)


@pytest.mark.parametrize("status", [401, 403])
async def test_a_rejected_key_is_unavailable(httpx2_wire, notifier, status, caplog) -> None:
    httpx2_wire.route("GET", CHANNELS, httpx2.Response(status, json={"detail": "Invalid API key"}))
    with caplog.at_level(logging.DEBUG), pytest.raises(NotifierUnavailable) as excinfo:
        await notifier.list_channels()
    assert str(excinfo.value) == f"Notifier rejected archiver's key (HTTP {status})"
    assert KEY not in caplog.text


async def test_a_server_error_is_one_attempt_then_unavailable(httpx2_wire, notifier) -> None:
    """One attempt: an operator reloads the page. Retrying is the dispatch path's
    concern (archiver#369), not a person waiting on Settings."""
    route = httpx2_wire.route("GET", CHANNELS, httpx2.Response(503))
    with pytest.raises(NotifierUnavailable, match="HTTP 503"):
        await notifier.list_channels()
    assert len(route.calls) == 1


async def test_a_transport_error_is_unavailable_by_type(httpx2_wire, notifier) -> None:
    httpx2_wire.route("GET", CHANNELS, httpx2.ConnectError("refused"))
    with pytest.raises(NotifierUnavailable, match="ConnectError"):
        await notifier.list_channels()


@pytest.mark.parametrize("body", [{"not": "a list"}, [{"id": "only"}], "text"])
async def test_a_body_that_is_not_channels_is_unavailable(httpx2_wire, notifier, body) -> None:
    httpx2_wire.route("GET", CHANNELS, httpx2.Response(200, json=body))
    with pytest.raises(NotifierUnavailable, match="unreadable"):
        await notifier.list_channels()


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx2.Response(200, json={"not": "a list"}), "unreadable channel list (TypeError)"),
        (
            httpx2.Response(200, text="<html>portal</html>"),
            "unreadable channel list (JSONDecodeError)",
        ),
        (httpx2.Response(200), "unreadable channel list (empty body)"),
    ],
)
async def test_an_unreadable_channel_list_names_the_parse_failure_never_the_body(
    httpx2_wire, notifier, response, message
) -> None:
    """notifier v0.5.0 raises ``MalformedResponse`` for these (#611): the adapter
    keeps its own words, and names the parser's exception by type only."""
    httpx2_wire.route("GET", CHANNELS, response)
    with pytest.raises(NotifierUnavailable) as excinfo:
        await notifier.list_channels()
    assert str(excinfo.value) == message
    assert excinfo.value.retryable is True


@pytest.mark.parametrize("body", [b"", b'{"moved": true}'])
async def test_a_redirected_listing_is_unavailable(httpx2_wire, notifier, body) -> None:
    """A 3xx means ``NOTIFIER_URL`` is wrong; the SDK never follows it (#611)."""
    httpx2_wire.route(
        "GET",
        CHANNELS,
        httpx2.Response(302, headers={"location": "https://elsewhere/"}, content=body),
    )
    with pytest.raises(NotifierUnavailable) as excinfo:
        await notifier.list_channels()
    assert str(excinfo.value) == "unexpected HTTP 302"
    assert excinfo.value.retryable is True


async def test_no_message_names_the_key(httpx2_wire, notifier) -> None:
    httpx2_wire.route("GET", CHANNELS, httpx2.Response(401, json={"detail": f"bad key {KEY}"}))
    with pytest.raises(NotifierUnavailable) as excinfo:
        await notifier.list_channels()
    assert KEY not in str(excinfo.value)


async def test_the_client_never_shows_its_key(notifier) -> None:
    assert KEY not in repr(notifier)
    assert notifier.base_url == BASE
    assert notifier.key_source == "environment"


def test_dormant_says_so(caplog) -> None:
    with caplog.at_level(logging.INFO, logger="src.core.notifier.client"):
        announce(None)
    assert "Notifier not configured" in caplog.text


def test_configured_names_the_url_and_the_key_source_never_the_key(caplog) -> None:
    config = NotifierConfig(base_url=BASE, api_key=KEY, key_source="environment")
    with caplog.at_level(logging.INFO, logger="src.core.notifier.client"):
        announce(config)
    assert f"Notifier configured at {BASE} (key: environment)" in caplog.text
    assert KEY not in caplog.text


# --- dispatch_composed (archiver#367, D3) ------------------------------------


def _dispatch_out(status: str = "succeeded", **extra) -> dict:
    return {
        "id": "01M5DISPATCH0000000000000A",
        "tenant_id": "01M5APS4GQBN671G050RD82Y44",
        "template_id": None,
        "idempotency_key": "archiver:test:x:y",
        "metadata": {"test": True},
        "rendered_title": "t",
        "rendered_body": "b",
        "status": status,
        "attempts": [],
        "created_at": "2026-10-30T00:00:00Z",
        **extra,
    }


async def _dispatch(notifier, **overrides) -> Dispatched:
    kwargs = {
        "channel_id": CHANNEL_ID,
        "title": "[Test] title",
        "body": "body",
        "idempotency_key": "archiver:test:x:y",
        "metadata": {"test": True},
    } | overrides
    return await notifier.dispatch_composed(**kwargs)


async def test_composed_text_reaches_notifier_as_variables_never_as_the_template(
    httpx2_wire, notifier
) -> None:
    """D3: Notifier renders both ``*_template`` fields as Jinja, so text holding
    ``{{`` or ``{%`` (a watched page's diff can) must travel as a variable."""
    route = httpx2_wire.route("POST", DISPATCH, httpx2.Response(201, json=_dispatch_out()))
    title = "[Test] {{ x }}"
    body = "a page said {{ x }} and {% if %} and {#"
    await _dispatch(notifier, title=title, body=body)
    sent = json.loads(route.last.content)
    assert sent["title_template"] == "{{ title }}"
    assert sent["body_template"] == "{{ body }}"
    assert sent["variables"] == {"title": title, "body": body}
    assert sent["channel_ids"] == [CHANNEL_ID]
    assert sent["idempotency_key"] == "archiver:test:x:y"
    assert sent["metadata"] == {"test": True}
    assert "template_id" not in sent


async def test_the_variables_render_back_to_the_text_under_notifiers_rules() -> None:
    """Notifier's renderer (notifier 2450bc8 render.py): StrictUndefined, no escaping."""
    env = jinja2.Environment(undefined=jinja2.StrictUndefined, autoescape=False)
    text = "{{ x }} {% if %} <b>&amp;</b>\n\n```diff\n+ y\n```"
    assert env.from_string("{{ body }}").render(body=text) == text


async def test_a_dispatch_returns_its_id_and_status(httpx2_wire, notifier) -> None:
    httpx2_wire.route("POST", DISPATCH, httpx2.Response(201, json=_dispatch_out("failed")))
    assert await _dispatch(notifier) == Dispatched(
        id="01M5DISPATCH0000000000000A", status="failed", reason=None
    )


async def test_a_dispatch_is_one_attempt(httpx2_wire, notifier) -> None:
    route = httpx2_wire.route("POST", DISPATCH, httpx2.Response(503))
    with pytest.raises(NotifierUnavailable, match="HTTP 503"):
        await _dispatch(notifier)
    assert len(route.calls) == 1


@pytest.mark.parametrize(
    ("status", "message"),
    [
        (401, "Notifier rejected archiver's key (HTTP 401)"),
        (404, "Notifier has no such channel in this tenant (HTTP 404)"),
        (422, "Notifier refused the dispatch (HTTP 422)"),
    ],
)
async def test_a_refused_dispatch_says_why(httpx2_wire, notifier, status, message) -> None:
    httpx2_wire.route("POST", DISPATCH, httpx2.Response(status, json={"detail": f"no {KEY}"}))
    with pytest.raises(NotifierUnavailable) as excinfo:
        await _dispatch(notifier)
    assert str(excinfo.value) == message


async def test_a_dispatch_transport_error_is_unavailable_by_type(httpx2_wire, notifier) -> None:
    httpx2_wire.route("POST", DISPATCH, httpx2.ReadTimeout("slow"))
    with pytest.raises(NotifierUnavailable, match="ReadTimeout"):
        await _dispatch(notifier)


@pytest.mark.parametrize(
    ("response", "message"),
    [
        (httpx2.Response(201, json={"not": "a dispatch"}), "unreadable dispatch answer (KeyError)"),
        (
            httpx2.Response(201, text="<html>portal</html>"),
            "unreadable dispatch answer (JSONDecodeError)",
        ),
        (httpx2.Response(201), "unreadable dispatch answer (empty body)"),
        (httpx2.Response(302, headers={"location": "https://elsewhere/"}), "unexpected HTTP 302"),
    ],
)
async def test_an_unusable_dispatch_answer_says_what_came_back(
    httpx2_wire, notifier, response, message
) -> None:
    """notifier v0.5.0 (#611): a 2xx it can't parse is ``MalformedResponse``, a
    3xx a plain ``NotifierError``. The parser's exception goes by type only."""
    httpx2_wire.route("POST", DISPATCH, response)
    with pytest.raises(NotifierUnavailable) as excinfo:
        await _dispatch(notifier)
    assert str(excinfo.value) == message


# --- #369 D4: what the drain may retry, and why a delivery failed ---


@pytest.mark.parametrize(
    ("response", "retryable"),
    [
        (httpx2.Response(503), True),
        (httpx2.Response(500), True),
        (httpx2.Response(429), True),
        (httpx2.Response(401, json={"detail": "x"}), True),
        (httpx2.Response(403, json={"detail": "x"}), True),
        (httpx2.Response(201, json={"not": "a dispatch"}), True),
        # #611: an empty 2xx, and a 3xx with or without a body. A redirect never
        # reached Notifier, so the same key may retry once NOTIFIER_URL is fixed.
        (httpx2.Response(201), True),
        (httpx2.Response(302, headers={"location": "https://elsewhere/"}), True),
        (httpx2.Response(301, json={"moved": True}), True),
        (httpx2.Response(404, json={"detail": "x"}), False),
        (httpx2.Response(422, json={"detail": "x"}), False),
        (httpx2.Response(400, json={"detail": "x"}), False),
        (httpx2.Response(409, json={"detail": "x"}), False),
    ],
)
async def test_a_failure_says_whether_the_same_key_may_retry(
    httpx2_wire, notifier, response, retryable
) -> None:
    """Notifier dedupes on the key, so any answer it may not have recorded retries.
    A refusal of the request itself would refuse it again."""
    httpx2_wire.route("POST", DISPATCH, response)
    with pytest.raises(NotifierUnavailable) as excinfo:
        await _dispatch(notifier)
    assert excinfo.value.retryable is retryable


@pytest.mark.parametrize("error", [httpx2.ReadTimeout("slow"), httpx2.ConnectError("refused")])
async def test_a_transport_failure_is_retryable(httpx2_wire, notifier, error) -> None:
    httpx2_wire.route("POST", DISPATCH, error)
    with pytest.raises(NotifierUnavailable) as excinfo:
        await _dispatch(notifier)
    assert excinfo.value.retryable is True


def test_a_listing_failure_is_retryable_by_default() -> None:
    assert NotifierUnavailable("x").retryable is True


async def test_a_failed_delivery_carries_notifiers_reason(httpx2_wire, notifier) -> None:
    attempt = {
        "attempt": 1,
        "channel_id": CHANNEL_ID,
        "reason": "slack: HTTP 404 channel_not_found",
        "started_at": "2026-10-30T00:00:00Z",
        "status": "failed",
    }
    httpx2_wire.route(
        "POST", DISPATCH, httpx2.Response(201, json=_dispatch_out("failed", attempts=[attempt]))
    )
    dispatched = await _dispatch(notifier)
    assert dispatched.status == "failed"
    assert dispatched.reason == "slack: HTTP 404 channel_not_found"


async def test_a_success_has_no_reason(httpx2_wire, notifier) -> None:
    httpx2_wire.route("POST", DISPATCH, httpx2.Response(201, json=_dispatch_out()))
    assert (await _dispatch(notifier)).reason is None


async def test_dispatch_waits_longer_than_a_listing(httpx2_wire, notifier) -> None:
    """Notifier delivers inline, so a dispatch outlasts the 5 s list timeout (D4)."""
    dispatch = httpx2_wire.route("POST", DISPATCH, httpx2.Response(201, json=_dispatch_out()))
    listing = httpx2_wire.route("GET", f"{BASE}/api/v1/channels", httpx2.Response(200, json=[]))
    await _dispatch(notifier)
    await notifier.list_channels()
    assert dispatch.last.extensions["timeout"]["read"] == DISPATCH_TIMEOUT_SECONDS
    assert listing.last.extensions["timeout"]["read"] == TIMEOUT_SECONDS
    assert DISPATCH_TIMEOUT_SECONDS == 30.0
