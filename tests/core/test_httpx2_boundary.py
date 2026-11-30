"""Guard: httpx2 stays inside the two SDK adapters, and they no longer name httpx (#519, #520).

Power Map's and Notifier's SDKs send through httpx2, which shares no class with
httpx. An ``except httpx.HTTPError`` around one of their calls stops matching a
transport failure and nothing says so: the outage that should be a 503 or a
``NotifierUnavailable`` escapes as a 500. So each adapter imports httpx2 and
**not** httpx, and nothing else under ``src/`` imports httpx2: Archiver's own
clients, co-core-aio and ``archiver-client`` stay on httpx. A static scan, so an
import under ``if TYPE_CHECKING:`` counts too.
"""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ADAPTERS = ["src/core/notifier/client.py", "src/core/power_map/client.py"]


def _imports(tree: ast.Module, module: str) -> bool:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(
            a.name == module or a.name.startswith(f"{module}.") for a in node.names
        ):
            return True
        if (
            isinstance(node, ast.ImportFrom)
            and node.module
            and (node.module == module or node.module.startswith(f"{module}."))
        ):
            return True
    return False


def _tree(path: str) -> ast.Module:
    return ast.parse((ROOT / path).read_text())


def test_only_the_two_adapters_import_httpx2() -> None:
    importers = sorted(
        str(path.relative_to(ROOT))
        for path in (ROOT / "src").rglob("*.py")
        if _imports(ast.parse(path.read_text()), "httpx2")
    )
    assert importers == ADAPTERS


def test_neither_adapter_imports_httpx() -> None:
    assert [path for path in ADAPTERS if _imports(_tree(path), "httpx")] == []


def test_the_scan_tells_httpx_from_httpx2() -> None:
    assert _imports(ast.parse("import httpx2"), "httpx2")
    assert _imports(ast.parse("from httpx2 import HTTPError"), "httpx2")
    assert not _imports(ast.parse("import httpx2"), "httpx")
    assert not _imports(ast.parse("import httpx"), "httpx2")
    assert _imports(ast.parse("from httpx import HTTPError"), "httpx")
