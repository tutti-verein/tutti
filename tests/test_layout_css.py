# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guards for rules of ``layout.css`` that a browser test showed to be needed."""

import re
from pathlib import Path

from tutti.models.register import HonourIssuer
from tutti.palette import ACCENTS
from tutti.theme import NEUTRAL_DARK, NEUTRAL_LIGHT, accent_tokens, contrast

LAYOUT_CSS = Path(__file__).parent.parent / "src/tutti/static/css/layout.css"


def test_scrollbar_track_is_always_there_so_pages_do_not_jump() -> None:
    """Without it a page that scrolls sits 7.5 px further left than a short one (#64)."""
    assert "html { overflow-y: scroll; }" in LAYOUT_CSS.read_text()


def test_profile_head_breaks_a_too_long_address_part_instead_of_overflowing_the_card() -> None:
    """Safety net behind the break hints after @ and dots: too long a part breaks too (#81)."""
    assert ".nw-profile-head .nw-grow small { overflow-wrap: anywhere; }" in LAYOUT_CSS.read_text()


def test_upload_forms_wrap_the_button_below_the_field_on_phones() -> None:
    """The file field asks for room first, so the button wraps on a narrow screen (#67)."""
    assert ".nw-inline .nw-grow { flex: 1 1 260px; }" in LAYOUT_CSS.read_text()


def test_button_rows_count_only_visible_children_and_state_the_exclusions_once() -> None:
    """Hidden inputs and ``noscript`` must not make one button a pair (#644)."""
    css = LAYOUT_CSS.read_text()
    visible = ':not(noscript, input[type="hidden"], template)'

    assert f":has(> :nth-child(2 of {visible}))" in css
    assert f":nth-child(odd of {visible}):nth-last-child(1 of {visible})" in css
    assert css.count(".nw-actions:not(.nw-actions-flat,") == 1
    assert "> :is(form, .dropdown, .nw-retire-blocked) > .btn" in css


def test_single_button_row_and_page_head_span_the_full_width_on_phones() -> None:
    """A lone button fills the width too, icon-only ones stay small, the page head stacks (#675)."""
    css = LAYOUT_CSS.read_text()
    visible = ':not(noscript, input[type="hidden"], template)'
    phone = css.split("@media (max-width: 575.98px) {", 1)[1].split(".nw-crumbs {", 1)[0]

    # One visible child that is a button (or wraps one) joins the grid, in two flat branches ...
    single = ":not(.nw-icon-btn, [aria-label])"
    assert f":has(> .btn:nth-child(1 of {visible}):nth-last-child(1 of {visible}){single})" in phone
    assert f":nth-last-child(1 of {visible}) > .btn:not(.nw-icon-btn, [aria-label]))" in phone
    # ... and an icon-only button (marker class or aria-label) is left out, without a nested :has()
    assert ".nw-icon-btn, .btn[aria-label]:has(" not in phone
    # The exclusions of #644 stay a single list
    assert css.count(".nw-actions:not(.nw-actions-flat,") == 1
    # Page head: title block above, actions below at full width
    assert ".nw-page-head {\n    flex-direction: column;\n    align-items: stretch;" in phone
    assert ".nw-page-head > .btn:not(.nw-icon-btn," in phone
    # Nothing of this applies from 576 px on
    assert ".nw-page-head {\n    flex-direction: column" not in css.split(".nw-crumbs {", 1)[1]


def has_arguments(css: str) -> list[str]:
    """Return the text between the parentheses of every ``:has(`` in a stylesheet.

    @param css stylesheet text
    @return one string per ``:has(`` occurrence, parentheses balanced
    """
    found = []
    for match in re.finditer(r":has\(", css):
        depth, end = 1, match.end()
        while depth and end < len(css):
            depth += {"(": 1, ")": -1}.get(css[end], 0)
            end += 1
        found.append(css[match.end() : end - 1])
    return found


def test_has_is_never_nested_in_has() -> None:
    """A browser drops a selector branch with ``:has()`` inside ``:has()`` silently (#675)."""
    nested = [argument for argument in has_arguments(LAYOUT_CSS.read_text()) if ":has(" in argument]
    assert nested == []


BOOTSTRAP_CSS = Path(__file__).parent.parent / "src/tutti/static/vendor/bootstrap/bootstrap.min.css"
DARK_SURFACES = [
    NEUTRAL_DARK["bg"],
    NEUTRAL_DARK["bg-2"],
    NEUTRAL_DARK["surface"],
    NEUTRAL_DARK["bg-3"],
]


LIGHT_SURFACES = [
    NEUTRAL_LIGHT["bg"],
    NEUTRAL_LIGHT["bg-2"],
    NEUTRAL_LIGHT["surface"],
    NEUTRAL_LIGHT["bg-3"],
]


