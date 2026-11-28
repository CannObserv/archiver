from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.fetch_and_render_request import FetchAndRenderRequest
from ...models.fetch_and_render_result import FetchAndRenderResult
from ...types import Response


def _get_kwargs(
    *,
    body: FetchAndRenderRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/tools/fetch-and-render",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | FetchAndRenderResult | None:
    if response.status_code == 200:
        response_200 = FetchAndRenderResult.from_dict(response.json())

        return response_200

    if response.status_code == 400:
        response_400 = EnvelopeResponse.from_dict(response.json())

        return response_400

    if response.status_code == 401:
        response_401 = EnvelopeResponse.from_dict(response.json())

        return response_401

    if response.status_code == 403:
        response_403 = EnvelopeResponse.from_dict(response.json())

        return response_403

    if response.status_code == 404:
        response_404 = EnvelopeResponse.from_dict(response.json())

        return response_404

    if response.status_code == 409:
        response_409 = EnvelopeResponse.from_dict(response.json())

        return response_409

    if response.status_code == 422:
        response_422 = EnvelopeResponse.from_dict(response.json())

        return response_422

    if response.status_code == 500:
        response_500 = EnvelopeResponse.from_dict(response.json())

        return response_500

    if client.raise_on_unexpected_status:
        raise errors.UnexpectedStatus(response.status_code, response.content)
    else:
        return None


def _build_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> Response[EnvelopeResponse | FetchAndRenderResult]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: FetchAndRenderRequest,
) -> Response[EnvelopeResponse | FetchAndRenderResult]:
    r"""Fetch And Render Route

     Fetch a target URL and return its body + headers for downstream tools.

    Use during SourceSpec authoring to inspect what the extractor will see (e.g.
    pipe the body into ``propose_selectors`` or ``preview_extraction``). Body
    payloads larger than 5 MiB are truncated; ``truncated`` flags the case.
    **Over HTTP only.** Archiver has no browser, so ``render=True`` is a 501,
    and on a source whose render mode is ``browser`` (archiver#379) this shows
    the HTTP response, which can be the empty shell the mode exists to avoid.
    A selector authored on that shell may not match the rendered DOM.

    A target that answers, with any status, is a 200: a non-2xx is reported in
    ``status_code``, not refused. A fetch that fails (DNS, a refused connection,
    a timeout, a TLS error that outlasts the retries) returns 422 with the
    standard error envelope, ``kind=\"domain\"`` and ``code`` ``target_unreachable``
    at ``/url``, as ``preview-extraction`` and ``propose-selectors`` do (#561).

    Args:
        body (FetchAndRenderRequest): Request body for POST /api/v1/tools/fetch-and-render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | FetchAndRenderResult]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: FetchAndRenderRequest,
) -> EnvelopeResponse | FetchAndRenderResult | None:
    r"""Fetch And Render Route

     Fetch a target URL and return its body + headers for downstream tools.

    Use during SourceSpec authoring to inspect what the extractor will see (e.g.
    pipe the body into ``propose_selectors`` or ``preview_extraction``). Body
    payloads larger than 5 MiB are truncated; ``truncated`` flags the case.
    **Over HTTP only.** Archiver has no browser, so ``render=True`` is a 501,
    and on a source whose render mode is ``browser`` (archiver#379) this shows
    the HTTP response, which can be the empty shell the mode exists to avoid.
    A selector authored on that shell may not match the rendered DOM.

    A target that answers, with any status, is a 200: a non-2xx is reported in
    ``status_code``, not refused. A fetch that fails (DNS, a refused connection,
    a timeout, a TLS error that outlasts the retries) returns 422 with the
    standard error envelope, ``kind=\"domain\"`` and ``code`` ``target_unreachable``
    at ``/url``, as ``preview-extraction`` and ``propose-selectors`` do (#561).

    Args:
        body (FetchAndRenderRequest): Request body for POST /api/v1/tools/fetch-and-render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | FetchAndRenderResult
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: FetchAndRenderRequest,
) -> Response[EnvelopeResponse | FetchAndRenderResult]:
    r"""Fetch And Render Route

     Fetch a target URL and return its body + headers for downstream tools.

    Use during SourceSpec authoring to inspect what the extractor will see (e.g.
    pipe the body into ``propose_selectors`` or ``preview_extraction``). Body
    payloads larger than 5 MiB are truncated; ``truncated`` flags the case.
    **Over HTTP only.** Archiver has no browser, so ``render=True`` is a 501,
    and on a source whose render mode is ``browser`` (archiver#379) this shows
    the HTTP response, which can be the empty shell the mode exists to avoid.
    A selector authored on that shell may not match the rendered DOM.

    A target that answers, with any status, is a 200: a non-2xx is reported in
    ``status_code``, not refused. A fetch that fails (DNS, a refused connection,
    a timeout, a TLS error that outlasts the retries) returns 422 with the
    standard error envelope, ``kind=\"domain\"`` and ``code`` ``target_unreachable``
    at ``/url``, as ``preview-extraction`` and ``propose-selectors`` do (#561).

    Args:
        body (FetchAndRenderRequest): Request body for POST /api/v1/tools/fetch-and-render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | FetchAndRenderResult]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: FetchAndRenderRequest,
) -> EnvelopeResponse | FetchAndRenderResult | None:
    r"""Fetch And Render Route

     Fetch a target URL and return its body + headers for downstream tools.

    Use during SourceSpec authoring to inspect what the extractor will see (e.g.
    pipe the body into ``propose_selectors`` or ``preview_extraction``). Body
    payloads larger than 5 MiB are truncated; ``truncated`` flags the case.
    **Over HTTP only.** Archiver has no browser, so ``render=True`` is a 501,
    and on a source whose render mode is ``browser`` (archiver#379) this shows
    the HTTP response, which can be the empty shell the mode exists to avoid.
    A selector authored on that shell may not match the rendered DOM.

    A target that answers, with any status, is a 200: a non-2xx is reported in
    ``status_code``, not refused. A fetch that fails (DNS, a refused connection,
    a timeout, a TLS error that outlasts the retries) returns 422 with the
    standard error envelope, ``kind=\"domain\"`` and ``code`` ``target_unreachable``
    at ``/url``, as ``preview-extraction`` and ``propose-selectors`` do (#561).

    Args:
        body (FetchAndRenderRequest): Request body for POST /api/v1/tools/fetch-and-render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | FetchAndRenderResult
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
