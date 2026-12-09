# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guards for rules of ``layout.css`` that a browser test showed to be needed."""

from pathlib import Path

from tutti.theme import NEUTRAL_DARK, contrast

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


BOOTSTRAP_CSS = Path(__file__).parent.parent / "src/tutti/static/vendor/bootstrap/bootstrap.min.css"
DARK_SURFACES = [NEUTRAL_DARK["bg"], NEUTRAL_DARK["bg-2"], NEUTRAL_DARK["bg-3"]]


def test_outline_buttons_read_with_wcag_aa_contrast_in_dark_mode() -> None:
    """Bootstrap keeps its light-mode button text in dark mode, 3.9:1 and below AA (#80).

    ``layout.css`` takes the muted text color and the danger emphasis color of dark mode instead,
    and both reach 4.5:1 on every dark surface.
    """
    css = LAYOUT_CSS.read_text()
    secondary = "[data-bs-theme=dark] .btn-outline-secondary {\n  --bs-btn-color: "
    danger = "[data-bs-theme=dark] .btn-outline-danger {\n  --bs-btn-color: "
    assert secondary + "var(--nw-text-muted);" in css
    assert danger + "var(--bs-danger-text-emphasis);" in css
    # Bootstrap defines the emphasis color twice, the light one first and the dark one second
    dark_danger = BOOTSTRAP_CSS.read_text().split("danger-text-emphasis:")[2][:7]
    for surface in DARK_SURFACES:
        assert contrast(NEUTRAL_DARK["text-muted"], surface) >= 4.5
        assert contrast(dark_danger, surface) >= 4.5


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
