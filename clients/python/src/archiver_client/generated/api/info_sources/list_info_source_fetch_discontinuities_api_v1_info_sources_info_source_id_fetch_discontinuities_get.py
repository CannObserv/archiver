from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.page_fetch_discontinuity_out import PageFetchDiscontinuityOut
from ...types import UNSET, Response, Unset


def _get_kwargs(
    info_source_id: str,
    *,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    params["limit"] = limit

    params["offset"] = offset

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/v1/info-sources/{info_source_id}/fetch-discontinuities".format(
            info_source_id=quote(str(info_source_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | PageFetchDiscontinuityOut | None:
    if response.status_code == 200:
        response_200 = PageFetchDiscontinuityOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | PageFetchDiscontinuityOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> Response[EnvelopeResponse | PageFetchDiscontinuityOut]:
    r"""List Info Source Fetch Discontinuities

     List the source's fetch discontinuities, newest first (archiver#567).

    Each is an acknowledged change to how the source is fetched: a render flip
    (PATCH /info-sources/{id}/render) or, once archiver#376 is built, a change
    to its resolved user-agent. Either moves the bytes stored for the same URL,
    so the first revision fetched after one may differ because of the change,
    not the page: a revision is \"first after\" a change when its fetch was issued
    at or after changed_at and its predecessor's before it. Actors are ids only.

    Args:
        info_source_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | PageFetchDiscontinuityOut]
    """

    kwargs = _get_kwargs(
        info_source_id=info_source_id,
        limit=limit,
        offset=offset,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> EnvelopeResponse | PageFetchDiscontinuityOut | None:
    r"""List Info Source Fetch Discontinuities

     List the source's fetch discontinuities, newest first (archiver#567).

    Each is an acknowledged change to how the source is fetched: a render flip
    (PATCH /info-sources/{id}/render) or, once archiver#376 is built, a change
    to its resolved user-agent. Either moves the bytes stored for the same URL,
    so the first revision fetched after one may differ because of the change,
    not the page: a revision is \"first after\" a change when its fetch was issued
    at or after changed_at and its predecessor's before it. Actors are ids only.

    Args:
        info_source_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | PageFetchDiscontinuityOut
    """

    return sync_detailed(
        info_source_id=info_source_id,
        client=client,
        limit=limit,
        offset=offset,
    ).parsed


async def asyncio_detailed(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> Response[EnvelopeResponse | PageFetchDiscontinuityOut]:
    r"""List Info Source Fetch Discontinuities

     List the source's fetch discontinuities, newest first (archiver#567).

    Each is an acknowledged change to how the source is fetched: a render flip
    (PATCH /info-sources/{id}/render) or, once archiver#376 is built, a change
    to its resolved user-agent. Either moves the bytes stored for the same URL,
    so the first revision fetched after one may differ because of the change,
    not the page: a revision is \"first after\" a change when its fetch was issued
    at or after changed_at and its predecessor's before it. Actors are ids only.

    Args:
        info_source_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | PageFetchDiscontinuityOut]
    """

    kwargs = _get_kwargs(
        info_source_id=info_source_id,
        limit=limit,
        offset=offset,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    limit: int | Unset = 100,
    offset: int | Unset = 0,
) -> EnvelopeResponse | PageFetchDiscontinuityOut | None:
    r"""List Info Source Fetch Discontinuities

     List the source's fetch discontinuities, newest first (archiver#567).

    Each is an acknowledged change to how the source is fetched: a render flip
    (PATCH /info-sources/{id}/render) or, once archiver#376 is built, a change
    to its resolved user-agent. Either moves the bytes stored for the same URL,
    so the first revision fetched after one may differ because of the change,
    not the page: a revision is \"first after\" a change when its fetch was issued
    at or after changed_at and its predecessor's before it. Actors are ids only.

    Args:
        info_source_id (str):
        limit (int | Unset):  Default: 100.
        offset (int | Unset):  Default: 0.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | PageFetchDiscontinuityOut
    """

    return (
        await asyncio_detailed(
            info_source_id=info_source_id,
            client=client,
            limit=limit,
            offset=offset,
        )
    ).parsed
