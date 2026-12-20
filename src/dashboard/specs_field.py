"""The dashboard's one parser for a ``source_specs`` textarea (archiver#696).

``[]`` is a stated state, "not extracted": a URL-only media item, never
announced, so Watcher never fetches it as a page. A blank box is therefore *not*
``[]``: the choice is typed, never implied by a field left empty, as the API
refuses an omitted ``initial_source_specs``. The create form, the specs editor
and the registration wizard all parse through here, so the three cannot drift.
"""

import json
from typing import Any

#: The refusal for a blank box; names ``[]`` so the way to "not extracted" is in view.
BLANK_MESSAGE = 'Enter a JSON array of specs; [] means "not extracted".'


class SpecsFieldError(ValueError):
    """The textarea held no JSON array; ``str(e)`` is the operator-facing message."""


def parse_specs_field(raw: str) -> list[Any]:
    """The submitted specs list, or ``SpecsFieldError`` for blank, non-JSON or non-array text.

    Only the shape is checked here; each element's schema and the family mix
    stay with ``create_info_source`` / ``update_info_source_specs``.
    """
    if not raw.strip():
        raise SpecsFieldError(BLANK_MESSAGE)
    try:
        specs = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SpecsFieldError("Invalid JSON — could not parse.") from e
    if not isinstance(specs, list):
        raise SpecsFieldError("Must be a JSON array.")
    return specs