def color_token(name: str, mode: str) -> str:
    """Return the colour a token of ``layout.css`` has in one mode.

    :param name: Name of the custom property, e.g. ``--nw-danger-text``.
    :param mode: ``light`` or ``dark``.
    :return: The colour as ``#rrggbb``; a Bootstrap emphasis colour is looked up in Bootstrap.
    """
    selector = r":root, \[data-bs-theme=light\]" if mode == "light" else r"\n\[data-bs-theme=dark\]"
    value = re.search(selector + r" \{[^}]*" + name + r": ([^;]+);", LAYOUT_CSS.read_text())
    assert value is not None, f"{name} is not set for {mode}"
    if value[1].startswith("var(--bs-"):
        # Bootstrap defines the emphasis colours twice, the light one first and the dark one second
        found = re.findall(value[1][4:-1] + r":(#[0-9a-f]{6})", BOOTSTRAP_CSS.read_text())
        return found[0 if mode == "light" else 1]
    return value[1]


def test_outline_buttons_and_code_read_with_wcag_aa_contrast_in_both_modes() -> None:
    """Bootstrap's own colours are below 4.5:1, dark on every page (#80), light in boxes (#1103).

    ``layout.css`` points the buttons at tokens instead, and each token reaches 4.5:1 on every
    surface of its mode; the accent does so for every accent an app can choose.
    """
    css = LAYOUT_CSS.read_text()
    tokens = {
        "primary": "--nw-accent-text",
        "secondary": "--nw-text-muted",
        "success": "--nw-success-text",
        "danger": "--nw-danger-text",
    }
    for button, token in tokens.items():
        assert f"\n.btn-outline-{button} {{\n  --bs-btn-color: var({token});" in css

    for mode, surfaces in (("light", LIGHT_SURFACES), ("dark", DARK_SURFACES)):
        neutral = NEUTRAL_LIGHT if mode == "light" else NEUTRAL_DARK
        colors = {
            name: color_token(name, mode)
            for name in ("--nw-success-text", "--nw-danger-text", "--bs-code-color")
        }
        colors["--nw-text-muted"] = neutral["text-muted"]
        for accent in ACCENTS:
            colors[accent.key] = getattr(accent_tokens(accent), f"text_{mode}")
        weak = {
            (name, surface): round(contrast(color, surface), 2)
            for name, color in colors.items()
            for surface in surfaces
            if contrast(color, surface) < 4.5
        }
        assert weak == {}, mode


def test_every_issuer_of_an_honour_has_a_readable_badge_of_its_own() -> None:
    """The badge of each issuer has its own colours with at least 6:1 in both modes (#1412)."""
    css = LAYOUT_CSS.read_text()
    for mode in ("light", "dark"):
        fills = set()
        for issuer in HonourIssuer:
            token = f"--nw-issuer-{issuer.value}"
            rule = f".nw-badge.nw-issuer-{issuer.value} {{ background: var({token}-bg); "
            assert f"{rule}color: var({token}-fg); }}" in css
            fill, text = color_token(f"{token}-bg", mode), color_token(f"{token}-fg", mode)
            assert contrast(text, fill) >= 6, (issuer, mode)
            fills.add(fill)
        assert len(fills) == len(HonourIssuer), mode


def test_the_message_at_a_field_has_the_colour_of_danger_text() -> None:
    """Bootstrap's own red has 4.05:1 on a card in light mode (#1264)."""
    css = LAYOUT_CSS.read_text()
    assert css.count("--bs-form-invalid-color: var(--nw-danger-text);") == 2
    assert "color:var(--bs-form-invalid-color)" in BOOTSTRAP_CSS.read_text()


def test_labels_of_a_fixed_role_are_not_faded() -> None:
    """Bootstrap halves the opacity of the label of a disabled box, which is too pale to read."""
    css = LAYOUT_CSS.read_text()
    rule = ".nw-permissions .form-check-input:disabled ~ .form-check-label { opacity: 1; }"
    assert rule in css


def test_status_buttons_of_a_row_keep_their_distance_to_the_text() -> None:
    """``.nw-row form`` sets no margin; the rule of the buttons must weigh more (#1103)."""
    css = LAYOUT_CSS.read_text()
    assert ".nw-row form { margin: 0; }" in css
    assert ".nw-row .nw-status-buttons { margin-top: 8px; }" in css


def test_button_of_a_counted_entry_keeps_the_padding_of_a_button() -> None:
    """It has a tone of its own in the box (#901), the text must not touch its edge (#1103)."""
    rule = re.search(r"\n\.nw-count-more \{([^}]*)\}", LAYOUT_CSS.read_text())
    assert rule is not None and "padding" not in rule[1]


