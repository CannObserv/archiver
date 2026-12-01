"""Every dashboard template environment comes from one factory (#584).

``base.html`` and ``_error.html`` call ``static_url``. A module that built its
own ``Jinja2Templates`` would render them without it, and Jinja would raise at
the first page that module serves.
"""

from pathlib import Path

from src.dashboard.static_assets import static_url
from src.dashboard.templating import dashboard_templates

_SRC = Path(__file__).resolve().parents[2] / "src" / "dashboard"


def test_the_factory_registers_static_url():
    assert dashboard_templates().env.globals["static_url"] is static_url


def test_every_template_env_comes_from_the_factory():
    offenders = [
        str(p.relative_to(_SRC))
        for p in sorted(_SRC.rglob("*.py"))
        if p.name != "templating.py" and "Jinja2Templates(" in p.read_text()
    ]
    assert offenders == []
