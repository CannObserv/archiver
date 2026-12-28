"""No workflow pulls an image from Docker Hub (#680), whether it names one or
has ``scripts/ci_service.sh`` pull it (#732), and that script is the skill's own.

When Docker Hub's token service, auth.docker.io, fails, every pull from Docker
Hub fails, and under ``services:`` that is before any step runs: main's merge
commit goes red with nothing wrong in the code, and deploy.sh refuses until
someone re-runs the job by hand. Credentials don't help: they ask the same
service. Any other single registry only moves the problem: ECR Public caps
anonymous pulls by an address GitHub's runners share, and ``mirror.gcr.io``
caches Docker Hub, so it may not have the image. The script tries the mirror,
then ECR Public.

Ported from gregoryfoster/skills' ``test-ci-workflow.py`` at ``0c15cdf9``
(skills#797, #854), widened to every workflow. Its copied-script check covers
``ci_service.sh`` alone here: ``ci_tested.sh`` is this repo's own (#460).
"""

import hashlib
import re
import shlex
import subprocess
import warnings
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"
# Starts a job's service container from a second registry when the first
# refuses the pull (gregoryfoster/skills#854).
SERVICE = REPO_ROOT / "scripts" / "ci_service.sh"
VENDORED = "skills-vendor/*/skills/init-project-fastapi/assets/ci_service.sh"
MARK = "# init-project-fastapi-ci-service"

DOCKER_HUB = {
    "docker.io",
    "index.docker.io",
    "registry-1.docker.io",
    "registry.hub.docker.com",
}
# An image this repo pulls from Docker Hub on purpose, the reason beside it.
DOCKER_HUB_ALLOWED: set[str] = set()
HUB_ADVICE = (
    "pulled from Docker Hub, whose auth outages fail the job; start it with "
    "scripts/ci_service.sh, which has two other registries to try, or name it "
    "in DOCKER_HUB_ALLOWED"
)


def _registry(image: str) -> str:
    """Where an image is pulled from, by Docker's reference grammar: the first
    component names a registry only with a ``.``, ``:`` or capital in it, or as
    ``localhost`` (distribution/reference's splitDockerDomain)."""
    first, slash, _ = image.partition("/")
    named = "." in first or ":" in first or first != first.lower()
    if slash and (named or first == "localhost"):
        return first
    return "docker.io"


def _unreadable(image: str) -> bool:
    """An expression where the registry is named: nothing in the file says
    where it pulls from. One past the first ``/`` leaves the registry readable."""
    return "${{" in image.partition("/")[0]


def _from_docker_hub(image: str) -> bool:
    if image in DOCKER_HUB_ALLOWED:
        return False
    return _unreadable(image) or _registry(image) in DOCKER_HUB


def _jobs() -> list[tuple[str, dict]]:
    """Every job in every workflow, as (where, job)."""
    return [
        (f"{workflow.name}:{job_id}", job)
        for workflow in sorted(WORKFLOWS.glob("*.y*ml"))
        for job_id, job in yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"].items()
    ]


def _images() -> list[tuple[str, str]]:
    """Every image a job pulls before its steps run: container, services and
    ``docker://`` steps, as (where, image)."""
    found = []
    for at, job in _jobs():
        container = job.get("container")
        if container:
            image = container.get("image") if isinstance(container, dict) else container
            found.append((f"{at}.container", image))
        for svc_id, svc in (job.get("services") or {}).items():
            image = svc.get("image") if isinstance(svc, dict) else svc
            found.append((f"{at}.services.{svc_id}", image))
        for step in job.get("steps", []):
            uses = str(step.get("uses", ""))
            if uses.startswith("docker://"):
                found.append((f"{at}.uses", uses.removeprefix("docker://")))
    # GitHub starts no service, and pulls nothing, for an empty image.
    return [(where, str(image)) for where, image in found if image]


def _images_asked(run: str) -> list[str]:
    """Every ``--image`` a step's script gives ci_service.sh; ``""``, which it
    refuses, when it gives none. An expression reads as ``$EXPR``, which the
    script takes in a tag only. An image in a step's own ``docker run`` or
    ``docker pull`` isn't read."""
    if SERVICE.name not in run:
        return []
    run = re.sub(r"\$\{\{.*?\}\}", "$EXPR", run).replace("\\\n", " ")
    words = shlex.split(run, comments=True)
    return [b for a, b in zip(words, words[1:], strict=False) if a == "--image"] or [""]


def _asked_images() -> list[tuple[str, str]]:
    """Every image a step has ci_service.sh pull, as (where, image)."""
    return [
        (f"{at}.{SERVICE.name}", image)
        for at, job in _jobs()
        for step in job.get("steps", [])
        for image in _images_asked(str(step.get("run", "")))
    ]


def _refs(image: str) -> subprocess.CompletedProcess[str]:
    """What the repo's own script would pull for ``image``, in order: it says
    so itself, so an edit to its registries is read too."""
    return subprocess.run(
        ["bash", str(SERVICE), "--refs", image], capture_output=True, text=True, check=False
    )


def test_the_scan_finds_an_image() -> None:
    """CI starts Postgres: a scan that finds no image has broken, and would
    pass anything."""
    found = _images() + _asked_images()
    assert found, "no image found in .github/workflows/: the derivation broke"


