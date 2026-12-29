from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.replicate_request import ReplicateRequest
from ...models.replication_command_out import ReplicationCommandOut
from ...types import UNSET, Response, Unset


def _get_kwargs(
    info_item_id: str,
    assignment_id: str,
    *,
    body: None | ReplicateRequest | Unset = UNSET,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/info-items/{info_item_id}/rep-spec-assignments/{assignment_id}/replicate".format(
            info_item_id=quote(str(info_item_id), safe=""),
            assignment_id=quote(str(assignment_id), safe=""),
        ),
    }

    if isinstance(body, ReplicateRequest):
        _kwargs["json"] = body.to_dict()
    else:
        _kwargs["json"] = body

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | ReplicationCommandOut | None:
    if response.status_code == 200:
        response_200 = ReplicationCommandOut.from_dict(response.json())

        return response_200

    if response.status_code == 202:
        response_202 = ReplicationCommandOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | ReplicationCommandOut]:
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
    body: None | ReplicateRequest | Unset = UNSET,
) -> Response[EnvelopeResponse | ReplicationCommandOut]:
    """Replicate Assignment

     Copy the item's current version to this assignment's destination (archiver#748).

    **The copy is permanent and public.** Assigning alone doesn't make one: it waits for
    the next version. The body is optional.

    - **202**: a new command, ``requested``. Poll ``GET …/{assignment_id}`` for the outcome.
    - **200**: nothing was issued. This version is already stored at this destination
      (``complete``), or its command is still open. With ``refresh``, only an open one.
    - **404**: no such InfoItem, or the assignment isn't its own.
    - **422** with the refusal's code. Nothing to copy: ``not_active``,
      ``media_assignment``, ``no_active_source``, ``no_revision``,
      ``assignment_unreachable``. Refused and recorded as a ``skipped`` command, named in
      ``data``: ``blob_absent``, ``blob_expired_locally``, ``unrenderable``,
      ``destination_collision``, ``unsupported_command``.

    Args:
        info_item_id (str):
        assignment_id (str):
        body (None | ReplicateRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | ReplicationCommandOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        assignment_id=assignment_id,
        body=body,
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
    body: None | ReplicateRequest | Unset = UNSET,
) -> EnvelopeResponse | ReplicationCommandOut | None:
    """Replicate Assignment

     Copy the item's current version to this assignment's destination (archiver#748).

    **The copy is permanent and public.** Assigning alone doesn't make one: it waits for
    the next version. The body is optional.

    - **202**: a new command, ``requested``. Poll ``GET …/{assignment_id}`` for the outcome.
    - **200**: nothing was issued. This version is already stored at this destination
      (``complete``), or its command is still open. With ``refresh``, only an open one.
    - **404**: no such InfoItem, or the assignment isn't its own.
    - **422** with the refusal's code. Nothing to copy: ``not_active``,
      ``media_assignment``, ``no_active_source``, ``no_revision``,
      ``assignment_unreachable``. Refused and recorded as a ``skipped`` command, named in
      ``data``: ``blob_absent``, ``blob_expired_locally``, ``unrenderable``,
      ``destination_collision``, ``unsupported_command``.

    Args:
        info_item_id (str):
        assignment_id (str):
        body (None | ReplicateRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | ReplicationCommandOut
    """

    return sync_detailed(
        info_item_id=info_item_id,
        assignment_id=assignment_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    info_item_id: str,
    assignment_id: str,
    *,
    client: AuthenticatedClient,
    body: None | ReplicateRequest | Unset = UNSET,
) -> Response[EnvelopeResponse | ReplicationCommandOut]:
    """Replicate Assignment

     Copy the item's current version to this assignment's destination (archiver#748).

    **The copy is permanent and public.** Assigning alone doesn't make one: it waits for
    the next version. The body is optional.

    - **202**: a new command, ``requested``. Poll ``GET …/{assignment_id}`` for the outcome.
    - **200**: nothing was issued. This version is already stored at this destination
      (``complete``), or its command is still open. With ``refresh``, only an open one.
    - **404**: no such InfoItem, or the assignment isn't its own.
    - **422** with the refusal's code. Nothing to copy: ``not_active``,
      ``media_assignment``, ``no_active_source``, ``no_revision``,
      ``assignment_unreachable``. Refused and recorded as a ``skipped`` command, named in
      ``data``: ``blob_absent``, ``blob_expired_locally``, ``unrenderable``,
      ``destination_collision``, ``unsupported_command``.

    Args:
        info_item_id (str):
        assignment_id (str):
        body (None | ReplicateRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | ReplicationCommandOut]
    """

    kwargs = _get_kwargs(
        info_item_id=info_item_id,
        assignment_id=assignment_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    info_item_id: str,
    assignment_id: str,
    *,
    client: AuthenticatedClient,
    body: None | ReplicateRequest | Unset = UNSET,
) -> EnvelopeResponse | ReplicationCommandOut | None:
    """Replicate Assignment

     Copy the item's current version to this assignment's destination (archiver#748).

    **The copy is permanent and public.** Assigning alone doesn't make one: it waits for
    the next version. The body is optional.

    - **202**: a new command, ``requested``. Poll ``GET …/{assignment_id}`` for the outcome.
    - **200**: nothing was issued. This version is already stored at this destination
      (``complete``), or its command is still open. With ``refresh``, only an open one.
    - **404**: no such InfoItem, or the assignment isn't its own.
    - **422** with the refusal's code. Nothing to copy: ``not_active``,
      ``media_assignment``, ``no_active_source``, ``no_revision``,
      ``assignment_unreachable``. Refused and recorded as a ``skipped`` command, named in
      ``data``: ``blob_absent``, ``blob_expired_locally``, ``unrenderable``,
      ``destination_collision``, ``unsupported_command``.

    Args:
        info_item_id (str):
        assignment_id (str):
        body (None | ReplicateRequest | Unset):

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | ReplicationCommandOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            assignment_id=assignment_id,
            client=client,
            body=body,
        )
    ).parsed
