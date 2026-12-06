from http import HTTPStatus
from typing import Any
from urllib.parse import quote

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.info_source_out import InfoSourceOut
from ...models.info_source_render_patch import InfoSourceRenderPatch
from ...types import Response


def _get_kwargs(
    info_source_id: str,
    *,
    body: InfoSourceRenderPatch,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "patch",
        "url": "/api/v1/info-sources/{info_source_id}/render".format(
            info_source_id=quote(str(info_source_id), safe=""),
        ),
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | InfoSourceOut | None:
    if response.status_code == 200:
        response_200 = InfoSourceOut.from_dict(response.json())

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
) -> Response[EnvelopeResponse | InfoSourceOut]:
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
    body: InfoSourceRenderPatch,
) -> Response[EnvelopeResponse | InfoSourceOut]:
    """Patch Info Source Render

     Set the InfoSource's fetch render mode, http or browser (archiver#379), and its
    browser wait condition (archiver#615).

    A change is a fingerprint discontinuity: rendered bytes differ from HTTP
    bytes for the same URL, so the first revision after it reads as a content
    change. A change re-announces every item the source actively backs on
    info.registry (each generation bumped), is recorded against the calling key
    (listed by GET /info-sources/{id}/fetch-discontinuities), and is logged at
    WARNING.

    - **409** ``render_discontinuity``: a change without
      ``acknowledge_discontinuity: true``. Nothing is stored. ``data`` names the
      items it would re-announce, the latest revision's ``source_media_type``,
      and ``not_fetchable_media_type`` when a change to browser meets a non-HTML
      one, which Replicator closes ``not_fetchable``. Resend with the flag.
    - **422** ``wait_needs_browser``: a ``wait`` beside ``http``. Omit ``wait`` to
      keep the stored one, send ``null`` to clear it; a change to ``http`` clears
      it. A ``wait`` change is a discontinuity like a mode change: the 409 names
      ``/render``, ``/wait`` or both, and ``data`` carries ``wait_before`` and
      ``wait_after``. Each field that moves is recorded.
    - Saving the current mode and wait is a 200 that stores and announces nothing.

    A browser fetch renders one page at a time, a few seconds each, sharing
    Replicator's one browser with viewport capture: flipping many sources
    drains much more slowly than HTTP. preview-extraction and fetch-and-render
    fetch over HTTP only; Archiver can't preview a browser fetch.

    Args:
        info_source_id (str):
        body (InfoSourceRenderPatch): Request body for PATCH /info-sources/{id}/render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoSourceOut]
    """

    kwargs = _get_kwargs(
        info_source_id=info_source_id,
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    body: InfoSourceRenderPatch,
) -> EnvelopeResponse | InfoSourceOut | None:
    """Patch Info Source Render

     Set the InfoSource's fetch render mode, http or browser (archiver#379), and its
    browser wait condition (archiver#615).

    A change is a fingerprint discontinuity: rendered bytes differ from HTTP
    bytes for the same URL, so the first revision after it reads as a content
    change. A change re-announces every item the source actively backs on
    info.registry (each generation bumped), is recorded against the calling key
    (listed by GET /info-sources/{id}/fetch-discontinuities), and is logged at
    WARNING.

    - **409** ``render_discontinuity``: a change without
      ``acknowledge_discontinuity: true``. Nothing is stored. ``data`` names the
      items it would re-announce, the latest revision's ``source_media_type``,
      and ``not_fetchable_media_type`` when a change to browser meets a non-HTML
      one, which Replicator closes ``not_fetchable``. Resend with the flag.
    - **422** ``wait_needs_browser``: a ``wait`` beside ``http``. Omit ``wait`` to
      keep the stored one, send ``null`` to clear it; a change to ``http`` clears
      it. A ``wait`` change is a discontinuity like a mode change: the 409 names
      ``/render``, ``/wait`` or both, and ``data`` carries ``wait_before`` and
      ``wait_after``. Each field that moves is recorded.
    - Saving the current mode and wait is a 200 that stores and announces nothing.

    A browser fetch renders one page at a time, a few seconds each, sharing
    Replicator's one browser with viewport capture: flipping many sources
    drains much more slowly than HTTP. preview-extraction and fetch-and-render
    fetch over HTTP only; Archiver can't preview a browser fetch.

    Args:
        info_source_id (str):
        body (InfoSourceRenderPatch): Request body for PATCH /info-sources/{id}/render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoSourceOut
    """

    return sync_detailed(
        info_source_id=info_source_id,
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    body: InfoSourceRenderPatch,
) -> Response[EnvelopeResponse | InfoSourceOut]:
    """Patch Info Source Render

     Set the InfoSource's fetch render mode, http or browser (archiver#379), and its
    browser wait condition (archiver#615).

    A change is a fingerprint discontinuity: rendered bytes differ from HTTP
    bytes for the same URL, so the first revision after it reads as a content
    change. A change re-announces every item the source actively backs on
    info.registry (each generation bumped), is recorded against the calling key
    (listed by GET /info-sources/{id}/fetch-discontinuities), and is logged at
    WARNING.

    - **409** ``render_discontinuity``: a change without
      ``acknowledge_discontinuity: true``. Nothing is stored. ``data`` names the
      items it would re-announce, the latest revision's ``source_media_type``,
      and ``not_fetchable_media_type`` when a change to browser meets a non-HTML
      one, which Replicator closes ``not_fetchable``. Resend with the flag.
    - **422** ``wait_needs_browser``: a ``wait`` beside ``http``. Omit ``wait`` to
      keep the stored one, send ``null`` to clear it; a change to ``http`` clears
      it. A ``wait`` change is a discontinuity like a mode change: the 409 names
      ``/render``, ``/wait`` or both, and ``data`` carries ``wait_before`` and
      ``wait_after``. Each field that moves is recorded.
    - Saving the current mode and wait is a 200 that stores and announces nothing.

    A browser fetch renders one page at a time, a few seconds each, sharing
    Replicator's one browser with viewport capture: flipping many sources
    drains much more slowly than HTTP. preview-extraction and fetch-and-render
    fetch over HTTP only; Archiver can't preview a browser fetch.

    Args:
        info_source_id (str):
        body (InfoSourceRenderPatch): Request body for PATCH /info-sources/{id}/render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | InfoSourceOut]
    """

    kwargs = _get_kwargs(
        info_source_id=info_source_id,
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    info_source_id: str,
    *,
    client: AuthenticatedClient,
    body: InfoSourceRenderPatch,
) -> EnvelopeResponse | InfoSourceOut | None:
    """Patch Info Source Render

     Set the InfoSource's fetch render mode, http or browser (archiver#379), and its
    browser wait condition (archiver#615).

    A change is a fingerprint discontinuity: rendered bytes differ from HTTP
    bytes for the same URL, so the first revision after it reads as a content
    change. A change re-announces every item the source actively backs on
    info.registry (each generation bumped), is recorded against the calling key
    (listed by GET /info-sources/{id}/fetch-discontinuities), and is logged at
    WARNING.

    - **409** ``render_discontinuity``: a change without
      ``acknowledge_discontinuity: true``. Nothing is stored. ``data`` names the
      items it would re-announce, the latest revision's ``source_media_type``,
      and ``not_fetchable_media_type`` when a change to browser meets a non-HTML
      one, which Replicator closes ``not_fetchable``. Resend with the flag.
    - **422** ``wait_needs_browser``: a ``wait`` beside ``http``. Omit ``wait`` to
      keep the stored one, send ``null`` to clear it; a change to ``http`` clears
      it. A ``wait`` change is a discontinuity like a mode change: the 409 names
      ``/render``, ``/wait`` or both, and ``data`` carries ``wait_before`` and
      ``wait_after``. Each field that moves is recorded.
    - Saving the current mode and wait is a 200 that stores and announces nothing.

    A browser fetch renders one page at a time, a few seconds each, sharing
    Replicator's one browser with viewport capture: flipping many sources
    drains much more slowly than HTTP. preview-extraction and fetch-and-render
    fetch over HTTP only; Archiver can't preview a browser fetch.

    Args:
        info_source_id (str):
        body (InfoSourceRenderPatch): Request body for PATCH /info-sources/{id}/render.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | InfoSourceOut
    """

    return (
        await asyncio_detailed(
            info_source_id=info_source_id,
            client=client,
            body=body,
        )
    ).parsed
