# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for turning pasted text into the outline of a regulation (#752).

Only invented texts of an invented club; the parser reads plain text and touches no database.
"""

import time

from tutti.modules.ausschuss.bylaw_paste import parse_bylaw_text


def outline(text: str) -> list[tuple[str, str | None, list[tuple[str | None, str]]]]:
    """Parses a text and flattens the result for comparison.

    :param text: Pasted text.
    :return: ``(number, heading, [(paragraph number, text)])`` per section.
    """
    return [
        (section.number, section.heading, [(each.number, each.text) for each in section.paragraphs])
        for section in parse_bylaw_text(text).sections
    ]


def test_headings_in_the_line_and_in_the_next_line() -> None:
    """``§ 1 Name``, dash, dot and a heading on its own line all give number and heading."""
    text = (
        "§ 1 Name\n(1) Eins.\n§ 2 – Sitz\n(1) Zwei.\n§3. Zweck\n(1) Drei.\n"
        "§ 4\nMitglieder\n(1) Vier."
    )
    assert [(number, heading) for number, heading, _paragraphs in outline(text)] == [
        ("1", "Name"),
        ("2", "Sitz"),
        ("3", "Zweck"),
        ("4", "Mitglieder"),
    ]


def test_section_number_with_a_letter() -> None:
    """``§ 8a`` is a section of its own and does not count as a gap."""
    result = parse_bylaw_text("§ 8 Kasse\n(1) A.\n§ 8a Prüfung\n(1) B.\n§ 9 Ende\n(1) C.")
    assert [each.number for each in result.sections] == ["8", "8a", "9"]
    assert result.warnings == []


def test_numbered_paragraphs_in_both_styles() -> None:
    """``(1)`` and ``1.`` at the start of a line start paragraphs with their numbers."""
    assert outline("§ 1 Name\n(1) Erster Satz.\n2. Zweiter Satz.") == [
        ("1", "Name", [("1", "Erster Satz."), ("2", "Zweiter Satz.")])
    ]


def test_lists_become_markdown_lists_inside_the_paragraph() -> None:
    """``a)``, dashes and bullets are list items of the paragraph before them."""
    text = "§ 2 Ziele\n(1) Der Verein\na) pflegt Musik\n- fördert Jugend\n• hilft Mitgliedern"
    assert outline(text)[0][2] == [
        ("1", "Der Verein\n\n- a) pflegt Musik\n- fördert Jugend\n- hilft Mitgliedern")
    ]


def test_torn_lines_are_joined() -> None:
    """A hard line break inside a sentence becomes a space."""
    assert outline("§ 1 Name\n(1) Der Verein führt\nden Namen Stadtkapelle.")[0][2] == [
        ("1", "Der Verein führt den Namen Stadtkapelle.")
    ]


def test_hyphenation_closes_only_when_clear() -> None:
    """``Mit-`` + ``glied`` closes, ``Vorstands-`` + ``und`` and an upper case word stay."""
    paragraphs = outline(
        "§ 1 Name\n(1) Jedes Mit-\nglied zahlt, Vorstands-\nund Beiratsmitglieder, Ost-\nWest."
    )[0][2]
    assert paragraphs == [
        ("1", "Jedes Mitglied zahlt, Vorstands- und Beiratsmitglieder, Ost- West.")
    ]


def test_reference_inside_a_sentence_is_no_section() -> None:
    """``§ 5 Abs. 2 gilt …`` at the start of a line stays text."""
    result = parse_bylaw_text("§ 4 Wahl\n(1) Es gilt\n§ 5 Abs. 2 sinngemäß.")
    assert [each.number for each in result.sections] == ["4"]
    assert "§ 5 Abs. 2 sinngemäß." in result.sections[0].paragraphs[0].text


def test_page_numbers_stay_in_the_text() -> None:
    """A page number between two lines of a sentence is not guessed away."""
    text = "§ 1 Name\n(1) Der Verein führt\n3\nden Namen."
    assert outline(text)[0][2] == [("1", "Der Verein führt 3 den Namen.")]


def test_blank_line_after_a_sentence_starts_an_unnumbered_paragraph() -> None:
    """Text after a blank line and a full stop is a paragraph without number."""
    assert outline("§ 1 Name\nDer Verein heißt X.\n\nEr hat seinen Sitz in Y.")[0][2] == [
        (None, "Der Verein heißt X."),
        (None, "Er hat seinen Sitz in Y."),
    ]


def test_warnings_for_gaps_text_before_and_doubles() -> None:
    """Missing numbers, doubled numbers, empty sections and text before the first § are named."""
    text = "Satzung des Vereins\n§ 1 Name\n(1) A.\n§ 3 Sitz\n(1) B.\n§ 3 Zweck\n§ 2 Rest\n(1) C."
    warnings = parse_bylaw_text(text).warnings
    assert any(
        "Text vor dem ersten §" in each and "Satzung des Vereins" in each for each in warnings
    )
    assert "§ 2 fehlt." in warnings
    assert "§ 3 kommt doppelt vor." in warnings
    assert "§ 3 hat keinen Text." in warnings
    assert any("Nummernsprung" in each for each in warnings)


def test_paragraph_gap_is_a_warning() -> None:
    """A missing ``(2)`` in a section is reported."""
    warnings = parse_bylaw_text("§ 1 Name\n(1) A.\n(3) C.").warnings
    assert any("Absatz (2)" in each for each in warnings)


def test_text_without_sections() -> None:
    """Text without any ``§`` gives no sections and a warning."""
    result = parse_bylaw_text("Nur ein Satz ohne Gliederung.")
    assert result.sections == []
    assert any("kein Paragraph" in each for each in result.warnings)


def test_statute_with_fourteen_sections() -> None:
    """A statute of 14 sections pasted from a PDF comes out whole and without warnings."""
    names = [
        "Name und Sitz",
        "Zweck",
        "Mitgliedschaft",
        "Beiträge",
        "Rechte und Pflichten",
        "Organe",
        "Mitgliederversammlung",
        "Einberufung",
        "Vorstand",
        "Ausschuss",
        "Kassenprüfung",
        "Satzungsänderung",
        "Auflösung",
        "Inkrafttreten",
    ]
    lines = []
    for number, name in enumerate(names, start=1):
        lines += [
            f"§ {number} {name}",
            f"(1) Der erste Absatz von {name} wird durch ",
            "einen Umbruch zerrissen.",
        ]
        lines += ["(2) Ein zweiter Absatz:", "a) erstens", "b) zweitens", ""]
    result = parse_bylaw_text("\n".join(lines))
    assert result.warnings == []
    assert [each.number for each in result.sections] == [str(each) for each in range(1, 15)]
    assert [each.heading for each in result.sections] == names
    first = result.sections[0].paragraphs
    assert first[0].text == "Der erste Absatz von Name und Sitz wird durch einen Umbruch zerrissen."
    assert first[1].text == "Ein zweiter Absatz:\n\n- a) erstens\n- b) zweitens"


def test_a_huge_text_is_read_in_linear_time() -> None:
    """200 000 short lines in one paragraph, torn words included, stay far below a second each."""
    lines = ["§ 1 Name", "(1) Anfang des Mit-"] + ["glied und weiter"] * 200_000
    started = time.process_time()

    result = parse_bylaw_text("\n".join(lines))

    assert time.process_time() - started < 5
    text = result.sections[0].paragraphs[0].text
    assert text.startswith("Anfang des Mitglied und weiter glied und weiter")
    assert len(text) > 3_000_000


def test_torn_words_close_only_at_the_line_end() -> None:
    """A hyphen inside a line stays, a hyphen at the end before a lower case word closes."""
    result = parse_bylaw_text("§ 1 X\n(1) E-Mail und Vor-\nstand sowie Vorstands-\nund Beirat")

    assert (
        result.sections[0].paragraphs[0].text == "E-Mail und Vorstand sowie Vorstands- und Beirat"
    )
