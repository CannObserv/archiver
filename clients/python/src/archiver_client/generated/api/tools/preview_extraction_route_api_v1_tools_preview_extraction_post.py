from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.preview_extraction_request import PreviewExtractionRequest
from ...models.preview_extraction_result import PreviewExtractionResult
from ...types import Response


def _get_kwargs(
    *,
    body: PreviewExtractionRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/tools/preview-extraction",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | PreviewExtractionResult | None:
    if response.status_code == 200:
        response_200 = PreviewExtractionResult.from_dict(response.json())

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
) -> Response[EnvelopeResponse | PreviewExtractionResult]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: PreviewExtractionRequest,
) -> Response[EnvelopeResponse | PreviewExtractionResult]:
    r"""Preview Extraction Route

     Validate, fetch, extract, and fingerprint with a candidate SourceSpec.

    Composes ``validate_source_spec`` + a 2xx-only fetch + the extractor
    Processor would dispatch for the response's media type (RSS/Atom: one line
    per item) + the canonical-text fingerprint, so an authoring agent can verify
    the spec yields the expected content before persisting.

    **Over HTTP only.** It takes a URL, not a source, and Archiver has no
    browser: for a source whose render mode is ``browser`` (archiver#379) it
    extracts from the HTTP response, which can be an empty shell, so a selector
    that previews here may not match the DOM Replicator renders.

    Returns 422 with the standard error envelope: ``kind=\"schema\"`` when the spec
    fails validation or no extractor honours it on this body (``css`` on XML,
    ``jsonpath`` on HTML, ``css`` or ``xpath`` on JSON, an invalid ``xpath`` or
    ``jsonpath``), ``kind=\"domain\"`` with ``code`` ``target_unreachable`` (the
    fetch failed), ``target_http_error`` (the target answered a non-2xx, e.g. a
    403 bot challenge: nothing is extracted, and ``data`` carries
    ``status_code`` and ``challenge``) or ``extraction_failed`` (the body would
    not parse).

    Args:
        body (PreviewExtractionRequest): Request body for POST /api/v1/tools/preview-extraction.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | PreviewExtractionResult]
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
    body: PreviewExtractionRequest,
) -> EnvelopeResponse | PreviewExtractionResult | None:
    r"""Preview Extraction Route

     Validate, fetch, extract, and fingerprint with a candidate SourceSpec.

    Composes ``validate_source_spec`` + a 2xx-only fetch + the extractor
    Processor would dispatch for the response's media type (RSS/Atom: one line
    per item) + the canonical-text fingerprint, so an authoring agent can verify
    the spec yields the expected content before persisting.

    **Over HTTP only.** It takes a URL, not a source, and Archiver has no
    browser: for a source whose render mode is ``browser`` (archiver#379) it
    extracts from the HTTP response, which can be an empty shell, so a selector
    that previews here may not match the DOM Replicator renders.

    Returns 422 with the standard error envelope: ``kind=\"schema\"`` when the spec
    fails validation or no extractor honours it on this body (``css`` on XML,
    ``jsonpath`` on HTML, ``css`` or ``xpath`` on JSON, an invalid ``xpath`` or
    ``jsonpath``), ``kind=\"domain\"`` with ``code`` ``target_unreachable`` (the
    fetch failed), ``target_http_error`` (the target answered a non-2xx, e.g. a
    403 bot challenge: nothing is extracted, and ``data`` carries
    ``status_code`` and ``challenge``) or ``extraction_failed`` (the body would
    not parse).

    Args:
        body (PreviewExtractionRequest): Request body for POST /api/v1/tools/preview-extraction.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | PreviewExtractionResult
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: PreviewExtractionRequest,
) -> Response[EnvelopeResponse | PreviewExtractionResult]:
    r"""Preview Extraction Route

     Validate, fetch, extract, and fingerprint with a candidate SourceSpec.

    Composes ``validate_source_spec`` + a 2xx-only fetch + the extractor
    Processor would dispatch for the response's media type (RSS/Atom: one line
    per item) + the canonical-text fingerprint, so an authoring agent can verify
    the spec yields the expected content before persisting.

    **Over HTTP only.** It takes a URL, not a source, and Archiver has no
    browser: for a source whose render mode is ``browser`` (archiver#379) it
    extracts from the HTTP response, which can be an empty shell, so a selector
    that previews here may not match the DOM Replicator renders.

    Returns 422 with the standard error envelope: ``kind=\"schema\"`` when the spec
    fails validation or no extractor honours it on this body (``css`` on XML,
    ``jsonpath`` on HTML, ``css`` or ``xpath`` on JSON, an invalid ``xpath`` or
    ``jsonpath``), ``kind=\"domain\"`` with ``code`` ``target_unreachable`` (the
    fetch failed), ``target_http_error`` (the target answered a non-2xx, e.g. a
    403 bot challenge: nothing is extracted, and ``data`` carries
    ``status_code`` and ``challenge``) or ``extraction_failed`` (the body would
    not parse).

    Args:
        body (PreviewExtractionRequest): Request body for POST /api/v1/tools/preview-extraction.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | PreviewExtractionResult]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: PreviewExtractionRequest,
) -> EnvelopeResponse | PreviewExtractionResult | None:
    r"""Preview Extraction Route

     Validate, fetch, extract, and fingerprint with a candidate SourceSpec.

    Composes ``validate_source_spec`` + a 2xx-only fetch + the extractor
    Processor would dispatch for the response's media type (RSS/Atom: one line
    per item) + the canonical-text fingerprint, so an authoring agent can verify
    the spec yields the expected content before persisting.

    **Over HTTP only.** It takes a URL, not a source, and Archiver has no
    browser: for a source whose render mode is ``browser`` (archiver#379) it
    extracts from the HTTP response, which can be an empty shell, so a selector
    that previews here may not match the DOM Replicator renders.

    Returns 422 with the standard error envelope: ``kind=\"schema\"`` when the spec
    fails validation or no extractor honours it on this body (``css`` on XML,
    ``jsonpath`` on HTML, ``css`` or ``xpath`` on JSON, an invalid ``xpath`` or
    ``jsonpath``), ``kind=\"domain\"`` with ``code`` ``target_unreachable`` (the
    fetch failed), ``target_http_error`` (the target answered a non-2xx, e.g. a
    403 bot challenge: nothing is extracted, and ``data`` carries
    ``status_code`` and ``challenge``) or ``extraction_failed`` (the body would
    not parse).

    Args:
        body (PreviewExtractionRequest): Request body for POST /api/v1/tools/preview-extraction.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | PreviewExtractionResult
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
