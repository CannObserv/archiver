from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.info_item_rep_spec_detail_out import InfoItemRepSpecDetailOut
from ...types import UNSET, Response, Unset


def _get_kwargs(
    info_item_id: str,
    assignment_id: str,
    *,
    command_id: None | str | Unset = UNSET,
) -> dict[str, Any]:

    params: dict[str, Any] = {}

    json_command_id: None | str | Unset
    if isinstance(command_id, Unset):
        json_command_id = UNSET
    else:
        json_command_id = command_id
    params["command_id"] = json_command_id

    params = {k: v for k, v in params.items() if v is not UNSET and v is not None}

    _kwargs: dict[str, Any] = {
        "method": "get",
        "url": "/api/v1/info-items/{info_item_id}/rep-spec-assignments/{assignment_id}".format(
            info_item_id=quote(str(info_item_id), safe=""),
            assignment_id=quote(str(assignment_id), safe=""),
        ),
        "params": params,
    }

    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | InfoItemRepSpecDetailOut | None:
    if response.status_code == 200:
        response_200 = InfoItemRepSpecDetailOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | InfoItemRepSpecDetailOut]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    info_item_id: str,
    assignment_id: str,
    *,
    client: AuthenticatedClient,
    command_id: None | str | Unset = UNSET,
) -> Response[EnvelopeResponse | InfoItemRepSpecDetailOut]:
    """Get Rep Spec Assignment

     Read one RepSpec assignment with its latest replication command (archiver#748).

    Active or not. A new version issues its own command, which is then the latest: pass
    ``command_id`` to keep following yours.

    **404**: no such InfoItem, the assignment isn't its own, or ``command_id`` isn't one of
    the assignment's.

    Args:
        info_item_id (str):
        assignment_id (str):
        command_id (None | str | Unset): Read this command of the assignment's instead of the
            latest.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoItemRepSpecDetailOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        assignment_id=assignment_id,
        command_id=command_id,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    info_item_id: str,
    assignment_id: str,
    *,
    client: AuthenticatedClient,
    command_id: None | str | Unset = UNSET,
) -> EnvelopeResponse | InfoItemRepSpecDetailOut | None:
    """Get Rep Spec Assignment

     Read one RepSpec assignment with its latest replication command (archiver#748).

    Active or not. A new version issues its own command, which is then the latest: pass
    ``command_id`` to keep following yours.

    **404**: no such InfoItem, the assignment isn't its own, or ``command_id`` isn't one of
    the assignment's.

    Args:
        info_item_id (str):
        assignment_id (str):
        command_id (None | str | Unset): Read this command of the assignment's instead of the
            latest.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoItemRepSpecDetailOut
    """

    return sync_detailed(
        info_item_id=info_item_id,
        assignment_id=assignment_id,
        client=client,
        command_id=command_id,
    ).parsed


async def asyncio_detailed(
    info_item_id: str,
    assignment_id: str,
    *,
    client: AuthenticatedClient,
    command_id: None | str | Unset = UNSET,
) -> Response[EnvelopeResponse | InfoItemRepSpecDetailOut]:
    """Get Rep Spec Assignment

     Read one RepSpec assignment with its latest replication command (archiver#748).

    Active or not. A new version issues its own command, which is then the latest: pass
    ``command_id`` to keep following yours.

    **404**: no such InfoItem, the assignment isn't its own, or ``command_id`` isn't one of
    the assignment's.

    Args:
        info_item_id (str):
        assignment_id (str):
        command_id (None | str | Unset): Read this command of the assignment's instead of the
            latest.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoItemRepSpecDetailOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        assignment_id=assignment_id,
        command_id=command_id,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    info_item_id: str,
    assignment_id: str,
    *,
    client: AuthenticatedClient,
    command_id: None | str | Unset = UNSET,
) -> EnvelopeResponse | InfoItemRepSpecDetailOut | None:
    """Get Rep Spec Assignment

     Read one RepSpec assignment with its latest replication command (archiver#748).

    Active or not. A new version issues its own command, which is then the latest: pass
    ``command_id`` to keep following yours.

    **404**: no such InfoItem, the assignment isn't its own, or ``command_id`` isn't one of
    the assignment's.

    Args:
        info_item_id (str):
        assignment_id (str):
        command_id (None | str | Unset): Read this command of the assignment's instead of the
            latest.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoItemRepSpecDetailOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            assignment_id=assignment_id,
            client=client,
            command_id=command_id,
        )
    ).parsed
