"""Fetch a URL and return rendered body + headers for SourceSpec authoring.

HTTP only, via co-core's ``AsyncFetchDriver`` (the ``FetchContent`` effect).
Archiver has no browser, so ``render=True`` raises NotImplementedError (the
route's 501). A source in ``browser`` render mode (archiver#379) is rendered by
Replicator on Watcher's fetches, never here. The old "#3" reference was
watcher#3, re-sited as replicator#63, not archiver#3 (the MCP server).
"""

from dataclasses import dataclass

from co_core_aio.fetch import AsyncFetchDriver

from src.core.tools.target_fetch import fetch_target

# Body payloads larger than this cap get truncated in the response. The
# extractor still sees the full bytes server-side; the truncation only bounds
# the JSON returned to the caller.
MAX_BODY_BYTES = 5 * 1024 * 1024  # 5 MiB

#: The 501's message: plainly, Archiver can't preview a browser fetch.
FETCH_RENDER_UNSUPPORTED = (
    "Archiver has no browser: fetch-and-render fetches over HTTP only. A browser-mode "
    "source's rendered DOM is fetched by Replicator, never previewed here (archiver#379)"
)


@dataclass(frozen=True)
class FetchAndRenderResult:
    """Materialised fetch outcome for the route's response_model."""

    url: str
    status_code: int
    headers: dict[str, str]
    body: str
    body_bytes_total: int
    truncated: bool
    screenshot_url: str | None


async def fetch_and_render(
    driver: AsyncFetchDriver,
    url: str,
    *,
    render: bool = False,
) -> FetchAndRenderResult:
    """Fetch ``url`` and return body + headers for downstream authoring tools.

    ``render=True`` is unsupported (Archiver has no browser) and raises
    ``NotImplementedError``. Body bytes are truncated
    in the response when they exceed ``MAX_BODY_BYTES``. A non-2xx is returned
    with its ``status_code``, not refused.

    Raises:
        TargetUnreachableError: on a transport error (#561), via ``fetch_target``.
    """
    if render:
        raise NotImplementedError(FETCH_RENDER_UNSUPPORTED)

    result = await fetch_target(driver, url)
    total_bytes = len(result.content)
    truncated = total_bytes > MAX_BODY_BYTES
    payload = result.content[:MAX_BODY_BYTES] if truncated else result.content
    body_str = payload.decode("utf-8", errors="replace")

    return FetchAndRenderResult(
        url=url,
        status_code=result.status_code,
        headers=result.headers,
        body=body_str,
        body_bytes_total=total_bytes,
        truncated=truncated,
        screenshot_url=None,
    )
