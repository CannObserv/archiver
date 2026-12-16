"""A dashboard free-text filter's value, safe to bind (archiver#649 CR 1).

Postgres ``text`` refuses a NUL byte: bound into a ``LIKE`` it raises
``CharacterNotInRepertoireError``, which the error layer answers with a 400
page (archiver#650). A pasted ``%00`` is noise, not a search term, so a filter
drops it and still searches, as the dashboard drops any filter value it can't
use (docs/SCREENS.md: it clamps where the API 422s).
"""


def free_text(value: str | None) -> str | None:
    """``value`` with NUL bytes dropped and whitespace stripped; blank is no filter."""
    return (value or "").replace("\x00", "").strip() or None
