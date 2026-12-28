"""``test`` and ``browser`` start Postgres in a step, never in ``services:`` (#732).

``services:`` takes one image, so when its registry refuses the pull the job
fails at *Initialize containers*, before any step: ECR Public's cap on anonymous
pulls did that to four PRs' first runs in four days. ``scripts/ci_service.sh``,
the skill's own (gregoryfoster/skills#854), pulls from ``mirror.gcr.io``, then
ECR Public, and returns once the database is healthy. Which registries it may
name, and that the copy is unedited: ``test_ci_images.py``.
"""

import shlex
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
STARTS = 'bash "$GITHUB_WORKSPACE/scripts/ci_service.sh" '
# Each job with a database, and the step that first connects to it.
FIRST_USE = {"test": "alembic upgrade head", "browser": "pytest (browser)"}


def _jobs() -> dict[str, dict]:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))["jobs"]


def _start(job_id: str) -> dict:
    (step,) = [s for s in _jobs()[job_id]["steps"] if s.get("run", "").startswith(STARTS)]
    return step


def _given(job_id: str, option: str) -> list[str]:
    """Every value the start step gives ``option``."""
    words = shlex.split(_start(job_id)["run"])
    return [value for flag, value in zip(words, words[1:], strict=False) if flag == option]


def test_every_job_with_a_database_is_held_here() -> None:
    with_one = {job_id for job_id, job in _jobs().items() if "TEST_DATABASE_URL" in str(job)}
    assert with_one == set(FIRST_USE)


def test_no_job_has_a_services_block() -> None:
    assert [job_id for job_id, job in _jobs().items() if "services" in job] == []


@pytest.mark.parametrize("job_id", sorted(FIRST_USE))
def test_postgres_starts_after_the_checkout_and_before_its_first_use(job_id: str) -> None:
    steps = _jobs()[job_id]["steps"]
    names = [step.get("name") for step in steps]
    (checkout,) = [
        i for i, s in enumerate(steps) if s.get("uses", "").startswith("actions/checkout@")
    ]
    assert checkout < steps.index(_start(job_id)) < names.index(FIRST_USE[job_id])


@pytest.mark.parametrize("job_id", sorted(FIRST_USE))
def test_the_job_tests_against_the_database_the_step_creates(job_id: str) -> None:
    env = dict(pair.split("=", 1) for pair in _given(job_id, "--env"))
    assert env["POSTGRES_DB"] == "archiver_test"
    login = f"{env['POSTGRES_USER']}:{env['POSTGRES_PASSWORD']}"
    assert _given(job_id, "--publish") == ["5432:5432"]
    url = f"postgresql+asyncpg://{login}@localhost:5432/{env['POSTGRES_DB']}"
    assert _jobs()[job_id]["env"]["TEST_DATABASE_URL"] == url


@pytest.mark.parametrize("job_id", sorted(FIRST_USE))
def test_a_failed_job_ends_with_the_servers_log(job_id: str) -> None:
    """``services:`` printed it when the job ended; a step's container prints
    nothing. Not when the start step itself failed: the script printed it."""
    start, last = _start(job_id), _jobs()[job_id]["steps"][-1]
    assert last["if"] == f"${{{{ failure() && steps.{start['id']}.outcome == 'success' }}}}"
    assert [last["run"]] == [f"docker logs {name}" for name in _given(job_id, "--name")]
