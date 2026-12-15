from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.info_item_identifier_in import InfoItemIdentifierIn
from ...models.info_item_identifier_out import InfoItemIdentifierOut
from ...types import Response


def _get_kwargs(
    info_item_id: str,
    *,
    body: InfoItemIdentifierIn,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/info-items/{info_item_id}/identifiers".format(
            info_item_id=quote(str(info_item_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | InfoItemIdentifierOut | None:
    if response.status_code == 200:
        response_200 = InfoItemIdentifierOut.from_dict(response.json())

        return response_200

    if response.status_code == 201:
        response_201 = InfoItemIdentifierOut.from_dict(response.json())

        return response_201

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
) -> Response[EnvelopeResponse | InfoItemIdentifierOut]:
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
    body: InfoItemIdentifierIn,
) -> Response[EnvelopeResponse | InfoItemIdentifierOut]:
    """Add Identifier

     Attach one identifier to an InfoItem (archiver#661).

    - **201**: attached.
    - **200**: the item already holds this exact (type, value); nothing is
      written, so a re-run is harmless.
    - **404**: no such InfoItem.
    - **409** ``identifier_taken``: a one-item type's value another item holds
      (``data.holder_info_item_id``). ``identifier_conflict``: a one-value type,
      and the item holds a different value (``data.existing_value``).
    - **422** ``unknown_identifier_type`` (path ``/type_slug``) or
      ``identifier_value_invalid`` (path ``/value``).

    Announces nothing: identifiers ride no bus stream.

    Args:
        info_item_id (str):
        body (InfoItemIdentifierIn): One (type, value) to attach: in ``POST /info-items`` and
            ``…/identifiers``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoItemIdentifierOut]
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
    body: InfoItemIdentifierIn,
) -> EnvelopeResponse | InfoItemIdentifierOut | None:
    """Add Identifier

     Attach one identifier to an InfoItem (archiver#661).

    - **201**: attached.
    - **200**: the item already holds this exact (type, value); nothing is
      written, so a re-run is harmless.
    - **404**: no such InfoItem.
    - **409** ``identifier_taken``: a one-item type's value another item holds
      (``data.holder_info_item_id``). ``identifier_conflict``: a one-value type,
      and the item holds a different value (``data.existing_value``).
    - **422** ``unknown_identifier_type`` (path ``/type_slug``) or
      ``identifier_value_invalid`` (path ``/value``).

    Announces nothing: identifiers ride no bus stream.

    Args:
        info_item_id (str):
        body (InfoItemIdentifierIn): One (type, value) to attach: in ``POST /info-items`` and
            ``…/identifiers``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoItemIdentifierOut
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
    body: InfoItemIdentifierIn,
) -> Response[EnvelopeResponse | InfoItemIdentifierOut]:
    """Add Identifier

     Attach one identifier to an InfoItem (archiver#661).

    - **201**: attached.
    - **200**: the item already holds this exact (type, value); nothing is
      written, so a re-run is harmless.
    - **404**: no such InfoItem.
    - **409** ``identifier_taken``: a one-item type's value another item holds
      (``data.holder_info_item_id``). ``identifier_conflict``: a one-value type,
      and the item holds a different value (``data.existing_value``).
    - **422** ``unknown_identifier_type`` (path ``/type_slug``) or
      ``identifier_value_invalid`` (path ``/value``).

    Announces nothing: identifiers ride no bus stream.

    Args:
        info_item_id (str):
        body (InfoItemIdentifierIn): One (type, value) to attach: in ``POST /info-items`` and
            ``…/identifiers``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoItemIdentifierOut]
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
    body: InfoItemIdentifierIn,
) -> EnvelopeResponse | InfoItemIdentifierOut | None:
    """Add Identifier

     Attach one identifier to an InfoItem (archiver#661).

    - **201**: attached.
    - **200**: the item already holds this exact (type, value); nothing is
      written, so a re-run is harmless.
    - **404**: no such InfoItem.
    - **409** ``identifier_taken``: a one-item type's value another item holds
      (``data.holder_info_item_id``). ``identifier_conflict``: a one-value type,
      and the item holds a different value (``data.existing_value``).
    - **422** ``unknown_identifier_type`` (path ``/type_slug``) or
      ``identifier_value_invalid`` (path ``/value``).

    Announces nothing: identifiers ride no bus stream.

    Args:
        info_item_id (str):
        body (InfoItemIdentifierIn): One (type, value) to attach: in ``POST /info-items`` and
            ``…/identifiers``.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoItemIdentifierOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            client=client,
            body=body,
        )
    ).parsed
