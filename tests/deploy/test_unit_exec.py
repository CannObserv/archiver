"""No unit starts python through ``live`` (archiver#594, skills#649).

``test_no_service_starts_python_through_a_target`` is copied from
deploying-releases' ``assets/tests/test_deploy_units.py`` (skills ``85768b9d``),
with ``ROOT`` fixed to archiver's. The rest holds the wrapper that replaces it
to the two things it depends on: ``WorkingDirectory=`` is the ``live`` link, so
``pwd -P`` names a release, and ``SyslogIdentifier=%N``, so the journal tag is
the unit's name rather than ``sh``.
"""

import os
import re
import subprocess
from pathlib import Path

import pytest

from tests.deploy.unit_exec import RELEASE_EXEC, release_exec, release_program

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"
ROOT = "/srv/archiver"
SERVICES = sorted(DEPLOY.glob("*.service"))


def directive(path: Path, key: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(rf"^{key}=(.*)$", path.read_text(), re.M)]


def wrapped() -> list[Path]:
    """The services that start a program through the release-pinning wrapper."""
    return [p for p in SERVICES if any(RELEASE_EXEC in v for v in directive(p, "ExecStart"))]


@pytest.mark.parametrize("path", SERVICES, ids=lambda p: p.name)
def test_no_service_starts_python_through_a_target(path):
    target = rf"{re.escape(ROOT)}/(live|dev)"
    through = re.compile(rf"{target}/\.venv/bin/python[\d.]*(?![\w-])")
    for line in directive(path, "ExecStart"):
        assert not through.search(line), (
            f"{path.name} starts python through its target's link: {line}. Start "
            """/bin/sh -c 'exec "$$(pwd -P)/.venv/bin/$$0" "$$@"' python ... (#649)"""
        )


@pytest.mark.parametrize("path", SERVICES, ids=lambda p: p.name)
def test_no_other_exec_starts_python_through_a_target(path):
    """The copy above reads ``ExecStart=`` alone, as upstream's does. Archiver holds
    every ``Exec*=`` line to it: a pre-start or post-stop could also be the one
    running when ``live`` moves."""
    through = re.compile(rf"{re.escape(ROOT)}/(live|dev)/\.venv/bin/python[\d.]*(?![\w-])")
    others = re.findall(r"^Exec(?!Start=)[A-Za-z]*=(.*)$", path.read_text(), re.M)
    assert not [line for line in others if through.search(line)], path.name


def test_the_five_oneshots_are_wrapped():
    """The units #594 moved, pinned: a new wrapped unit joins this list."""
    assert [p.name for p in wrapped()] == [
        "archiver-backup.service",
        "archiver-bus-health.service",
        "archiver-drift.service",
        "archiver-pm-org-refresh.service",
        "archiver-temporal-boundary.service",
    ]


@pytest.mark.parametrize("path", wrapped(), ids=lambda p: p.name)
def test_a_wrapped_unit_starts_in_live(path):
    """``pwd -P`` is the only thing naming the release: anywhere else, it names nothing."""
    assert directive(path, "WorkingDirectory") == [f"{ROOT}/live"]


@pytest.mark.parametrize("path", wrapped(), ids=lambda p: p.name)
def test_a_wrapped_unit_tags_its_journal_with_its_name(path):
    assert directive(path, "SyslogIdentifier") == ["%N"]


@pytest.mark.parametrize("path", wrapped(), ids=lambda p: p.name)
def test_a_wrapped_unit_runs_the_release_interpreter(path):
    (start,) = directive(path, "ExecStart")
    assert release_program(start) == ".venv/bin/python"


def test_the_wrapper_runs_the_release_live_named_at_start(tmp_path):
    """The script as systemd hands it to sh (``$$`` -> ``$``), started in a ``live``
    link: it execs the release's interpreter by its resolved path, argv intact."""
    release = tmp_path / "releases" / "abc123"
    (release / ".venv" / "bin").mkdir(parents=True)
    probe = release / ".venv" / "bin" / "python"
    probe.write_text('#!/bin/sh\nprintf "%s\\n" "$0" "$@"\n')
    probe.chmod(0o755)
    (tmp_path / "live").symlink_to(release)
    script = RELEASE_EXEC.removeprefix("/bin/sh -c ").strip("'").replace("$$", "$")
    argv = ["python", "-m", "src.core.backup", "--database", "archiver", "a b;c"]
    out = subprocess.run(
        ["/bin/sh", "-c", script, *argv],
        cwd=tmp_path / "live",
        env={**os.environ, "PWD": str(tmp_path / "live")},
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    assert out == [str(probe), *argv[1:]]


@pytest.mark.parametrize(
    ("command", "expected"),
    [
        (release_exec("python", "-m src.core.drift"), ".venv/bin/python"),
        (f"-{release_exec('python3', '-m x')}", ".venv/bin/python3"),
        ("/srv/archiver/live/scripts/check_redis_floor.sh", "scripts/check_redis_floor.sh"),
        ("/srv/archiver/live/.venv/bin/uvicorn src.api.main:app", ".venv/bin/uvicorn"),
        ("/usr/local/bin/uv run x", None),
        ("/bin/sh -c 'echo hi'", None),
        ("", None),
    ],
)
def test_release_program(command, expected):
    assert release_program(command) == expected
