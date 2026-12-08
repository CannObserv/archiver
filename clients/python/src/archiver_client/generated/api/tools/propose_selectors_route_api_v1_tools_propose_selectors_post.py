from http import HTTPStatus
from typing import Any

import httpx

from ... import errors
from ...client import AuthenticatedClient, Client
from ...models.envelope_response import EnvelopeResponse
from ...models.propose_selectors_request import ProposeSelectorsRequest
from ...models.selector_candidate_out import SelectorCandidateOut
from ...types import Response


def _get_kwargs(
    *,
    body: ProposeSelectorsRequest,
) -> dict[str, Any]:
    headers: dict[str, Any] = {}

    _kwargs: dict[str, Any] = {
        "method": "post",
        "url": "/api/v1/tools/propose-selectors",
    }

    _kwargs["json"] = body.to_dict()

    headers["Content-Type"] = "application/json"

    _kwargs["headers"] = headers
    return _kwargs


def _parse_response(
    *, client: AuthenticatedClient | Client, response: httpx.Response
) -> EnvelopeResponse | list[SelectorCandidateOut] | None:
    if response.status_code == 200:
        response_200 = []
        _response_200 = response.json()
        for response_200_item_data in _response_200:
            response_200_item = SelectorCandidateOut.from_dict(response_200_item_data)

            response_200.append(response_200_item)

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
) -> Response[EnvelopeResponse | list[SelectorCandidateOut]]:
    return Response(
        status_code=HTTPStatus(response.status_code),
        content=response.content,
        headers=response.headers,
        parsed=_parse_response(client=client, response=response),
    )


