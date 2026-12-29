"""Guard: ``replication_issuance`` is the only issuer of ``content.replicate`` (archiver#748).

A copy is a permanent public write, and the checks before one (the stored bytes, the
rendered path, the collision domain) live in that module. The dashboard's Replicate now
and the API's routes both go through its ``issue_for_assignment``. A second site that
built a ``ReplicationCommand``, or put a row on the topic, would publish past them.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "src"
HOME = Path("src/core/services/replication_issuance.py")
MODEL = "ReplicationCommand"
TOPIC = "content.replicate"
#: What puts a command on the wire: the emit model, the topic under either name, and
#: the issuer's own steps, which run after its checks.
WIRE = frozenset(
    {
        "ContentReplicateCommandEmit",
        "CONTENT_REPLICATE",
        "CONTENT_REPLICATE_TOPIC",
        "_issue_targets",
        "_issue_one",
    }
)
#: Who uses each way in: every surface that asks by hand, and the one automatic occasion.
CALLERS = {
    "issue_for_assignment": {
        "src/api/routes/info_items.py",
        "src/api/routes/replication.py",
        "src/dashboard/routes/info_items.py",
        "src/dashboard/routes/rep_specs.py",
    },
    "issue_for_revision": {"src/core/services/source_revision.py"},
}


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
                elif alias.name in WIRE:
                    found.append((node.lineno, f"imports {alias.name}"))
        elif isinstance(node, ast.Constant) and node.value == TOPIC:
            found.append((node.lineno, f"names the topic {TOPIC}"))
        elif isinstance(node, ast.Name | ast.Attribute) and _name(node) in WIRE:
            found.append((node.lineno, f"references {_name(node)}"))
    return [f"{relpath}:{line} {what}" for line, what in sorted(found)]


def _uses(source: str, name: str) -> bool:
    """Whether *source* refers to *name* in code: called, passed on, or imported as another."""
    return any(
        name in [alias.name for alias in n.names]
        if isinstance(n, ast.ImportFrom)
        else _name(n) == name
        for n in ast.walk(ast.parse(source))
        if isinstance(n, ast.ImportFrom | ast.Name | ast.Attribute)
    )


def test_only_the_issuer_builds_a_command():
    violations = []
    for path in sorted(SRC.rglob("*.py")):
        violations += issuer_violations(path.read_text(), path.relative_to(ROOT))
    assert violations == [], f"issue through replication_issuance: {violations}"


@pytest.mark.parametrize("issuer", CALLERS)
def test_every_surface_asks_through_the_one_function(issuer):
    callers = {
        str(path.relative_to(ROOT))
        for path in SRC.rglob("*.py")
        if path.relative_to(ROOT) != HOME and _uses(path.read_text(), issuer)
    }
    assert callers == CALLERS[issuer]


def test_the_sweep_sees_the_issuer():
    """A vacuous pass otherwise: a sweep that finds nothing anywhere also passes."""
    found = issuer_violations((ROOT / HOME).read_text(), Path("src/elsewhere.py"))
    assert any("constructs" in f for f in found)
    # Every guarded name is still the issuer's: a renamed one would guard nothing.
    assert {name for name in WIRE if any(f.endswith(f" {name}") for f in found)} == WIRE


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


@pytest.mark.parametrize(
    "planted",
    [
        "ChangesOutboxRow(topic=CONTENT_REPLICATE, payload={})",
        "ChangesOutboxRow(topic=streams.CONTENT_REPLICATE, payload={})",
        "ChangesOutboxRow(topic='content.replicate', payload={})",
        "from co_core.pure.adapters.bus.streams import CONTENT_REPLICATE as TOPIC",
        "from co_core.pure.models.changes import ContentReplicateCommandEmit as Emit",
        "from src.core.services.replication_issuance import _issue_targets",
        "replication_issuance._issue_one(session)",
    ],
)
def test_the_sweep_catches_a_way_onto_the_wire(planted):
    assert len(issuer_violations(planted, Path("src/x.py"))) == 1


@pytest.mark.parametrize(
    "planted",
    [
        "issue_for_assignment(session, row)",
        "replication_issuance.issue_for_assignment(session, row)",
        "from src.core.services.replication_issuance import issue_for_assignment as go",
        "issue = replication_issuance.issue_for_assignment",
    ],
)
def test_a_caller_is_seen_under_any_name(planted):
    assert _uses(planted, "issue_for_assignment")
    assert not _uses(f'"""{planted}"""', "issue_for_assignment")
