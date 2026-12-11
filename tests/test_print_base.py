# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the shared base of the HTML print views (#681).

Every HTML print view extends ``print/base.html`` and draws its head with the macro ``sheet_head``,
so a new printable document takes over the layout, the toolbar and the design of the group without
a layout of its own. A scan of the templates catches a view that brings its own page frame; the
head is rendered with and without a logo. Groups are invented (Stadtkapelle Beispielstadt).
"""

import re
from pathlib import Path
from types import SimpleNamespace

from tutti.templating import templates

SOURCE = Path(__file__).parent.parent / "src" / "tutti"

# Stylesheets only the print views load
PRINT_MARKERS = ("css/print.css", "print-preview.css")


def render(source: str, **context: object) -> str:
    """Renders a template given as text through the real Jinja environment.

    :param source: Template text, usually one that extends the print base.
    :param context: Variables of the template.
    :return: The rendered page.
    """
    context.setdefault("url_for", lambda name, path="": f"/{name}/{path}")
    return templates.env.from_string(source).render(**context)


def test_every_html_print_view_extends_the_print_base() -> None:
    """A template that loads the print styles is the base itself or extends it."""
    offenders = []
    for path in sorted(SOURCE.rglob("*.html")):
        text = path.read_text(encoding="utf-8")
        if not any(marker in text for marker in PRINT_MARKERS):
            continue
        is_base = path.parts[-2:] == ("print", "base.html")
        if not is_base and not re.search(r'\{%\s*extends\s+"print/base.html"', text):
            offenders.append(str(path.relative_to(SOURCE)))
    assert offenders == []


def test_print_base_marks_the_page_and_keeps_toolbar_and_design() -> None:
    """The base carries the marker, the design of the group and the toolbar with the back link."""
    page = render(
        '{% extends "print/base.html" %}'
        '{% block content %}<main class="sheet">x</main>{% endblock %}',
        design_url="/g/beispiel/design.css",
        back_url="/g/beispiel/setlists/1",
    )

    assert "data-print-base" in page
    assert 'href="/g/beispiel/design.css"' in page
    assert 'href="/g/beispiel/setlists/1"' in page and "data-print" in page
    assert "js/print.js" in page


def test_print_base_without_back_url_has_no_back_link() -> None:
    """Without a ``back_url`` (public share link) the toolbar has only the print button."""
    page = render(
        '{% extends "print/base.html" %}', design_url="/s/token/design.css", back_url=None
    )

    assert "Zurück" not in page and "data-print" in page


SHEET = (
    '{% extends "print/base.html" %}'
    '{% from "print/_sheet_head.html" import sheet_head with context %}'
    '{% block content %}{% call sheet_head(group, "/g/beispiel/logo", "Frühjahrskonzert") %}'
    "Konzert · Stadthalle{% endcall %}{% endblock %}"
)


def test_sheet_head_shows_the_logo_at_the_top_when_the_group_has_one() -> None:
    """With a logo the head has one image with the logo address and the title."""
    group = SimpleNamespace(name="Stadtkapelle Beispielstadt e.V.", logo_path="logo-1.svg")

    page = render(SHEET, group=group, design_url="/d.css")

    assert page.count("<img") == 1 and 'src="/g/beispiel/logo"' in page
    assert "Stadtkapelle Beispielstadt e.V." in page
    assert "<h1>Frühjahrskonzert</h1>" in page and "Konzert · Stadthalle" in page


def test_sheet_head_without_a_logo_has_no_image() -> None:
    """Without a logo there is no ``<img>``, no empty source and no placeholder."""
    group = SimpleNamespace(name="Stadtkapelle Beispielstadt e.V.", logo_path=None)

    page = render(SHEET, group=group, design_url="/d.css")

    assert "<img" not in page and 'src=""' not in page
    assert '<header class="sheet-header">' in page


def test_sheet_head_leaves_out_the_line_below_without_a_call_body() -> None:
    """Called as a plain macro the head has no empty line below the title."""
    group = SimpleNamespace(name="Stadtkapelle Beispielstadt e.V.", logo_path=None)

    page = render(
        '{% extends "print/base.html" %}'
        '{% from "print/_sheet_head.html" import sheet_head with context %}'
        "{% block content %}"
        '{{ sheet_head(group, "", "Schichtplan", variant="letterhead") }}'
        "{% endblock %}",
        group=group,
        design_url="/d.css",
    )

    assert 'class="event"' not in page and '<header class="letterhead">' in page