def sync_detailed(
    *,
    client: AuthenticatedClient,
    body: ProposeSelectorsRequest,
) -> Response[EnvelopeResponse | list[SelectorCandidateOut]]:
    r"""Propose Selectors Route

     Suggest selector candidates for content matching ``description``.

    The response's media type picks the algorithm, as ``preview-extraction``
    dispatches (#2): ``css`` for HTML, ``xpath`` for XML (RSS and Atom included;
    each step matches by ``local-name()``, so a namespaced feed works), ``jsonpath``
    for JSON. PDF, CSV and XLSX take ``full_page`` only: one candidate with an empty
    ``selector`` when the full-page text contains the description. Each candidate's
    ``algorithm`` is the ``extraction.algorithm`` to pair it with.

    Heuristic: case-insensitive substring match on the text the extractor gives,
    the tightest element kept, ranked by ``stability_score``. Empty match set, or a
    body that won't parse, returns ``[]``. Operators always verify the chosen
    candidate via ``preview_extraction`` before persisting a SourceSpec.

    Returns 422 with the standard error envelope, ``kind=\"domain\"``, as
    ``preview-extraction`` does (#473): ``code`` ``target_unreachable`` (the
    fetch failed) or ``target_http_error`` (the target answered a non-2xx, e.g.
    a 403 bot challenge: nothing is proposed, and ``data`` carries
    ``status_code`` and ``challenge``).

    Args:
        body (ProposeSelectorsRequest): Request body for POST /api/v1/tools/propose-selectors.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | list[SelectorCandidateOut]]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = client.get_httpx_client().request(
        **kwargs,
    )

    return _build_response(client=client, response=response)


def sync(
    *,
    client: AuthenticatedClient,
    body: ProposeSelectorsRequest,
) -> EnvelopeResponse | list[SelectorCandidateOut] | None:
    r"""Propose Selectors Route

     Suggest selector candidates for content matching ``description``.

    The response's media type picks the algorithm, as ``preview-extraction``
    dispatches (#2): ``css`` for HTML, ``xpath`` for XML (RSS and Atom included;
    each step matches by ``local-name()``, so a namespaced feed works), ``jsonpath``
    for JSON. PDF, CSV and XLSX take ``full_page`` only: one candidate with an empty
    ``selector`` when the full-page text contains the description. Each candidate's
    ``algorithm`` is the ``extraction.algorithm`` to pair it with.

    Heuristic: case-insensitive substring match on the text the extractor gives,
    the tightest element kept, ranked by ``stability_score``. Empty match set, or a
    body that won't parse, returns ``[]``. Operators always verify the chosen
    candidate via ``preview_extraction`` before persisting a SourceSpec.

    Returns 422 with the standard error envelope, ``kind=\"domain\"``, as
    ``preview-extraction`` does (#473): ``code`` ``target_unreachable`` (the
    fetch failed) or ``target_http_error`` (the target answered a non-2xx, e.g.
    a 403 bot challenge: nothing is proposed, and ``data`` carries
    ``status_code`` and ``challenge``).

    Args:
        body (ProposeSelectorsRequest): Request body for POST /api/v1/tools/propose-selectors.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | list[SelectorCandidateOut]
    """

    return sync_detailed(
        client=client,
        body=body,
    ).parsed


async def asyncio_detailed(
    *,
    client: AuthenticatedClient,
    body: ProposeSelectorsRequest,
) -> Response[EnvelopeResponse | list[SelectorCandidateOut]]:
    r"""Propose Selectors Route

     Suggest selector candidates for content matching ``description``.

    The response's media type picks the algorithm, as ``preview-extraction``
    dispatches (#2): ``css`` for HTML, ``xpath`` for XML (RSS and Atom included;
    each step matches by ``local-name()``, so a namespaced feed works), ``jsonpath``
    for JSON. PDF, CSV and XLSX take ``full_page`` only: one candidate with an empty
    ``selector`` when the full-page text contains the description. Each candidate's
    ``algorithm`` is the ``extraction.algorithm`` to pair it with.

    Heuristic: case-insensitive substring match on the text the extractor gives,
    the tightest element kept, ranked by ``stability_score``. Empty match set, or a
    body that won't parse, returns ``[]``. Operators always verify the chosen
    candidate via ``preview_extraction`` before persisting a SourceSpec.

    Returns 422 with the standard error envelope, ``kind=\"domain\"``, as
    ``preview-extraction`` does (#473): ``code`` ``target_unreachable`` (the
    fetch failed) or ``target_http_error`` (the target answered a non-2xx, e.g.
    a 403 bot challenge: nothing is proposed, and ``data`` carries
    ``status_code`` and ``challenge``).

    Args:
        body (ProposeSelectorsRequest): Request body for POST /api/v1/tools/propose-selectors.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        Response[EnvelopeResponse | list[SelectorCandidateOut]]
    """

    kwargs = _get_kwargs(
        body=body,
    )

    response = await client.get_async_httpx_client().request(**kwargs)

    return _build_response(client=client, response=response)


async def asyncio(
    *,
    client: AuthenticatedClient,
    body: ProposeSelectorsRequest,
) -> EnvelopeResponse | list[SelectorCandidateOut] | None:
    r"""Propose Selectors Route

     Suggest selector candidates for content matching ``description``.

    The response's media type picks the algorithm, as ``preview-extraction``
    dispatches (#2): ``css`` for HTML, ``xpath`` for XML (RSS and Atom included;
    each step matches by ``local-name()``, so a namespaced feed works), ``jsonpath``
    for JSON. PDF, CSV and XLSX take ``full_page`` only: one candidate with an empty
    ``selector`` when the full-page text contains the description. Each candidate's
    ``algorithm`` is the ``extraction.algorithm`` to pair it with.

    Heuristic: case-insensitive substring match on the text the extractor gives,
    the tightest element kept, ranked by ``stability_score``. Empty match set, or a
    body that won't parse, returns ``[]``. Operators always verify the chosen
    candidate via ``preview_extraction`` before persisting a SourceSpec.

    Returns 422 with the standard error envelope, ``kind=\"domain\"``, as
    ``preview-extraction`` does (#473): ``code`` ``target_unreachable`` (the
    fetch failed) or ``target_http_error`` (the target answered a non-2xx, e.g.
    a 403 bot challenge: nothing is proposed, and ``data`` carries
    ``status_code`` and ``challenge``).

    Args:
        body (ProposeSelectorsRequest): Request body for POST /api/v1/tools/propose-selectors.

    Raises:
        errors.UnexpectedStatus: If the server returns an undocumented status code and Client.raise_on_unexpected_status is True.
        httpx.TimeoutException: If the request takes longer than Client.timeout.

    Returns:
        EnvelopeResponse | list[SelectorCandidateOut]
    """

    return (
        await asyncio_detailed(
            client=client,
            body=body,
        )
    ).parsed
