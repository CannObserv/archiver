from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.processing_request_create import ProcessingRequestCreate
from ...models.processing_request_out import ProcessingRequestOut
from ...types import Response


def _get_kwargs(
    *,
    body: ProcessingRequestCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/processing-requests",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | ProcessingRequestOut | None:
    if response.status_code == 200:
        response_200 = ProcessingRequestOut.from_dict(response.json())

        return response_200

    if response.status_code == 202:
        response_202 = ProcessingRequestOut.from_dict(response.json())

        return response_202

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
) -> Response[EnvelopeResponse | ProcessingRequestOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: ProcessingRequestCreate,
) -> Response[EnvelopeResponse | ProcessingRequestOut]:
    """Request Processing

     Ask Archiver to run a media processor over recorded inputs (archiver#662).

    - **202**: a new request, ``queued`` or, with a free slot, ``requested``.
    - **200**: a request already answers: one stored under the same spec
      fingerprint (an empty outcome included), one still open, or one failed with
      a verdict: ``extraction_error`` from a Processor that names its build
      (archiver#704). Nothing is written. Any other failure (``attempts_exhausted``,
      a give-up, among them) and a pre-split ``extraction_error`` never answer: a
      repeat issues again.
    - **422** with the refusal's code: ``invalid_inputs``, ``unknown_input``,
      ``invalid_spec``, ``invalid_command``.

    Poll ``GET /processing-requests/{request_id}`` for the outcome.

    Args:
        body (ProcessingRequestCreate): Request body for ``POST /processing-requests``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | ProcessingRequestOut]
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
    body: ProcessingRequestCreate,
) -> EnvelopeResponse | ProcessingRequestOut | None:
    """Request Processing

     Ask Archiver to run a media processor over recorded inputs (archiver#662).

    - **202**: a new request, ``queued`` or, with a free slot, ``requested``.
    - **200**: a request already answers: one stored under the same spec
      fingerprint (an empty outcome included), one still open, or one failed with
      a verdict: ``extraction_error`` from a Processor that names its build
      (archiver#704). Nothing is written. Any other failure (``attempts_exhausted``,
      a give-up, among them) and a pre-split ``extraction_error`` never answer: a
      repeat issues again.
    - **422** with the refusal's code: ``invalid_inputs``, ``unknown_input``,
      ``invalid_spec``, ``invalid_command``.

    Poll ``GET /processing-requests/{request_id}`` for the outcome.

    Args:
        body (ProcessingRequestCreate): Request body for ``POST /processing-requests``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | ProcessingRequestOut
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: ProcessingRequestCreate,
) -> Response[EnvelopeResponse | ProcessingRequestOut]:
    """Request Processing

     Ask Archiver to run a media processor over recorded inputs (archiver#662).

    - **202**: a new request, ``queued`` or, with a free slot, ``requested``.
    - **200**: a request already answers: one stored under the same spec
      fingerprint (an empty outcome included), one still open, or one failed with
      a verdict: ``extraction_error`` from a Processor that names its build
      (archiver#704). Nothing is written. Any other failure (``attempts_exhausted``,
      a give-up, among them) and a pre-split ``extraction_error`` never answer: a
      repeat issues again.
    - **422** with the refusal's code: ``invalid_inputs``, ``unknown_input``,
      ``invalid_spec``, ``invalid_command``.

    Poll ``GET /processing-requests/{request_id}`` for the outcome.

    Args:
        body (ProcessingRequestCreate): Request body for ``POST /processing-requests``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | ProcessingRequestOut]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: ProcessingRequestCreate,
) -> EnvelopeResponse | ProcessingRequestOut | None:
    """Request Processing

     Ask Archiver to run a media processor over recorded inputs (archiver#662).

    - **202**: a new request, ``queued`` or, with a free slot, ``requested``.
    - **200**: a request already answers: one stored under the same spec
      fingerprint (an empty outcome included), one still open, or one failed with
      a verdict: ``extraction_error`` from a Processor that names its build
      (archiver#704). Nothing is written. Any other failure (``attempts_exhausted``,
      a give-up, among them) and a pre-split ``extraction_error`` never answer: a
      repeat issues again.
    - **422** with the refusal's code: ``invalid_inputs``, ``unknown_input``,
      ``invalid_spec``, ``invalid_command``.

    Poll ``GET /processing-requests/{request_id}`` for the outcome.

    Args:
        body (ProcessingRequestCreate): Request body for ``POST /processing-requests``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | ProcessingRequestOut
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
