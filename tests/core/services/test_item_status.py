"""The shared Status module's own functions (archiver#745).

The ladder itself is held to the dashboard's panel in ``tests/dashboard/test_item_list.py``
and to the API in ``tests/api/test_item_watch.py``.
"""

import ast
from pathlib import Path

import pytest

from src.core.services import item_status
from src.core.services.item_status import load_watches, source_url_clause


async def test_load_watches_asks_nothing_for_no_items(session):
    assert await load_watches(session, []) == {}


def test_a_url_no_source_can_have_raises():
    with pytest.raises(ValueError, match="scheme and host"):
        source_url_clause("agency.example/page")


def test_the_status_module_does_not_import_a_surface():
    """The API and the dashboard both import it; importing either back would tie them."""
    tree = ast.parse(Path(item_status.__file__).read_text())
    modules = [n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)]
    assert modules and not [m for m in modules if m.startswith(("src.api", "src.dashboard"))]
