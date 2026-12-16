"""The tested-tree rule, ``scripts/ci_tested.sh`` (archiver#460).

One rule, read twice: by CI's ``merge-check`` job to skip a push run's jobs,
and by ``scripts/deploy.sh``'s gate to accept a push run whose jobs were
skipped. A push commit M is tested when it has two parents and a
``pull_request`` run of ``ci.yml`` meets all of these:

- it is from this repo, with ``head_sha == M^2``;
- it concluded ``success``, every job ``success`` except ``merge-check``
  (``skipped``), and it names the required jobs;
- its ``lint`` job states a tested tree equal to tree(M).

Real git; a stub ``curl`` on ``PATH`` plays GitHub's Actions API from files.
"""

import json
import os
import subprocess
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "ci_tested.sh"
REPO = "CannObserv/archiver"
TOKEN = "ghs_not-a-real-token"

# */runs?... answers runs.json; */runs/<id>/jobs... answers jobs-<id>.json.
# FAKE_CI_ERROR is GitHub refusing. Every call is logged with its argv, and a
# header read from a file (-H @file) is logged as what the file held.
STUB_CURL = r"""#!/usr/bin/env bash
url="${@: -1}"
echo "argv $*" >> "$FAKE_LOG"
prev=""
for a in "$@"; do
  if [[ "$prev" == -H && "$a" == @* ]]; then echo "header-file $(cat "${a#@}")" >> "$FAKE_LOG"; fi
  prev="$a"
done
echo "curl $url" >> "$FAKE_LOG"
if [[ -n "${FAKE_CI_ERROR:-}" ]]; then
  echo "{\"message\":\"$FAKE_CI_ERROR\"}"
  exit 22
fi
case "$url" in
  */jobs*)
    id="${url#*/actions/runs/}"
    cat "$FAKE_DIR/jobs-${id%%/*}.json" ;;
  *) cat "$FAKE_DIR/runs.json" ;;
esac
"""


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", *args], cwd=cwd, check=True, capture_output=True, text=True
    ).stdout.strip()


def _commit(repo: Path, name: str, body: str) -> str:
    (repo / name).write_text(body)
    git(repo, "add", name)
    git(repo, "commit", "-q", "-m", f"{name}: {body}")
    return git(repo, "rev-parse", "HEAD")


