from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.retrieval_out import RetrievalOut
from ...types import Response


def _get_kwargs(
    info_item_id: str,
    retrieval_id: str,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/v1/info-items/{info_item_id}/retrievals/{retrieval_id}".format(
            info_item_id=quote(str(info_item_id), safe=""),
            retrieval_id=quote(str(retrieval_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | RetrievalOut | None:
    if response.status_code == 200:
        response_200 = RetrievalOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | RetrievalOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    info_item_id: str,
    retrieval_id: str,
    *,
    client: AuthenticatedClient,
) -> Response[EnvelopeResponse | RetrievalOut]:
    """Get Retrieval

     Read one of an InfoItem's retrievals.

    **404** when there is no such retrieval, or it is another item's.

    Args:
        info_item_id (str):
        retrieval_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | RetrievalOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        retrieval_id=retrieval_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    info_item_id: str,
    retrieval_id: str,
    *,
    client: AuthenticatedClient,
) -> EnvelopeResponse | RetrievalOut | None:
    """Get Retrieval

     Read one of an InfoItem's retrievals.

    **404** when there is no such retrieval, or it is another item's.

    Args:
        info_item_id (str):
        retrieval_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | RetrievalOut
    """

    return sync_detailed(
        info_item_id=info_item_id,
        retrieval_id=retrieval_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    info_item_id: str,
    retrieval_id: str,
    *,
    client: AuthenticatedClient,
) -> Response[EnvelopeResponse | RetrievalOut]:
    """Get Retrieval

     Read one of an InfoItem's retrievals.

    **404** when there is no such retrieval, or it is another item's.

    Args:
        info_item_id (str):
        retrieval_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | RetrievalOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        retrieval_id=retrieval_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    info_item_id: str,
    retrieval_id: str,
    *,
    client: AuthenticatedClient,
) -> EnvelopeResponse | RetrievalOut | None:
    """Get Retrieval

     Read one of an InfoItem's retrievals.

    **404** when there is no such retrieval, or it is another item's.

    Args:
        info_item_id (str):
        retrieval_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | RetrievalOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            retrieval_id=retrieval_id,
            client=client,
        )
    ).parsed
