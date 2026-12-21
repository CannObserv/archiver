from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.media_preservation_create import MediaPreservationCreate
from ...models.media_preservation_out import MediaPreservationOut
from ...types import Response


def _get_kwargs(
    info_item_id: str,
    *,
    body: MediaPreservationCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/info-items/{info_item_id}/media-preservations".format(
            info_item_id=quote(str(info_item_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | MediaPreservationOut | None:
    if response.status_code == 200:
        response_200 = MediaPreservationOut.from_dict(response.json())

        return response_200

    if response.status_code == 202:
        response_202 = MediaPreservationOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | MediaPreservationOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    info_item_id: str,
    *,
    client: AuthenticatedClient,
    body: MediaPreservationCreate,
) -> Response[EnvelopeResponse | MediaPreservationOut]:
    """Request Media Preservation

     Ask Archiver to preserve an InfoItem's media (archiver#662).

    - **202**: a new preservation, ``queued`` or, with a free slot, ``requested``.
    - **200**: an existing preservation already answers: one still open, or one
      stored with every requested output ``stored`` or ``not_applicable``
      (never on ``refresh``). Nothing is written.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``invalid_outputs``, ``kind_required``,
      ``no_source``, ``source_not_bound``, ``domain_suspended`` (the source's host
      is a paused or archived Domain, archiver#697; a covering preservation still
      answers 200), ``no_media_assignment``, ``ambiguous_media_assignment``,
      ``unrenderable``, ``invalid_destination``.

    Poll ``GET …/media-preservations/{preservation_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (MediaPreservationCreate): Request body for ``POST /info-items/{id}/media-
            preservations``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | MediaPreservationOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    info_item_id: str,
    *,
    client: AuthenticatedClient,
    body: MediaPreservationCreate,
) -> EnvelopeResponse | MediaPreservationOut | None:
    """Request Media Preservation

     Ask Archiver to preserve an InfoItem's media (archiver#662).

    - **202**: a new preservation, ``queued`` or, with a free slot, ``requested``.
    - **200**: an existing preservation already answers: one still open, or one
      stored with every requested output ``stored`` or ``not_applicable``
      (never on ``refresh``). Nothing is written.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``invalid_outputs``, ``kind_required``,
      ``no_source``, ``source_not_bound``, ``domain_suspended`` (the source's host
      is a paused or archived Domain, archiver#697; a covering preservation still
      answers 200), ``no_media_assignment``, ``ambiguous_media_assignment``,
      ``unrenderable``, ``invalid_destination``.

    Poll ``GET …/media-preservations/{preservation_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (MediaPreservationCreate): Request body for ``POST /info-items/{id}/media-
            preservations``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | MediaPreservationOut
    """

    return sync_detailed(
        info_item_id=info_item_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    info_item_id: str,
    *,
    client: AuthenticatedClient,
    body: MediaPreservationCreate,
) -> Response[EnvelopeResponse | MediaPreservationOut]:
    """Request Media Preservation

     Ask Archiver to preserve an InfoItem's media (archiver#662).

    - **202**: a new preservation, ``queued`` or, with a free slot, ``requested``.
    - **200**: an existing preservation already answers: one still open, or one
      stored with every requested output ``stored`` or ``not_applicable``
      (never on ``refresh``). Nothing is written.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``invalid_outputs``, ``kind_required``,
      ``no_source``, ``source_not_bound``, ``domain_suspended`` (the source's host
      is a paused or archived Domain, archiver#697; a covering preservation still
      answers 200), ``no_media_assignment``, ``ambiguous_media_assignment``,
      ``unrenderable``, ``invalid_destination``.

    Poll ``GET …/media-preservations/{preservation_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (MediaPreservationCreate): Request body for ``POST /info-items/{id}/media-
            preservations``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | MediaPreservationOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    info_item_id: str,
    *,
    client: AuthenticatedClient,
    body: MediaPreservationCreate,
) -> EnvelopeResponse | MediaPreservationOut | None:
    """Request Media Preservation

     Ask Archiver to preserve an InfoItem's media (archiver#662).

    - **202**: a new preservation, ``queued`` or, with a free slot, ``requested``.
    - **200**: an existing preservation already answers: one still open, or one
      stored with every requested output ``stored`` or ``not_applicable``
      (never on ``refresh``). Nothing is written.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``invalid_outputs``, ``kind_required``,
      ``no_source``, ``source_not_bound``, ``domain_suspended`` (the source's host
      is a paused or archived Domain, archiver#697; a covering preservation still
      answers 200), ``no_media_assignment``, ``ambiguous_media_assignment``,
      ``unrenderable``, ``invalid_destination``.

    Poll ``GET …/media-preservations/{preservation_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (MediaPreservationCreate): Request body for ``POST /info-items/{id}/media-
            preservations``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | MediaPreservationOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            client=client,
            body=body,
        )
    ).parsed
