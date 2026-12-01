# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guards for the htmx configuration in ``base.html``, which must fit the CSP (no inline styles)."""

import json
import re
from pathlib import Path

BASE_HTML = Path(__file__).parent.parent / "src/tutti/templates/base.html"


def _htmx_config() -> dict[str, object]:
    """Reads the JSON of the ``htmx-config`` meta element.

    :return: The configuration htmx reads at start.
    """
    match = re.search(r"<meta name=\"htmx-config\" content='([^']*)'>", BASE_HTML.read_text())
    assert match, "base.html has no htmx-config meta element"
    return json.loads(match.group(1))


def test_swap_does_not_copy_style_attributes() -> None:
    """A resized textarea carries a style attribute; copying it breaks the CSP (#271)."""
    settled = _htmx_config()["attributesToSettle"]

    assert "style" not in settled
    assert "class" in settled


def test_htmx_adds_no_indicator_styles_and_no_eval() -> None:
    """Its own style element and eval are both forbidden by the CSP."""
    config = _htmx_config()

    assert config["includeIndicatorStyles"] is False
    assert config["allowEval"] is False
