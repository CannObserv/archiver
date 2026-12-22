"""No workflow pulls an image from Docker Hub (#680).

When Docker Hub's token service, auth.docker.io, fails, every pull from Docker
Hub fails at *Initialize containers*, before any step runs: main's merge commit
goes red with nothing wrong in the code, and deploy.sh refuses until someone
re-runs the job by hand. Credentials don't help: they ask the same service.
For an Official Image, ``public.ecr.aws/docker/library/<name>`` serves the same
one from a registry with its own token service. ``mirror.gcr.io`` is no way out:
it caches Docker Hub, so it outlives an outage only while the image is cached.

Ported from gregoryfoster/skills#797's ``test-ci-workflow.py`` guard
(``test_no_image_is_pulled_from_docker_hub``), widened to every workflow.
"""

from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = REPO_ROOT / ".github" / "workflows"

DOCKER_HUB = {
    "docker.io",
    "index.docker.io",
    "registry-1.docker.io",
    "registry.hub.docker.com",
}
# An image this repo pulls from Docker Hub on purpose, the reason beside it.
DOCKER_HUB_ALLOWED: set[str] = set()
HUB_ADVICE = (
    "pulled from Docker Hub, whose auth outages fail the job before any step "
    "runs; use another registry or name it in DOCKER_HUB_ALLOWED"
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


def _images() -> list[tuple[str, str]]:
    """Every image a job pulls before its steps run, in every workflow:
    container, services and ``docker://`` steps, as (where, image)."""
    found = []
    for workflow in sorted(WORKFLOWS.glob("*.y*ml")):
        jobs = yaml.safe_load(workflow.read_text(encoding="utf-8"))["jobs"]
        for job_id, job in jobs.items():
            at = f"{workflow.name}:{job_id}"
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


def test_the_scan_finds_the_postgres_services() -> None:
    """The test and browser jobs each run a postgres service: a scan that finds
    none has broken, and would pass anything."""
    services = [where for where, _ in _images() if where.endswith(".services.postgres")]
    assert len(services) >= 2, services


def test_no_image_is_pulled_from_docker_hub() -> None:
    hub = []
    for where, image in _images():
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
