"""Guard: ``replication_issuance`` is the only issuer of ``content.replicate`` (archiver#748).

A copy is a permanent public write, and the checks before one (the stored bytes, the
rendered path, the collision domain) live in that module. The dashboard's Replicate now
and the API's routes both go through its ``issue_for_assignment``. A second site that
built a ``ReplicationCommand``, or put a row on the topic, would publish past them.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
HOME = Path("src/core/services/replication_issuance.py")
MODEL = "ReplicationCommand"
#: What puts a command on the wire: the emit model and the issuer's topic name.
WIRE = frozenset({"ContentReplicateCommandEmit", "CONTENT_REPLICATE_TOPIC"})
ISSUER = "issue_for_assignment"
#: Every surface that asks by hand.
CALLERS = frozenset(
    {
        "src/api/routes/info_items.py",
        "src/api/routes/replication.py",
        "src/dashboard/routes/info_items.py",
        "src/dashboard/routes/rep_specs.py",
    }
)


def _name(node: ast.AST) -> str:
    return getattr(node, "id", None) or getattr(node, "attr", None) or ""


def issuer_violations(source: str, relpath: Path) -> list[str]:
    """Every site in *source* that could issue a command outside the issuer."""
    if relpath == HOME:
        return []
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            if _name(node.func) == MODEL:
                found.append((node.lineno, f"constructs {MODEL}"))
            elif _name(node.func).endswith("insert") and any(
                _name(n) == MODEL for n in ast.walk(node)
            ):
                found.append((node.lineno, f"inserts {MODEL}"))
        elif isinstance(node, ast.ImportFrom):
            for alias in node.names:
                if alias.name == MODEL and alias.asname not in (None, MODEL):
                    found.append((node.lineno, f"aliases {MODEL}"))
        elif isinstance(node, ast.Name | ast.Attribute) and _name(node) in WIRE:
            found.append((node.lineno, f"references {_name(node)}"))
    return [f"{relpath}:{line} {what}" for line, what in sorted(found)]


def _calls(source: str, name: str) -> bool:
    return any(
        isinstance(n, ast.Call) and _name(n.func) == name for n in ast.walk(ast.parse(source))
    )


def test_only_the_issuer_builds_a_command():
    violations = []
    for path in sorted(SRC.rglob("*.py")):
        violations += issuer_violations(path.read_text(), path.relative_to(ROOT))
    assert violations == [], f"issue through replication_issuance: {violations}"


def test_every_surface_asks_through_the_one_function():
    callers = {
        str(path.relative_to(ROOT))
        for path in SRC.rglob("*.py")
        if path.relative_to(ROOT) != HOME and _calls(path.read_text(), ISSUER)
    }
    assert callers == CALLERS


def test_the_sweep_sees_the_issuer():
    """A vacuous pass otherwise: a sweep that finds nothing anywhere also passes."""
    found = issuer_violations((ROOT / HOME).read_text(), Path("src/elsewhere.py"))
    assert any("constructs" in f for f in found)
    assert any("ContentReplicateCommandEmit" in f for f in found)


def test_the_sweep_catches_each_way_round():
    planted = (
        "from src.core.models import ReplicationCommand as Command\n"
        "a = models.ReplicationCommand(state='requested')\n"
        "b = pg_insert(ReplicationCommand).values(state='requested')\n"
        "c = ReplicationCommand.__table__.insert()\n"
    )
    assert issuer_violations(planted, Path("src/x.py")) == [
        "src/x.py:1 aliases ReplicationCommand",
        "src/x.py:2 constructs ReplicationCommand",
        "src/x.py:3 inserts ReplicationCommand",
        "src/x.py:4 inserts ReplicationCommand",
    ]
