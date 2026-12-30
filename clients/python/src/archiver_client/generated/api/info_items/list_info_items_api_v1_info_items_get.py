from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.list_info_items_api_v1_info_items_get_status_type_0 import (
    ListInfoItemsApiV1InfoItemsGetStatusType0,
)
from ...models.page_info_item_out import PageInfoItemOut
from ...types import UNSET, Response, Unset


def _get_kwargs(
    *,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
    url_query: None | str | Unset = UNSET,
    domain_name: None | str | Unset = UNSET,
    watch_active: bool | None | Unset = UNSET,
    status: ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset = UNSET,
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

    json_url_query: None | str | Unset
    if isinstance(url_query, Unset):
        json_url_query = UNSET
    else:
        json_url_query = url_query
    params["url"] = json_url_query

    json_domain_name: None | str | Unset
    if isinstance(domain_name, Unset):
        json_domain_name = UNSET
    else:
        json_domain_name = domain_name
    params["domain_name"] = json_domain_name

    json_watch_active: bool | None | Unset
    if isinstance(watch_active, Unset):
        json_watch_active = UNSET
    else:
        json_watch_active = watch_active
    params["watch_active"] = json_watch_active

    json_status: None | str | Unset
    if isinstance(status, Unset):
        json_status = UNSET
    elif isinstance(status, ListInfoItemsApiV1InfoItemsGetStatusType0):
        json_status = status.value
    else:
        json_status = status
    params["status"] = json_status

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
    url_query: None | str | Unset = UNSET,
    domain_name: None | str | Unset = UNSET,
    watch_active: bool | None | Unset = UNSET,
    status: ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset = UNSET,
) -> Response[EnvelopeResponse | PageInfoItemOut]:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    ``url`` and ``domain_name`` read each item's active source, and every filter
    combines with the others: the pages on one site that are failing are
    ``?domain_name=…&status=unhealthy`` (archiver#745).

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).
        url_query (None | str | Unset): Only items whose current source has this address
            (archiver#745), as given or in the form Archiver stores: lowercase host, no fragment,
            single slashes. One with no scheme or host is a 422.
        domain_name (None | str | Unset): Only items whose current source is on this host
            (archiver#745), in any case. The exact host: `www.` is a different one.
        watch_active (bool | None | Unset): When false, only items switched off; when true, all
            the others (archiver#745), including one whose `watch_active` is null, which Watcher
            checks. It is what was asked for: an archived item, or one on a suspended host, keeps its
            own. Use `status` for how it is going.
        status (ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset): Only items whose
            `watch.status` is this (archiver#745).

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
        url_query=url_query,
        domain_name=domain_name,
        watch_active=watch_active,
        status=status,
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
    url_query: None | str | Unset = UNSET,
    domain_name: None | str | Unset = UNSET,
    watch_active: bool | None | Unset = UNSET,
    status: ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset = UNSET,
) -> EnvelopeResponse | PageInfoItemOut | None:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    ``url`` and ``domain_name`` read each item's active source, and every filter
    combines with the others: the pages on one site that are failing are
    ``?domain_name=…&status=unhealthy`` (archiver#745).

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).
        url_query (None | str | Unset): Only items whose current source has this address
            (archiver#745), as given or in the form Archiver stores: lowercase host, no fragment,
            single slashes. One with no scheme or host is a 422.
        domain_name (None | str | Unset): Only items whose current source is on this host
            (archiver#745), in any case. The exact host: `www.` is a different one.
        watch_active (bool | None | Unset): When false, only items switched off; when true, all
            the others (archiver#745), including one whose `watch_active` is null, which Watcher
            checks. It is what was asked for: an archived item, or one on a suspended host, keeps its
            own. Use `status` for how it is going.
        status (ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset): Only items whose
            `watch.status` is this (archiver#745).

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
        url_query=url_query,
        domain_name=domain_name,
        watch_active=watch_active,
        status=status,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
    archived: bool | None | Unset = UNSET,
    identifier_type: None | str | Unset = UNSET,
    identifier_value: None | str | Unset = UNSET,
    url_query: None | str | Unset = UNSET,
    domain_name: None | str | Unset = UNSET,
    watch_active: bool | None | Unset = UNSET,
    status: ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset = UNSET,
) -> Response[EnvelopeResponse | PageInfoItemOut]:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    ``url`` and ``domain_name`` read each item's active source, and every filter
    combines with the others: the pages on one site that are failing are
    ``?domain_name=…&status=unhealthy`` (archiver#745).

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).
        url_query (None | str | Unset): Only items whose current source has this address
            (archiver#745), as given or in the form Archiver stores: lowercase host, no fragment,
            single slashes. One with no scheme or host is a 422.
        domain_name (None | str | Unset): Only items whose current source is on this host
            (archiver#745), in any case. The exact host: `www.` is a different one.
        watch_active (bool | None | Unset): When false, only items switched off; when true, all
            the others (archiver#745), including one whose `watch_active` is null, which Watcher
            checks. It is what was asked for: an archived item, or one on a suspended host, keeps its
            own. Use `status` for how it is going.
        status (ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset): Only items whose
            `watch.status` is this (archiver#745).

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
        url_query=url_query,
        domain_name=domain_name,
        watch_active=watch_active,
        status=status,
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
    url_query: None | str | Unset = UNSET,
    domain_name: None | str | Unset = UNSET,
    watch_active: bool | None | Unset = UNSET,
    status: ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset = UNSET,
) -> EnvelopeResponse | PageInfoItemOut | None:
    """List Info Items

     List InfoItems with offset pagination, including active sources and rep_spec assignments.

    ``has_more`` is derived via a ``limit+1`` probe; no total count is computed.
    Active ``info_item_sources``, ``info_item_rep_specs`` and ``identifiers`` are
    batch-loaded in additional queries (not N+1).

    ``identifier_type`` + ``identifier_value`` (both or neither) is the lookup
    (archiver#661): a one-item type such as ``co_ulid`` answers with its one
    holder or none; a repeatable type, every holder.

    ``url`` and ``domain_name`` read each item's active source, and every filter
    combines with the others: the pages on one site that are failing are
    ``?domain_name=…&status=unhealthy`` (archiver#745).

    Args:
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.
        archived (bool | None | Unset): When true, return only archived items; when false, only
            unarchived. Omitted returns both (archiver#361).
        identifier_type (None | str | Unset): With identifier_value: only items holding that
            identifier (archiver#661), a slug from GET /identifier-types. An unknown slug is a 422.
        identifier_value (None | str | Unset): With identifier_type: the value, matched exactly
            (no trimming or case-folding).
        url_query (None | str | Unset): Only items whose current source has this address
            (archiver#745), as given or in the form Archiver stores: lowercase host, no fragment,
            single slashes. One with no scheme or host is a 422.
        domain_name (None | str | Unset): Only items whose current source is on this host
            (archiver#745), in any case. The exact host: `www.` is a different one.
        watch_active (bool | None | Unset): When false, only items switched off; when true, all
            the others (archiver#745), including one whose `watch_active` is null, which Watcher
            checks. It is what was asked for: an archived item, or one on a suspended host, keeps its
            own. Use `status` for how it is going.
        status (ListInfoItemsApiV1InfoItemsGetStatusType0 | None | Unset): Only items whose
            `watch.status` is this (archiver#745).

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
            url_query=url_query,
            domain_name=domain_name,
            watch_active=watch_active,
            status=status,
        )
    ).parsed