def test_buttons_are_as_tall_as_form_fields() -> None:
    """A button next to a field in one row must not be shorter than the field (#86)."""
    css = LAYOUT_CSS.read_text()
    assert ".btn { min-height: var(--nw-touch); }" in css
    assert ".form-control, .form-select { min-height: var(--nw-touch); }" in css


def test_section_head_children_may_shrink_so_the_project_page_does_not_overflow() -> None:
    """Without ``min-width: 0`` the project page is 13 px too wide at 360 px (#636)."""
    css = LAYOUT_CSS.read_text()
    assert ".nw-section-head > :not(h2) { min-width: 0; }" in css
    assert ".nw-section-head h2 { margin: 0; flex: 1 1 0; min-width: min-content; }" in css


def test_file_selector_button_fills_the_height_of_the_file_field() -> None:
    """Without it a white strip shows below the grey browser button in the field (#89)."""
    css = LAYOUT_CSS.read_text()
    assert ".form-control[type=file] { padding-block: 0; }" in css
    assert "height: calc(var(--nw-touch) - 2px);" in css


def test_table_frame_contains_absolutely_positioned_cell_content() -> None:
    """Without ``position: relative`` a hidden label widens the shift day view to 1430 px (#639)."""
    assert ".nw-table { position: relative; " in LAYOUT_CSS.read_text()


def test_overflowing_tab_rows_fade_their_edges_and_the_script_sets_the_hooks() -> None:
    """The day strip shows by a fade that it scrolls; sidebar.js toggles the classes (#650)."""
    css = LAYOUT_CSS.read_text()
    script = (LAYOUT_CSS.parent.parent / "js/sidebar.js").read_text()

    assert ".nw-area-tabs.nw-fade-start" in css
    assert ".nw-area-tabs.nw-fade-end" in css
    assert '"nw-fade-start"' in script
    assert '"nw-fade-end"' in script
    assert "htmx:afterSwap" in script


def test_shift_grid_fades_like_the_day_strip() -> None:
    """The sideways scrolling shift grid carries the fade marker (#650)."""
    css = LAYOUT_CSS.read_text()
    script = (LAYOUT_CSS.parent.parent / "js/sidebar.js").read_text()
    template = (
        LAYOUT_CSS.parents[2] / "modules/organisation/templates/organisation/shifts.html"
    ).read_text()

    assert ".nw-fade-scroll.nw-fade-start" in css
    assert ".nw-fade-scroll.nw-fade-end" in css
    assert ".nw-fade-scroll" in script
    assert 'class="nw-table nw-shift-grid nw-fade-scroll"' in template


def test_every_button_size_uses_the_same_corner_radius() -> None:
    """Small and large buttons and fields round their corners like normal ones (#675)."""
    css = LAYOUT_CSS.read_text()
    assert "--bs-border-radius-sm: var(--nw-radius);" in css
    assert "--bs-border-radius-lg: var(--nw-radius);" in css


def test_closed_phone_drawer_is_hidden_from_focus_and_script_moves_focus() -> None:
    """The closed phone drawer takes no Tab stops; focus moves in and back (#741)."""
    css = LAYOUT_CSS.read_text()
    script = (LAYOUT_CSS.parent.parent / "js/sidebar.js").read_text()
    phone = css[css.index("/* Phone: top bar and drawer */") :]
    phone = phone[: phone.index("@media (prefers-reduced-motion")]

    closed = re.search(r"\n  \.nw-sidebar \{(.*?)\n  \}", phone, re.S)
    assert closed and "visibility: hidden;" in closed.group(1)
    assert "visibility 0s linear 0.2s" in closed.group(1)
    open_rule = 'html[data-nw-drawer="open"] .nw-sidebar { transform: none; visibility: visible;'
    assert open_rule in phone
    assert "close.focus()" in script
    assert "opener.focus()" in script


def test_inner_scroll_areas_do_not_chain_the_scroll_to_the_page() -> None:
    """Sidebar, offcanvas, modal and menus keep the scroll to themselves (#775)."""
    css = LAYOUT_CSS.read_text()
    match = re.search(r"([^{}]*)\{\s*overscroll-behavior-y: contain;\s*\}", css)
    assert match, "no overscroll-behavior-y: contain rule"
    head = re.sub(r"/\*.*?\*/", "", match.group(1), flags=re.S)
    selectors = {part.strip() for part in head.split(",")}
    expected = (
        ".nw-sidebar-body",
        ".nw-sidebar-foot",
        ".nw-side-admin",
        ".offcanvas",
        ".offcanvas-body",
        ".modal",
        ".modal-dialog-scrollable .modal-body",
    )
    for selector in expected:
        assert selector in selectors
