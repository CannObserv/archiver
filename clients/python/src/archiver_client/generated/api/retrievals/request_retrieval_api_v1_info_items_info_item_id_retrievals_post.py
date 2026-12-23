from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.retrieval_create import RetrievalCreate
from ...models.retrieval_out import RetrievalOut
from ...types import UNSET, Response, Unset


def _get_kwargs(
    info_item_id: str,
    *,
    body: None | RetrievalCreate | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/info-items/{info_item_id}/retrievals".format(
            info_item_id=quote(str(info_item_id), safe=""),
        ),
    }

    if isinstance(body, RetrievalCreate):
        _kwargs["json"] = body.to_dict()
    else:
        _kwargs["json"] = body

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | RetrievalOut | None:
    if response.status_code == 200:
        response_200 = RetrievalOut.from_dict(response.json())

        return response_200

    if response.status_code == 202:
        response_202 = RetrievalOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | RetrievalOut]:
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
    body: None | RetrievalCreate | Unset = UNSET,
) -> Response[EnvelopeResponse | RetrievalOut]:
    """Request Retrieval

     Ask for an InfoItem's active source to be fetched and its file kept (archiver#714).

    Watched or not. The body is optional.

    - **202**: a new retrieval, ``queued`` or, with a free slot, ``requested``.
    - **200**: no fetch is needed. An open retrieval of this source, or one already
      fetched or kept; a source kept before retrievals existed answers ``kept``.
      With ``refresh``, only an open one. The file can be older than the latest
      scheduled check's: ``refresh`` fetches the current one.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``no_source``, ``not_extracted`` (the source has
      no specs), ``item_archived``, ``domain_suspended``. A 200 comes first: a kept
      file answers even where a new fetch would be refused.

    Poll ``GET …/retrievals/{retrieval_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (None | RetrievalCreate | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | RetrievalOut]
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
    body: None | RetrievalCreate | Unset = UNSET,
) -> EnvelopeResponse | RetrievalOut | None:
    """Request Retrieval

     Ask for an InfoItem's active source to be fetched and its file kept (archiver#714).

    Watched or not. The body is optional.

    - **202**: a new retrieval, ``queued`` or, with a free slot, ``requested``.
    - **200**: no fetch is needed. An open retrieval of this source, or one already
      fetched or kept; a source kept before retrievals existed answers ``kept``.
      With ``refresh``, only an open one. The file can be older than the latest
      scheduled check's: ``refresh`` fetches the current one.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``no_source``, ``not_extracted`` (the source has
      no specs), ``item_archived``, ``domain_suspended``. A 200 comes first: a kept
      file answers even where a new fetch would be refused.

    Poll ``GET …/retrievals/{retrieval_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (None | RetrievalCreate | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | RetrievalOut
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
    body: None | RetrievalCreate | Unset = UNSET,
) -> Response[EnvelopeResponse | RetrievalOut]:
    """Request Retrieval

     Ask for an InfoItem's active source to be fetched and its file kept (archiver#714).

    Watched or not. The body is optional.

    - **202**: a new retrieval, ``queued`` or, with a free slot, ``requested``.
    - **200**: no fetch is needed. An open retrieval of this source, or one already
      fetched or kept; a source kept before retrievals existed answers ``kept``.
      With ``refresh``, only an open one. The file can be older than the latest
      scheduled check's: ``refresh`` fetches the current one.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``no_source``, ``not_extracted`` (the source has
      no specs), ``item_archived``, ``domain_suspended``. A 200 comes first: a kept
      file answers even where a new fetch would be refused.

    Poll ``GET …/retrievals/{retrieval_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (None | RetrievalCreate | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | RetrievalOut]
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
    body: None | RetrievalCreate | Unset = UNSET,
) -> EnvelopeResponse | RetrievalOut | None:
    """Request Retrieval

     Ask for an InfoItem's active source to be fetched and its file kept (archiver#714).

    Watched or not. The body is optional.

    - **202**: a new retrieval, ``queued`` or, with a free slot, ``requested``.
    - **200**: no fetch is needed. An open retrieval of this source, or one already
      fetched or kept; a source kept before retrievals existed answers ``kept``.
      With ``refresh``, only an open one. The file can be older than the latest
      scheduled check's: ``refresh`` fetches the current one.
    - **404**: no such InfoItem.
    - **422** with the refusal's code: ``no_source``, ``not_extracted`` (the source has
      no specs), ``item_archived``, ``domain_suspended``. A 200 comes first: a kept
      file answers even where a new fetch would be refused.

    Poll ``GET …/retrievals/{retrieval_id}`` for the outcome.

    Args:
        info_item_id (str):
        body (None | RetrievalCreate | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | RetrievalOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            client=client,
            body=body,
        )
    ).parsed
