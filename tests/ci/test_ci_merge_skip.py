"""CI does not test a merged PR's merge commit twice (archiver#460).

``merge-check`` runs on a push alone and applies ``scripts/ci_tested.sh``.
``lint``, ``test`` and ``browser`` skip when it says the tree was tested, and
run otherwise: on every pull request, on a direct push, and whenever the rule
or GitHub fails. ``client-drift`` and ``changelog`` are steps of ``lint``, so
they bill no minute of their own. Every job has a time limit.

The push run always exists, so ``src/core/drift.py`` still clocks a push from
its ``created_at`` (``tests/core/test_drift.py``), and ``scripts/deploy.sh``
accepts a skipped run only by applying the same rule (``tests/deploy``).

``TestConcurrency`` keeps that push run from being cancelled while pending:
a push is grouped by its commit (#667).
"""

import os
import re
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
CI = REPO_ROOT / ".github" / "workflows" / "ci.yml"
AUDIT = REPO_ROOT / ".github" / "workflows" / "audit.yml"
DEPLOY = REPO_ROOT / "scripts" / "deploy.sh"
RULE = REPO_ROOT / "scripts" / "ci_tested.sh"
SKIPPABLE = ("lint", "test", "browser")
SKIP_IF = "${{ !cancelled() && needs.merge-check.outputs.tested != 'true' }}"


def _workflow() -> dict:
    return yaml.safe_load(CI.read_text(encoding="utf-8"))


def _jobs() -> dict:
    return _workflow()["jobs"]


def _bash_list(path: Path, name: str) -> list[str]:
    found = re.search(rf"^{name}=\((.*)\)$", path.read_text(), re.M)
    assert found, f"{path.name} names {name}=(...)"
    return found.group(1).split()


class TestTheJobs:
    def test_the_two_small_jobs_are_gone(self) -> None:
        assert set(_jobs()) == {"merge-check", *SKIPPABLE}

    def test_every_job_is_named_as_its_key(self) -> None:
        """The jobs API lists names; the rule and the gate read them."""
        for key, job in _jobs().items():
            assert job["name"] == key

    @pytest.mark.parametrize(("name", "most"), [("merge-check", 5), ("lint", 10), ("test", 20)])
    def test_every_job_has_a_time_limit(self, name: str, most: int) -> None:
        assert 0 < _jobs()[name]["timeout-minutes"] <= most

    def test_audit_has_one_too(self) -> None:
        for job in yaml.safe_load(AUDIT.read_text())["jobs"].values():
            assert 0 < job["timeout-minutes"] <= 10

    def test_the_required_jobs_are_one_list_in_the_rule_and_the_gate(self) -> None:
        required = _bash_list(RULE, "REQUIRED_JOBS")
        assert required == _bash_list(DEPLOY, "CI_JOBS") == ["lint", "test"]
        assert set(required) <= set(_jobs())


class TestMergeCheck:
    def _job(self) -> dict:
        return _jobs()["merge-check"]

    def test_it_runs_on_a_push_alone(self) -> None:
        assert self._job()["if"] == "github.event_name == 'push'"

    def test_it_reads_actions_and_nothing_private(self) -> None:
        assert self._job()["permissions"] == {"contents": "read", "actions": "read"}

    def test_it_fetches_the_commit_and_both_parents(self) -> None:
        checkout = self._job()["steps"][0]
        assert checkout["uses"].startswith("actions/checkout@")
        assert checkout["with"]["fetch-depth"] == 2

    def test_its_output_is_the_rule_s_answer(self) -> None:
        job = self._job()
        assert job["outputs"] == {"tested": "${{ steps.rule.outputs.tested }}"}
        (step,) = [s for s in job["steps"] if s.get("id") == "rule"]
        assert 'bash scripts/ci_tested.sh "$GITHUB_SHA"' in step["run"]
        assert step["env"] == {"CI_TESTED_TOKEN": "${{ github.token }}"}

    @pytest.mark.parametrize(("code", "tested"), [(0, "true"), (1, "false"), (2, "false")])
    def test_it_fails_open(self, tmp_path: Path, code: int, tested: str) -> None:
        """Only a clean 'tested' skips; the step itself never fails."""
        (step,) = [s for s in self._job()["steps"] if s.get("id") == "rule"]
        (tmp_path / "scripts").mkdir()
        (tmp_path / "scripts" / "ci_tested.sh").write_text(
            f'echo \'{{"html_url":"https://github.test/runs/5"}}\'\nexit {code}\n'
        )
        out = tmp_path / "out"
        result = subprocess.run(
            ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step["run"]],
            cwd=tmp_path,
            env={"PATH": os.environ["PATH"], "GITHUB_OUTPUT": str(out), "GITHUB_SHA": "f" * 40},
            capture_output=True,
            text=True,
        )
        assert result.returncode == 0, result.stderr
        assert out.read_text() == f"tested={tested}\n"


class TestTheSkippableJobs:
    @pytest.mark.parametrize("name", SKIPPABLE)
    def test_each_waits_for_merge_check_and_runs_unless_it_said_tested(self, name: str) -> None:
        job = _jobs()[name]
        assert job["needs"] == "merge-check"
        # !cancelled(): a skipped merge-check (every PR) or a failed one runs it.
        assert job["if"] == SKIP_IF


class TestLint:
    def _steps(self) -> list[dict]:
        return _jobs()["lint"]["steps"]

    def test_it_states_the_tree_it_tests_in_a_step_name(self) -> None:
        """scripts/ci_tested.sh reads `tested tree <sha>` from the jobs API."""
        steps = self._steps()
        (read,) = [s for s in steps if s.get("id") == "tree"]
        assert "git rev-parse 'HEAD^{tree}'" in read["run"]
        stated = steps[steps.index(read) + 1]
        assert stated["name"] == "tested tree ${{ steps.tree.outputs.sha }}"
        assert steps.index(read) > 0, "after the checkout"

    def test_it_runs_the_client_drift_check(self) -> None:
        runs = [s.get("run", "") for s in self._steps()]
        assert "uv run --no-project --python 3.12 python scripts/check_client_drift.py" in runs

    def test_the_changelog_steps_keep_their_grant_and_history(self) -> None:
        job = _jobs()["lint"]
        assert job["permissions"]["pull-requests"] == "read"
        assert job["steps"][0]["with"]["fetch-depth"] == 0
        names = [s.get("name") for s in job["steps"]]
        for name in (
            "require CHANGELOG.md on contract-visible changes",
            "every SDK release on the base is tagged",
        ):
            step = job["steps"][names.index(name)]
            assert "github.event_name == 'pull_request'" in step["if"]


class TestConcurrency:
    """A push's group is its commit, so main's pending run is never cancelled (#667).

    GitHub keeps one pending run per group and cancels the older pending one
    whatever ``cancel-in-progress`` says. Keyed on ``github.ref``, two quick
    merges share ``refs/heads/main`` and the first can end with no verdict,
    which ``scripts/deploy.sh``'s CI gate then refuses. A pull request keeps
    one group per branch, so a new push still cancels its superseded run.
    """

    GROUP = "${{ github.workflow }}-${{ github.head_ref || github.sha }}"
    CANCEL = "${{ github.event_name == 'pull_request' }}"

    @pytest.mark.parametrize("path", [CI, AUDIT], ids=["ci", "audit"])
    def test_a_push_is_grouped_by_its_commit_and_a_pr_by_its_branch(self, path: Path) -> None:
        concurrency = yaml.safe_load(path.read_text(encoding="utf-8"))["concurrency"]
        assert concurrency == {"group": self.GROUP, "cancel-in-progress": self.CANCEL}