class World:
    """A repo with a merge commit M of a branch into main, and a fake GitHub."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.repo = tmp / "repo"
        self.fake = tmp / "fake"
        self.log = tmp / "calls.log"
        self.fake.mkdir()
        self.repo.mkdir()
        git(self.repo, "init", "-q", "-b", "main")
        git(self.repo, "config", "user.email", "t@example.com")
        git(self.repo, "config", "user.name", "t")
        self.base = _commit(self.repo, "a.txt", "base")
        git(self.repo, "switch", "-q", "-c", "feature")
        self.head = _commit(self.repo, "b.txt", "feature")
        git(self.repo, "switch", "-q", "main")
        git(self.repo, "merge", "-q", "--no-ff", "-m", "Merge pull request #1", "feature")
        self.merge = git(self.repo, "rev-parse", "HEAD")
        self.tree = git(self.repo, "rev-parse", "HEAD^{tree}")
        self.direct = None
        stub = tmp / "bin" / "curl"
        stub.parent.mkdir()
        stub.write_text(STUB_CURL)
        stub.chmod(0o755)
        self.bin = stub.parent
        self.log.touch()

    def runs(self, *runs: dict) -> None:
        (self.fake / "runs.json").write_text(json.dumps({"workflow_runs": list(runs)}))

    def jobs(self, run_id: int, *, tree: str | None = None, **conclusions: str) -> None:
        """A PR run's jobs: all green, merge-check skipped, lint stating *tree*."""
        tree = self.tree if tree is None else tree
        names = {"merge-check": "skipped", "lint": "success", "test": "success"}
        names["browser"] = "success"
        names.update({k.replace("_", "-"): v for k, v in conclusions.items()})
        jobs = []
        for name, conclusion in names.items():
            if conclusion == "absent":
                continue
            job = {"name": name, "status": "completed", "conclusion": conclusion, "steps": []}
            if name == "lint" and tree:
                job["steps"] = [
                    {"name": "Set up job", "conclusion": "success"},
                    {"name": f"tested tree {tree}", "conclusion": "success"},
                ]
            jobs.append(job)
        (self.fake / f"jobs-{run_id}.json").write_text(json.dumps({"jobs": jobs}))

    def run(self, sha: str | None = None, **env: str) -> subprocess.CompletedProcess:
        return subprocess.run(
            ["bash", str(SCRIPT), sha or self.merge],
            cwd=self.repo,
            env={
                "PATH": f"{self.bin}:{os.environ['PATH']}",
                "HOME": str(self.tmp),
                "FAKE_LOG": str(self.log),
                "FAKE_DIR": str(self.fake),
                **env,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )

    def calls(self) -> list[str]:
        return [c for c in self.log.read_text().splitlines() if c.startswith("curl ")]


def pr_run(run_id: int, head: str, **over) -> dict:
    """One pull_request run of ci.yml, as the runs API lists it."""
    run = {
        "id": run_id,
        "head_sha": head,
        "event": "pull_request",
        "status": "completed",
        "conclusion": "success",
        "created_at": f"2026-11-28T00:00:{run_id:02d}Z",
        "html_url": f"https://github.test/runs/{run_id}",
        "head_repository": {"full_name": REPO},
    }
    run.update(over)
    return run


@pytest.fixture
def world(tmp_path):
    return World(tmp_path)


def test_the_script_exists_and_is_executable():
    assert SCRIPT.is_file()
    assert os.access(SCRIPT, os.X_OK)


class TestTested:
    def test_a_passing_pr_run_that_tested_the_merge_tree_is_evidence(self, world):
        world.runs(pr_run(5, world.head))
        world.jobs(5)
        result = world.run()
        assert result.returncode == 0, result.stderr
        evidence = json.loads(result.stdout)
        assert evidence == {
            "id": 5,
            "html_url": "https://github.test/runs/5",
            "tree": world.tree,
        }

    def test_it_asks_for_pr_runs_of_ci_yml_on_the_pr_head(self, world):
        world.runs(pr_run(5, world.head))
        world.jobs(5)
        world.run()
        runs, jobs = world.calls()
        assert runs.startswith(
            f"curl https://api.github.com/repos/{REPO}/actions/workflows/ci.yml/runs?"
        )
        for param in (f"head_sha={world.head}", "event=pull_request"):
            assert param in runs
        assert jobs.endswith(f"/repos/{REPO}/actions/runs/5/jobs?per_page=100")

    def test_the_newest_passing_run_that_matches_is_taken(self, world):
        world.runs(pr_run(5, world.head), pr_run(9, world.head))
        world.jobs(5)
        world.jobs(9)
        result = world.run()
        assert json.loads(result.stdout)["id"] == 9
        assert len(world.calls()) == 2

    def test_an_older_run_matches_when_the_newer_tested_another_tree(self, world):
        world.runs(pr_run(5, world.head), pr_run(9, world.head))
        world.jobs(5)
        world.jobs(9, tree="f" * 40)
        result = world.run()
        assert result.returncode == 0, result.stderr
        assert json.loads(result.stdout)["id"] == 5


class TestNotTested:
    def _refused(self, world, *needles: str) -> subprocess.CompletedProcess:
        result = world.run()
        assert result.returncode == 1, result.stderr
        assert result.stdout == ""
        for needle in needles:
            assert needle in result.stderr
        return result

    def test_a_commit_with_one_parent_is_not_a_merge_and_asks_nothing(self, world):
        direct = _commit(world.repo, "c.txt", "direct push")
        result = world.run(direct)
        assert result.returncode == 1
        assert "not a merge" in result.stderr
        assert world.calls() == []

    def test_no_pr_run_on_the_head(self, world):
        world.runs()
        self._refused(world, "no passing pull_request run", world.head[:12])

    def test_a_base_that_moved_is_another_tree(self, world):
        """The PR run tested merge(old base, head); the merge is of a newer base."""
        world.runs(pr_run(5, world.head))
        world.jobs(5, tree="e" * 40)
        self._refused(world, "tested tree", "e" * 12, world.tree[:12])

    @pytest.mark.parametrize("conclusion", ["failure", "cancelled", "action_required"])
    def test_a_red_pr_run_never_counts(self, world, conclusion):
        """#409 CR 6: an admin merge past red gets a full push run."""
        world.runs(pr_run(5, world.head, conclusion=conclusion))
        world.jobs(5)
        self._refused(world, "no passing pull_request run")

    def test_a_run_still_going_never_counts(self, world):
        world.runs(pr_run(5, world.head, status="in_progress", conclusion=None))
        self._refused(world, "no passing pull_request run")

    def test_a_fork_s_run_never_counts(self, world):
        world.runs(pr_run(5, world.head, head_repository={"full_name": "mallory/archiver"}))
        world.jobs(5)
        self._refused(world, "no passing pull_request run")

    def test_a_run_on_another_head_or_event_never_counts(self, world):
        world.runs(pr_run(5, world.base), pr_run(6, world.head, event="push"))
        world.jobs(5)
        world.jobs(6)
        self._refused(world, "no passing pull_request run")

    @pytest.mark.parametrize("job", ["lint", "test", "browser"])
    def test_a_job_that_did_not_pass_never_counts(self, world, job):
        world.runs(pr_run(5, world.head))
        world.jobs(5, **{job: "skipped"})
        self._refused(world, f"{job} (skipped)")

    @pytest.mark.parametrize("job", ["lint", "test"])
    def test_a_run_without_a_required_job_never_counts(self, world, job):
        world.runs(pr_run(5, world.head))
        world.jobs(5, **{job: "absent"})
        self._refused(world, f"{job} (not in the run)")

    def test_a_merge_check_that_ran_is_not_a_pr_run_s_shape(self, world):
        world.runs(pr_run(5, world.head))
        world.jobs(5, merge_check="success")
        self._refused(world, "merge-check (success)")

    def test_a_lint_that_states_no_tree_never_counts(self, world):
        """A PR run from before #460 states no tree: nothing to compare."""
        world.runs(pr_run(5, world.head))
        world.jobs(5, tree="")
        self._refused(world, "states no tested tree")

    def test_at_most_three_candidates_are_read(self, world):
        world.runs(*(pr_run(n, world.head) for n in range(1, 6)))
        for n in range(1, 6):
            world.jobs(n, tree="d" * 40)
        self._refused(world)
        assert len(world.calls()) == 1 + 3


class TestGitHub:
    def test_github_refusing_is_exit_2_with_its_message(self, world):
        result = world.run(FAKE_CI_ERROR="API rate limit exceeded")
        assert result.returncode == 2
        assert "API rate limit exceeded" in result.stderr

    @pytest.mark.parametrize("body", ["<html>unicorn</html>", '{"total_count":0}', ""])
    def test_an_answer_that_is_not_what_was_expected_is_exit_2(self, world, body):
        (world.fake / "runs.json").write_text(body)
        result = world.run()
        assert result.returncode == 2
        assert "not the JSON expected" in result.stderr

    def test_an_unknown_commit_is_exit_2(self, world):
        result = world.run("0" * 40)
        assert result.returncode == 2

    def test_unauthenticated_without_the_token(self, world):
        world.runs(pr_run(5, world.head))
        world.jobs(5)
        world.run()
        assert "Authorization" not in world.log.read_text()

    def test_the_token_is_sent_from_a_file_never_in_argv(self, world):
        world.runs(pr_run(5, world.head))
        world.jobs(5)
        assert world.run(CI_TESTED_TOKEN=TOKEN).returncode == 0
        log = world.log.read_text().splitlines()
        assert [x for x in log if x == f"header-file Authorization: Bearer {TOKEN}"]
        assert not [x for x in log if x.startswith("argv") and TOKEN in x]

    def test_gh_token_is_never_borrowed(self, world):
        """The caller picks the token: deploy.sh passes its own as CI_TESTED_TOKEN (#672)."""
        world.runs(pr_run(5, world.head))
        world.jobs(5)
        world.run(GH_TOKEN=TOKEN, GITHUB_TOKEN=TOKEN)
        assert TOKEN not in world.log.read_text()
