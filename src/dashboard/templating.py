"""The dashboard's one way to build a Jinja environment (#584).

Each route module keeps its own ``Jinja2Templates`` (some add module-specific
globals), but builds it here, so every one can render ``base.html`` and
``_error.html``: both call ``static_url`` and ``page_build`` (#586).
``tests/dashboard/test_templating.py`` refuses a ``Jinja2Templates(`` anywhere
else under ``src/dashboard/``.
"""

from pathlib import Path

from fastapi.templating import Jinja2Templates

from src.dashboard.static_assets import page_build, static_url

TEMPLATES_DIR = Path(__file__).parent / "templates"


def dashboard_templates() -> Jinja2Templates:
    """A ``Jinja2Templates`` over ``templates/``, with the build helpers registered."""
    templates = Jinja2Templates(directory=str(TEMPLATES_DIR))
    templates.env.globals["static_url"] = static_url
    templates.env.globals["page_build"] = page_build
    return templates
