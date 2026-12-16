"""Template hygiene checks.

These catch a class of bug that renders visibly to the user but that no view
test notices, because the page still returns 200.
"""

import re
from pathlib import Path

import pytest
from django.conf import settings
from django.template.loader import get_template

TEMPLATE_DIR = Path(settings.BASE_DIR) / "templates"
TEMPLATES = sorted(TEMPLATE_DIR.rglob("*.html"))

#: Django's {# #} is single-line only. A multi-line one is not a comment — the
#: text renders straight onto the page. {% comment %} is the multi-line form.
MULTILINE_COMMENT = re.compile(r"\{#[^#]*\n[^#]*#\}")


def test_templates_were_found():
    assert TEMPLATES, "No templates discovered — the glob or BASE_DIR is wrong."


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.name)
def test_no_multiline_hash_comments(path):
    match = MULTILINE_COMMENT.search(path.read_text(encoding="utf-8"))
    assert match is None, (
        f"{path.relative_to(TEMPLATE_DIR)} uses a multi-line {{# #}} comment, which "
        f"Django renders as visible text. Use {{% comment %}}…{{% endcomment %}}.\n"
        f"Found: {match.group()[:120] if match else ''}"
    )


@pytest.mark.parametrize("path", TEMPLATES, ids=lambda p: p.name)
def test_template_compiles(path):
    """A syntax error in a rarely-visited template should fail here, not in the field."""
    get_template(str(path.relative_to(TEMPLATE_DIR)).replace("\\", "/"))