def test_no_image_is_pulled_from_docker_hub() -> None:
    pulled, refused = _images(), []
    for where, image in _asked_images():
        asked = _refs(image)
        pulled += [(where, ref) for ref in asked.stdout.split()]
        if asked.returncode != 0:
            refused.append(f"{where}: {asked.stderr.strip()}")
    assert not refused, "; ".join(refused)
    hub = []
    for where, image in pulled:
        if _from_docker_hub(image):
            unread = " (can't tell from the file)" if _unreadable(image) else ""
            hub.append(f"{where}: {image}{unread}")
    assert not hub, f"{HUB_ADVICE}: {'; '.join(hub)}"


@pytest.mark.parametrize(
    ("image", "hub"),
    [
        ("postgres:16", True),
        ("library/postgres:16", True),
        ("bitnami/postgresql:16", True),
        ("docker.io/library/postgres:16", True),
        ("registry-1.docker.io/library/postgres:16", True),
        ("public.ecr.aws/docker/library/postgres:16", False),
        ("ghcr.io/owner/image:1", False),
        ("localhost/image:1", False),
        ("localhost:5000/image:1", False),
        ("Registry/image:1", False),
        ("${{ vars.REGISTRY }}/postgres:16", True),
        ("public.ecr.aws/${{ vars.PATH }}:16", False),
    ],
)
def test_docker_hub_is_read_by_the_reference_grammar(image: str, hub: bool) -> None:
    """A bare name, or a ``user/name`` with no host, resolves to Docker Hub;
    an expression in the registry slot fails safe."""
    assert _from_docker_hub(image) is hub


@pytest.mark.parametrize(
    ("run", "images"),
    [
        ("uv run pytest", []),
        ("bash scripts/ci_service.sh --image postgres:16 --name db", ["postgres:16"]),
        ("bash scripts/ci_service.sh \\\n  --image postgres:16", ["postgres:16"]),
        ("bash scripts/ci_service.sh --image postgres:${{ matrix.pg }}", ["postgres:$EXPR"]),
        ("bash scripts/ci_service.sh --name db  # --image postgres:16", [""]),
    ],
)
def test_the_images_a_step_asks_for_are_read(run: str, images: list[str]) -> None:
    assert _images_asked(run) == images


@pytest.mark.parametrize("image", ["", "docker.io/library/postgres:16", "bitnami/postgresql:16"])
def test_the_script_refuses_an_image_it_cannot_place(image: str) -> None:
    """So a step that asks for one fails the guard, not only the job."""
    asked = _refs(image)
    assert (asked.returncode, asked.stdout) == (2, "")


def _is_as_shipped(text: str) -> bool:
    """The script records its own sha256, taken with that line zeroed."""
    line = re.compile(rf"(?m)^({MARK}-sha256: )(.*)$")
    recorded = line.search(text)
    zeroed = line.sub(rf"\g<1>{'0' * 64}", text)
    return bool(recorded) and recorded[2] == hashlib.sha256(zeroed.encode()).hexdigest()


def _version(text: str) -> int:
    """0 when it states none, so a bump that drops the marker stays green."""
    found = re.search(rf"(?m)^{MARK}: version (\d+)$", text)
    return int(found[1]) if found else 0


def _lag(mine: str, theirs: str) -> str:
    """How far the copy is behind the vendored script; "" when it isn't."""
    ours, skills = _version(mine), _version(theirs)
    return f"is version {ours}, the skill's is {skills}" if skills > ours else ""


def test_ci_service_is_the_skills_own_and_current() -> None:
    """The copy is never edited here: the next one would drop the edit. A lag
    only warns, so a submodule bump's own pull request stays green, and it's
    seen only where ``skills-vendor/`` is checked out."""
    text = SERVICE.read_text(encoding="utf-8")
    assert _is_as_shipped(text), (
        f"scripts/{SERVICE.name} was edited by hand: restore it from {VENDORED}, and "
        "raise the change on gregoryfoster/skills"
    )
    for path in sorted(REPO_ROOT.glob(VENDORED)):
        if lag := _lag(text, path.read_text(encoding="utf-8")):
            copy = f"cp {path.relative_to(REPO_ROOT)} scripts/{SERVICE.name}"
            warnings.warn(f"scripts/{SERVICE.name} {lag}: {copy}", stacklevel=1)


@pytest.mark.parametrize(
    ("mine", "theirs", "lag"),
    [
        (f"{MARK}: version 1\n", f"{MARK}: version 1\n", ""),
        (f"{MARK}: version 9\n", f"{MARK}: version 10\n", "is version 9, the skill's is 10"),
        (f"{MARK}: version 2\n", f"{MARK}: version 1\n", ""),
        (f"{MARK}: version 1\n", "# marked some other way\n", ""),
    ],
)
def test_only_a_newer_vendored_version_is_a_lag(mine: str, theirs: str, lag: str) -> None:
    assert _lag(mine, theirs) == lag


def test_an_edited_copy_is_seen() -> None:
    """Edits any version of the script can take, so a clean update stays green."""
    text = SERVICE.read_text(encoding="utf-8")
    assert _is_as_shipped(text)
    assert not _is_as_shipped(text + "# a line more\n")
    assert not _is_as_shipped(text.replace("\n", "\n\n", 1))
    assert not _is_as_shipped(text.replace(f"{MARK}-sha256: ", "# sha256: "))
