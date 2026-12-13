# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the Markdown rendering of free texts (#594): safe output, lists, links."""

from markupsafe import Markup

from tutti.markdown_text import plain_text, render_markdown
from tutti.templating import templates


def test_html_in_the_source_is_escaped() -> None:
    """Scripts and tags in the text appear as text."""
    html = render_markdown("<script>alert(1)</script> <b>fett</b>")

    assert "<script>" not in html
    assert "&lt;script&gt;" in html
    assert "<b>" not in html


def test_lists_and_emphasis_are_rendered() -> None:
    """Lists and emphasis become HTML."""
    html = render_markdown("- eins\n- **zwei**\n\n1. a\n2. b")

    assert "<ul>" in html
    assert "<li><strong>zwei</strong></li>" in html
    assert "<ol>" in html


def test_only_http_https_and_mailto_links_are_kept() -> None:
    """Other schemes stay plain text, kept links get rel noopener nofollow."""
    html = render_markdown(
        "[a](javascript:alert(1)) [b](data:text/html,x) [c](https://example.org) "
        "[d](mailto:a@example.org) [e](/intern)"
    )

    assert '<a href="javascript' not in html
    assert 'href="data:' not in html
    assert 'href="https://example.org" rel="noopener nofollow"' in html
    assert 'href="mailto:a@example.org" rel="noopener nofollow"' in html
    assert 'href="/intern"' not in html


def test_images_and_tables_stay_text() -> None:
    """Images do not load, tables are not rendered."""
    html = render_markdown("![x](https://example.org/x.png)\n\n|a|b|\n|-|-|\n|1|2|")

    assert "<img" not in html
    assert "<table" not in html


def test_empty_text_gives_empty_markup() -> None:
    """None and the empty string render nothing."""
    assert render_markdown(None) == Markup("")
    assert render_markdown("") == Markup("")


def test_filter_is_registered_and_output_not_escaped_twice() -> None:
    """The Jinja filter ``markdown`` returns markup."""
    template = templates.env.from_string("{{ text|markdown }}")

    assert template.render(text="*a*") == "<p><em>a</em></p>\n"


def test_plain_text_drops_the_signs_but_keeps_the_words() -> None:
    """Headings, list points, emphasis, code and links lose their syntax; the words stay."""
    text = "# Beschlüsse\n\n- **Zelt** bestellen\n- _Plakate_ mit `Logo`\n1. [Programm](https://example.org)"

    assert plain_text(text).strip() == "Beschlüsse · Zelt bestellen · Plakate mit Logo · Programm"
    assert plain_text("Beitrag > 50 € und a_b").strip() == "Beitrag > 50 € und a_b"
