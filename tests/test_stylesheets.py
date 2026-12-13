# SPDX-License-Identifier: AGPL-3.0-or-later
"""Checks that every CSS class used in a template is defined by one of the stylesheets.

Since Tailwind is gone, a class that no stylesheet defines does nothing and goes unnoticed. This
catches a typo, a class left over from the old utilities, or a Bootstrap class that does not exist.
"""

import re
from pathlib import Path

PACKAGE = Path(__file__).parent.parent / "src" / "tutti"
STATIC = PACKAGE / "static"
VENDOR_STYLESHEETS = (
    STATIC / "vendor" / "bootstrap" / "bootstrap.min.css",
    STATIC / "vendor" / "bootstrap-icons" / "bootstrap-icons.min.css",
)
# Classes that only JavaScript or the tests look for and that need no rule
HOOK_CLASSES = {"nw-entry"}
CSS_CLASS = re.compile(r"\.(-?[a-zA-Z_][\w-]*)")
CLASS_ATTRIBUTE = re.compile(r'class="([^"]*)"')
JINJA = re.compile(r"\{\{.*?\}\}|\{%.*?%\}")


def defined_classes() -> set[str]:
    """Collects the class names that the own and the vendored stylesheets define.

    :return: Names without the leading dot.
    """
    stylesheets = [*(STATIC / "css").glob("*.css"), *VENDOR_STYLESHEETS]
    return {name for sheet in stylesheets for name in CSS_CLASS.findall(sheet.read_text())}


def template_classes() -> dict[str, set[str]]:
    """Collects the class names written in the templates of the core and of all modules.

    Parts built by Jinja are cut out. A name that ends in a dash is the fixed start of a name
    completed by Jinja (``bi-`` plus an icon, ``nw-toast-`` plus a level) and is skipped.

    :return: Template paths per class name.
    """
    used: dict[str, set[str]] = {}
    for template in sorted(PACKAGE.rglob("*.html")):
        if "vendor" in template.parts:
            continue
        for attribute in CLASS_ATTRIBUTE.findall(template.read_text()):
            for name in JINJA.sub(" ", attribute).split():
                if not name.endswith("-"):
                    used.setdefault(name, set()).add(str(template.relative_to(PACKAGE)))
    return used


def test_every_class_in_the_templates_is_defined_by_a_stylesheet() -> None:
    """A class without a rule is a leftover or a typo."""
    defined = defined_classes() | HOOK_CLASSES

    undefined = {
        name: sorted(paths) for name, paths in template_classes().items() if name not in defined
    }

    assert undefined == {}


def test_progress_bar_track_and_fill_use_the_color_tokens() -> None:
    """Without an own track the browser draws a light one, which stands out in dark mode (#181)."""
    css = (STATIC / "css" / "layout.css").read_text()

    for selector in (
        ".nw-progress",
        ".nw-progress::-webkit-progress-bar",
        ".nw-progress::-webkit-progress-value",
        ".nw-progress::-moz-progress-bar",
    ):
        rule = re.search(re.escape(selector) + r" \{([^}]*)\}", css)
        assert rule is not None, selector
        assert re.search(r"(?<![-\w])background:\s*var\(--nw-", rule.group(1)), selector


def test_sidebar_list_column_may_shrink_so_long_names_get_an_ellipsis() -> None:
    """An `auto` grid column grows with a long group name and overflows the sidebar (#180)."""
    css = (STATIC / "css" / "layout.css").read_text()

    rule = re.search(r"\.nw-side-list \{([^}]*)\}", css)
    assert rule is not None
    assert "grid-template-columns: minmax(0, 1fr)" in rule.group(1)


def test_sidebar_blocks_below_the_navigation_shrink_and_the_navigation_keeps_a_minimum() -> None:
    """The open administration or user menu must not squeeze the navigation away (#315)."""
    css = (STATIC / "css" / "layout.css").read_text()

    # Every rule of a selector counts: a second rule further down caused the bug
    for selector in (r"\.nw-side-admin", r"\.nw-sidebar-foot"):
        rules = [m.group(1) for m in re.finditer(r"(?m)^\s*" + selector + r" \{([^}]*)\}", css)]
        assert rules, selector
        for rule in rules:
            assert "flex: none" not in rule, selector
            assert "max-height" not in rule, selector
        assert any("min-height:" in rule for rule in rules), selector

    bodies = [m.group(1) for m in re.finditer(r"(?m)^\s*\.nw-sidebar-body \{([^}]*)\}", css)]
    assert any(re.search(r"min-height:\s*min\(", body) for body in bodies)


def test_close_cross_has_the_touch_target_size_everywhere() -> None:
    """The ``.btn-close`` of modals, toasts and alerts is --nw-touch square (#788), not 32 px."""
    css = (STATIC / "css" / "layout.css").read_text()

    rule = re.search(r"(?m)^\.btn-close \{([^}]*)\}", css)
    assert rule is not None
    assert "width: var(--nw-touch)" in rule.group(1)
    assert "height: var(--nw-touch)" in rule.group(1)
    assert "padding: 0" in rule.group(1)
    # Bootstrap's own padding rules for the headers would add to the size again
    for selector in (r"\.modal-header \.btn-close", r"\.alert-dismissible \.btn-close"):
        header_rule = re.search(selector + r"[^{]*\{([^}]*)\}", css)
        assert header_rule is not None, selector
        assert "padding: 0" in header_rule.group(1), selector
    # The dark-mode inversion stays with Bootstrap's filter variable
    assert "--bs-btn-close-filter" not in css


def test_print_scroll_container_scrolls_only_on_narrow_screens() -> None:
    """A wide print table scrolls on a phone; paper and wide screens keep it unclipped (#689)."""
    css = (STATIC / "css" / "print.css").read_text()

    rule = re.search(
        r"@media screen and \(max-width: 800px\) \{\s*\.table-scroll \{([^}]*)\}\s*\}", css
    )
    assert rule is not None
    assert "overflow-x: auto" in rule.group(1)
    # The sheet itself must not clip, otherwise the head of the sheet scrolls away with the table
    assert not re.search(r"\.shift-sheet[^{]*\{[^}]*overflow", css)
