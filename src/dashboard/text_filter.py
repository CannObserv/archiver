"""A dashboard free-text filter's value, safe to bind (archiver#649 CR 1).

Postgres ``text`` refuses a NUL byte: bound into a ``LIKE`` it raised
``CharacterNotInRepertoireError``, and the list 500ed. A pasted ``%00`` is
noise, not a search term, so it is dropped, as the dashboard drops any filter
value it can't use (docs/SCREENS.md: it clamps where the API 422s).
"""


def free_text(value: str | None) -> str | None:
    """``value`` with NUL bytes dropped and whitespace stripped; blank is no filter."""
    return (value or "").replace("\x00", "").strip() or None
