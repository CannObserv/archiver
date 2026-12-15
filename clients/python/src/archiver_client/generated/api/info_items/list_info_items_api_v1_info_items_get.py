from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.page_info_item_out import PageInfoItemOut
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    params["offset"] = offset

    json_archived: bool | None | Unset
    if isinstance(archived, Unset):
        json_archived = UNSET
    else:
        json_archived = archived
    params["archived"] = json_archived

    json_identifier_type: None | str | Unset
    if isinstance(identifier_type, Unset):
        json_identifier_type = UNSET
    else:
        json_identifier_type = identifier_type
    params["identifier_type"] = json_identifier_type

    json_identifier_value: None | str | Unset
    if isinstance(identifier_value, Unset):
        json_identifier_value = UNSET
    else:
        json_identifier_value = identifier_value
    params["identifier_value"] = json_identifier_value

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/v1/info-items",
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | PageInfoItemOut | None:
    if response.status_code == 200:
        response_200 = PageInfoItemOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | PageInfoItemOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
) -> Response[EnvelopeResponse | PageInfoItemOut]:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | PageInfoItemOut]
    """

    kwargs = _get_kwargs(
        limit=limit,
        offset=offset,
        archived=archived,
        identifier_type=identifier_type,
        identifier_value=identifier_value,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
) -> EnvelopeResponse | PageInfoItemOut | None:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | PageInfoItemOut
    """

    return sync_detailed(
        client=client,
        limit=limit,
        offset=offset,
        archived=archived,
        identifier_type=identifier_type,
        identifier_value=identifier_value,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
) -> Response[EnvelopeResponse | PageInfoItemOut]:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | PageInfoItemOut]
    """

    kwargs = _get_kwargs(
        limit=limit,
        offset=offset,
        archived=archived,
        identifier_type=identifier_type,
        identifier_value=identifier_value,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
) -> EnvelopeResponse | PageInfoItemOut | None:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | PageInfoItemOut
    """

    return (
        await asyncio_detailed(
            client=client,
            limit=limit,
            offset=offset,
            archived=archived,
            identifier_type=identifier_type,
            identifier_value=identifier_value,
        )
    ).parsed
