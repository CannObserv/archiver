from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.info_item_rep_spec_assigned_out import InfoItemRepSpecAssignedOut
from ...models.info_item_rep_spec_create import InfoItemRepSpecCreate
from ...types import Response


def _get_kwargs(
    info_item_id: str,
    *,
    body: InfoItemRepSpecCreate,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/info-items/{info_item_id}/rep-spec-assignments".format(
            info_item_id=quote(str(info_item_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | InfoItemRepSpecAssignedOut | None:
    if response.status_code == 201:
        response_201 = InfoItemRepSpecAssignedOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | InfoItemRepSpecAssignedOut]:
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
    body: InfoItemRepSpecCreate,
) -> Response[EnvelopeResponse | InfoItemRepSpecAssignedOut]:
    r"""Add Rep Spec Assignment

     Assign a RepSpec to an InfoItem with effective dating.

    Validates that the InfoItem exists, the RepSpec exists, its document
    passes RepSpec validation, it is not already actively assigned to the item,
    and the InfoItem's rep_fields satisfies the RepSpec's required_fields and
    renders its path_template. Returns 201 on success.

    **Assigning alone copies nothing until the next version.** ``replicate_now`` also
    copies the current one (archiver#748), a permanent public write. The assignment
    stands whatever becomes of that copy, so this is still a 201: the response's
    ``replicate_now`` says ``requested`` or ``refused``, and why.

    Error responses:
    - 404: InfoItem or RepSpec not found
    - 409: the RepSpec is already actively assigned to this InfoItem
      (``data.existing_assignment_id``)
    - 422: Replicator has no writer for the RepSpec's provider
      (``code=\"provider_unwritable\"``, path ``/rep_spec_id``; archiver#153);
      the RepSpec's document fails validation (``code=\"rep_spec_invalid\"``,
      one error per problem, paths under ``/document``; assignment would freeze
      it), rep_fields incomplete (``code=\"rep_fields_incomplete\"``, one error per
      missing field) or unrenderable (``code=\"rep_fields_unrenderable\"``, path
      ``/rep_fields``)

    Args:
        info_item_id (str):
        body (InfoItemRepSpecCreate): Request body for POST /info-items/{id}/rep-spec-assignments.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoItemRepSpecAssignedOut]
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
    body: InfoItemRepSpecCreate,
) -> EnvelopeResponse | InfoItemRepSpecAssignedOut | None:
    r"""Add Rep Spec Assignment

     Assign a RepSpec to an InfoItem with effective dating.

    Validates that the InfoItem exists, the RepSpec exists, its document
    passes RepSpec validation, it is not already actively assigned to the item,
    and the InfoItem's rep_fields satisfies the RepSpec's required_fields and
    renders its path_template. Returns 201 on success.

    **Assigning alone copies nothing until the next version.** ``replicate_now`` also
    copies the current one (archiver#748), a permanent public write. The assignment
    stands whatever becomes of that copy, so this is still a 201: the response's
    ``replicate_now`` says ``requested`` or ``refused``, and why.

    Error responses:
    - 404: InfoItem or RepSpec not found
    - 409: the RepSpec is already actively assigned to this InfoItem
      (``data.existing_assignment_id``)
    - 422: Replicator has no writer for the RepSpec's provider
      (``code=\"provider_unwritable\"``, path ``/rep_spec_id``; archiver#153);
      the RepSpec's document fails validation (``code=\"rep_spec_invalid\"``,
      one error per problem, paths under ``/document``; assignment would freeze
      it), rep_fields incomplete (``code=\"rep_fields_incomplete\"``, one error per
      missing field) or unrenderable (``code=\"rep_fields_unrenderable\"``, path
      ``/rep_fields``)

    Args:
        info_item_id (str):
        body (InfoItemRepSpecCreate): Request body for POST /info-items/{id}/rep-spec-assignments.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoItemRepSpecAssignedOut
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
    body: InfoItemRepSpecCreate,
) -> Response[EnvelopeResponse | InfoItemRepSpecAssignedOut]:
    r"""Add Rep Spec Assignment

     Assign a RepSpec to an InfoItem with effective dating.

    Validates that the InfoItem exists, the RepSpec exists, its document
    passes RepSpec validation, it is not already actively assigned to the item,
    and the InfoItem's rep_fields satisfies the RepSpec's required_fields and
    renders its path_template. Returns 201 on success.

    **Assigning alone copies nothing until the next version.** ``replicate_now`` also
    copies the current one (archiver#748), a permanent public write. The assignment
    stands whatever becomes of that copy, so this is still a 201: the response's
    ``replicate_now`` says ``requested`` or ``refused``, and why.

    Error responses:
    - 404: InfoItem or RepSpec not found
    - 409: the RepSpec is already actively assigned to this InfoItem
      (``data.existing_assignment_id``)
    - 422: Replicator has no writer for the RepSpec's provider
      (``code=\"provider_unwritable\"``, path ``/rep_spec_id``; archiver#153);
      the RepSpec's document fails validation (``code=\"rep_spec_invalid\"``,
      one error per problem, paths under ``/document``; assignment would freeze
      it), rep_fields incomplete (``code=\"rep_fields_incomplete\"``, one error per
      missing field) or unrenderable (``code=\"rep_fields_unrenderable\"``, path
      ``/rep_fields``)

    Args:
        info_item_id (str):
        body (InfoItemRepSpecCreate): Request body for POST /info-items/{id}/rep-spec-assignments.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoItemRepSpecAssignedOut]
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
    body: InfoItemRepSpecCreate,
) -> EnvelopeResponse | InfoItemRepSpecAssignedOut | None:
    r"""Add Rep Spec Assignment

     Assign a RepSpec to an InfoItem with effective dating.

    Validates that the InfoItem exists, the RepSpec exists, its document
    passes RepSpec validation, it is not already actively assigned to the item,
    and the InfoItem's rep_fields satisfies the RepSpec's required_fields and
    renders its path_template. Returns 201 on success.

    **Assigning alone copies nothing until the next version.** ``replicate_now`` also
    copies the current one (archiver#748), a permanent public write. The assignment
    stands whatever becomes of that copy, so this is still a 201: the response's
    ``replicate_now`` says ``requested`` or ``refused``, and why.

    Error responses:
    - 404: InfoItem or RepSpec not found
    - 409: the RepSpec is already actively assigned to this InfoItem
      (``data.existing_assignment_id``)
    - 422: Replicator has no writer for the RepSpec's provider
      (``code=\"provider_unwritable\"``, path ``/rep_spec_id``; archiver#153);
      the RepSpec's document fails validation (``code=\"rep_spec_invalid\"``,
      one error per problem, paths under ``/document``; assignment would freeze
      it), rep_fields incomplete (``code=\"rep_fields_incomplete\"``, one error per
      missing field) or unrenderable (``code=\"rep_fields_unrenderable\"``, path
      ``/rep_fields``)

    Args:
        info_item_id (str):
        body (InfoItemRepSpecCreate): Request body for POST /info-items/{id}/rep-spec-assignments.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoItemRepSpecAssignedOut
    """

    return (
        await asyncio_detailed(
            info_item_id=info_item_id,
            client=client,
            body=body,
        )
    ).parsed
