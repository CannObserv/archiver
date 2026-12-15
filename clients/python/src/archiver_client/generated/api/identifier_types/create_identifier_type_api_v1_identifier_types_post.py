from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.identifier_type_create import IdentifierTypeCreate
from ...models.identifier_type_out import IdentifierTypeOut
from ...types import Response


def _get_kwargs(
    *,
    body: IdentifierTypeCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/identifier-types",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | IdentifierTypeOut | None:
    if response.status_code == 201:
        response_201 = IdentifierTypeOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | IdentifierTypeOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: IdentifierTypeCreate,
) -> Response[EnvelopeResponse | IdentifierTypeOut]:
    """Create Identifier Type

     Add an identifier type to the catalog.

    - **201**: added; its identifiers can be written at once.
    - **409**: the slug is taken (``data.slug``).
    - **422**: a malformed slug, or a ``value_pattern`` that does not compile
      (path ``/value_pattern``).

    Args:
        body (IdentifierTypeCreate): Request body for ``POST /identifier-types`` (admin).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | IdentifierTypeOut]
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
    body: IdentifierTypeCreate,
) -> EnvelopeResponse | IdentifierTypeOut | None:
    """Create Identifier Type

     Add an identifier type to the catalog.

    - **201**: added; its identifiers can be written at once.
    - **409**: the slug is taken (``data.slug``).
    - **422**: a malformed slug, or a ``value_pattern`` that does not compile
      (path ``/value_pattern``).

    Args:
        body (IdentifierTypeCreate): Request body for ``POST /identifier-types`` (admin).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | IdentifierTypeOut
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: IdentifierTypeCreate,
) -> Response[EnvelopeResponse | IdentifierTypeOut]:
    """Create Identifier Type

     Add an identifier type to the catalog.

    - **201**: added; its identifiers can be written at once.
    - **409**: the slug is taken (``data.slug``).
    - **422**: a malformed slug, or a ``value_pattern`` that does not compile
      (path ``/value_pattern``).

    Args:
        body (IdentifierTypeCreate): Request body for ``POST /identifier-types`` (admin).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | IdentifierTypeOut]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: IdentifierTypeCreate,
) -> EnvelopeResponse | IdentifierTypeOut | None:
    """Create Identifier Type

     Add an identifier type to the catalog.

    - **201**: added; its identifiers can be written at once.
    - **409**: the slug is taken (``data.slug``).
    - **422**: a malformed slug, or a ``value_pattern`` that does not compile
      (path ``/value_pattern``).

    Args:
        body (IdentifierTypeCreate): Request body for ``POST /identifier-types`` (admin).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | IdentifierTypeOut
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
