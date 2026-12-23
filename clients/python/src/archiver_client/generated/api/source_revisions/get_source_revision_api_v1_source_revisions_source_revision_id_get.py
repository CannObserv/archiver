from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.source_revision_out import SourceRevisionOut
from ...types import Response


def _get_kwargs(
    source_revision_id: str,
) -> dict[str, Any]:

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/v1/source-revisions/{source_revision_id}".format(
            source_revision_id=quote(str(source_revision_id), safe=""),
        ),
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | SourceRevisionOut | None:
    if response.status_code == 200:
        response_200 = SourceRevisionOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | SourceRevisionOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    source_revision_id: str,
    *,
    client: AuthenticatedClient,
) -> Response[EnvelopeResponse | SourceRevisionOut]:
    """Get Source Revision

     Read one SourceRevision, with its kept ``file`` (archiver#714).

    **404** when there is no such SourceRevision.

    Args:
        source_revision_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | SourceRevisionOut]
    """

    kwargs = _get_kwargs(
        source_revision_id=source_revision_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    source_revision_id: str,
    *,
    client: AuthenticatedClient,
) -> EnvelopeResponse | SourceRevisionOut | None:
    """Get Source Revision

     Read one SourceRevision, with its kept ``file`` (archiver#714).

    **404** when there is no such SourceRevision.

    Args:
        source_revision_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | SourceRevisionOut
    """

    return sync_detailed(
        source_revision_id=source_revision_id,
        client=client,
    ).parsed


async def asyncio_detailed(
    source_revision_id: str,
    *,
    client: AuthenticatedClient,
) -> Response[EnvelopeResponse | SourceRevisionOut]:
    """Get Source Revision

     Read one SourceRevision, with its kept ``file`` (archiver#714).

    **404** when there is no such SourceRevision.

    Args:
        source_revision_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | SourceRevisionOut]
    """

    kwargs = _get_kwargs(
        source_revision_id=source_revision_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    source_revision_id: str,
    *,
    client: AuthenticatedClient,
) -> EnvelopeResponse | SourceRevisionOut | None:
    """Get Source Revision

     Read one SourceRevision, with its kept ``file`` (archiver#714).

    **404** when there is no such SourceRevision.

    Args:
        source_revision_id (str):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | SourceRevisionOut
    """

    return (
        await asyncio_detailed(
            source_revision_id=source_revision_id,
            client=client,
        )
    ).parsed
