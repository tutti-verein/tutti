# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for the languages of interface and API (#559).

The catalog tests keep ``locale/en/*.po`` complete: every text marked in code or templates needs
an English translation, and no translation may outlive its German text. The other tests cover
how a request finds its language, the language menu, formats and the ``lang`` of the page.
"""

import re
from datetime import date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti import i18n, i18n_tools
from tutti.config import Settings
from tutti.i18n_tools import as_po, missing, unused
from tutti.models import Role

# Both catalog tests read every file of the package (8 s each); the search runs once per worker and
# both use its result (#891). The code does not change during a run.
cached_extract = cache(i18n_tools.extract)
# One worker for both, so they meet in the same cache
CATALOG = pytest.mark.xdist_group("i18n_catalog")


@CATALOG
def test_every_marked_text_has_an_english_translation(monkeypatch: pytest.MonkeyPatch) -> None:
    """A marked text without English shows German in the English interface."""
    monkeypatch.setattr(i18n_tools, "extract", cached_extract)
    entries = missing()

    assert not entries, (
        "Englisch fehlt für diese Texte. In die .po-Datei des Bereichs unter "
        "src/tutti/locale/en/ eintragen (python -m tutti.i18n_tools):\n\n" + as_po(entries)
    )


@CATALOG
def test_no_translation_outlives_its_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """A translation whose German text left the code is noise for the next translator."""
    monkeypatch.setattr(i18n_tools, "extract", cached_extract)
    assert unused() == []


def test_catalogs_must_agree(tmp_path: Path) -> None:
    """Two files that translate the same text differently are refused at load."""
    english = tmp_path / "en"
    english.mkdir()
    (english / "a.po").write_text('msgid "Hell"\nmsgstr "Light"\n')
    (english / "b.po").write_text('msgid "Hell"\nmsgstr "Bright"\n')

    with pytest.raises(ValueError, match="verschieden"):
        i18n.read_catalogs("en", tmp_path)


@pytest.mark.parametrize(
    ("chosen", "header", "default", "expected"),
    [
        (None, None, "de", "de"),
        (None, None, "en", "en"),
        (None, "en-GB,en;q=0.9", "de", "en"),
        (None, "fr-FR,fr;q=0.9,en;q=0.5", "de", "en"),
        (None, "fr-FR,es;q=0.8", "en", "en"),
        (None, "de;q=0.2,en;q=0.8", "de", "en"),
        (None, "en;q=0", "de", "de"),
        ("de", "en-US", "en", "de"),
        ("en", "de-DE", "de", "en"),
        ("xx", "de-DE", "en", "de"),
    ],
)
def test_language_order(chosen, header, default, expected) -> None:
    """Menu before browser before DEFAULT_LANGUAGE; unknown values are ignored."""
    assert i18n.choose_language(chosen, header, default) == expected


def test_gettext_follows_the_language() -> None:
    """German returns the id, English the translation, plurals pick their form."""
    assert i18n.gettext("Abmelden") == "Abmelden"
    token = i18n.set_language("en")
    try:
        assert i18n.gettext("Abmelden") == "Log out"
        assert i18n.gettext("Kein bekannter Text") == "Kein bekannter Text"
        assert str(i18n.lazy_gettext("Abmelden")) == "Log out"
    finally:
        i18n.reset_language(token)
    assert str(i18n.lazy_gettext("Abmelden")) == "Abmelden"


@pytest.mark.parametrize(
    ("language", "expected"),
    [
        (
            "de",
            [
                "Gegenstand ausgeben",
                "Gegenstände ausgeben",
                "Gegenstand",
                "Gegenstände",
                "Notensatz ausleihen",
                "Notensätze ausleihen",
                "Notensatz",
                "Notensätze",
            ],
        ),
        (
            "en",
            [
                "Issue item",
                "Issue items",
                "item",
                "items",
                "Lend score set",
                "Lend score sets",
                "score set",
                "score sets",
            ],
        ),
    ],
)
def test_loan_headings_are_whole_phrases(language: i18n.Language, expected: list[str]) -> None:
    """English writes "Issue item", not the German order "Item issue" turned round (#580)."""
    from tutti.modules.inventar.loans import LOAN_KIND as ITEMS
    from tutti.modules.noten.loans import LOAN_KIND as SCORES

    token = i18n.set_language(language)
    try:
        shown = [
            text
            for kind in (ITEMS, SCORES)
            for text in (
                kind.issue_heading(),
                kind.issue_heading(several=True),
                str(kind.label_in_text),
                kind.objects_in_text(),
            )
        ]
    finally:
        i18n.reset_language(token)

    assert shown == expected


def test_a_loan_kind_needs_its_phrases() -> None:
    """A kind without whole phrases does not start: label and verb are never joined (#580)."""
    from tutti.loans.kinds import LoanKind

    with pytest.raises(TypeError, match="issue_title"):
        LoanKind(  # type: ignore[call-arg]
            key="test.thing", label="Ding", permission="test.lend", describe=lambda *_: {}
        )


def test_formats_follow_the_language() -> None:
    """Dates and numbers are written as the language writes them."""
    day, moment = date(2026, 12, 7), datetime(2026, 12, 7, 14, 30)
    assert (i18n.format_day(day), i18n.format_moment(moment)) == ("07.12.2026", "07.12.2026, 14:30")
    assert i18n.format_day_month(day) == "07.12."
    assert i18n.format_number(1234.5, 2) == "1.234,50"
    assert i18n.format_money_grouped(Decimal("-1250.5"), 0) == "-1.250 €"
    token = i18n.set_language("en")
    try:
        assert i18n.format_day(day) == "Dec 7, 2026"
        assert i18n.format_moment(moment).replace(" ", " ") == "Dec 7, 2026, 2:30 PM"
        assert i18n.format_day_month(day) == "Dec 7"
        assert i18n.format_number(1234.5, 2) == "1,234.50"
        assert i18n.format_money_grouped(Decimal("1250.5")) == "€1,250.50"
        assert i18n.format_money_grouped(Decimal("-1251"), 0) == "-€1,251"
    finally:
        i18n.reset_language(token)


def logged_in_member(client: TestClient, settings: Settings, db: Session) -> str:
    """Logs a member of a new group in.

    :param client: Test client.
    :param settings: Settings of the app under test.
    :param db: Database session of the test.
    :return: Path of the group's start page.
    """
    group = make_group(db, "beispiel")
    user = make_user(db)
    add_member(db, group, user, Role.MEMBER)
    log_in(client, user, settings)
    return "/g/beispiel"


def test_browser_language_decides_without_a_choice(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """An English browser gets the English menu and ``lang="en"``."""
    path = logged_in_member(client, settings, db_session)
    # The request without a header must meet no menu choice and the German installation default
    # (#818), whatever an earlier test or the runner's environment left behind
    client.cookies.delete(i18n.LANGUAGE_COOKIE)
    assert settings.default_language == "de"

    german = client.get(path).text
    english = client.get(path, headers={"Accept-Language": "en-US,en;q=0.9"}).text

    assert '<html lang="de"' in german and "Abmelden" in german
    assert '<html lang="en"' in english and "Log out" in english


def test_default_language_of_the_installation(
    app: FastAPI, client: TestClient, settings: Settings, db_session: Session
) -> None:
    """DEFAULT_LANGUAGE=en serves English to a browser that names no supported language."""
    app.state.settings = settings.model_copy(update={"default_language": "en"})
    path = logged_in_member(client, settings, db_session)

    page = client.get(path, headers={"Accept-Language": "fr-FR"}).text

    assert '<html lang="en"' in page


def test_menu_choice_wins_and_auto_returns_to_the_browser(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The menu sets a cookie that beats the browser; "auto" removes it again."""
    path = logged_in_member(client, settings, db_session)

    response = client.post(
        "/language", data={"language": "en", "next": path}, follow_redirects=False
    )
    assert response.status_code == 303
    assert response.headers["location"] == path
    page = client.get(path, headers={"Accept-Language": "de-DE"}).text
    assert '<html lang="en"' in page
    assert 'name="language" value="en" title="English" aria-pressed="true"' in page

    client.post("/language", data={"language": "auto", "next": path})
    assert '<html lang="de"' in client.get(path, headers={"Accept-Language": "de-DE"}).text


def test_unknown_language_is_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """Only auto, de and en are accepted."""
    logged_in_member(client, settings, db_session)

    assert client.post("/language", data={"language": "fr"}).status_code == 422


def test_answers_name_their_language(client: TestClient) -> None:
    """``Content-Language`` tells the native apps which language the texts are in."""
    response = client.get("/health", headers={"Accept-Language": "en"})

    assert response.headers["content-language"] == "en"
    assert "Accept-Language" in response.headers["vary"]
    assert client.get("/health").headers["content-language"] == "de"


def test_no_template_hides_the_translation_function() -> None:
    """``{% set _ = … %}`` replaces ``_`` and breaks every text after it in the template."""
    templates = Path(i18n.__file__).parent
    hiding = [
        str(path.relative_to(templates))
        for path in templates.rglob("*.html")
        if re.search(r"{%-?\s*set\s+_\s*=", path.read_text())
    ]

    assert hiding == []


def test_no_template_writes_a_date_the_german_way() -> None:
    """Pages show days with ``date_de`` or ``day_month``, which follow the language (#1103)."""
    package = Path(i18n.__file__).parent
    fixed = [
        f"{path.relative_to(package)}:{number}"
        for path in sorted(package.rglob("*.html"))
        for number, line in enumerate(path.read_text().splitlines(), start=1)
        if re.search(r"""strftime\(\s*["']%d""", line)
    ]

    assert fixed == []


def test_path_narrows_the_missing_texts(monkeypatch, capsys) -> None:
    """``--path`` keeps texts below the folder, templates included, and nothing else."""
    from tutti import i18n_tools

    found = [
        i18n_tools.Marked("A", "", "", "modules/inventar/templates/inventory/scan.html:3"),
        i18n_tools.Marked("B", "", "", "modules/inventar/loans.py:9"),
        i18n_tools.Marked("C", "", "", "modules/noten/loans.py:4"),
    ]
    monkeypatch.setattr(i18n_tools, "missing", lambda: found)
    package = i18n_tools.PACKAGE_DIR

    assert i18n_tools.main(["--path", str(package / "modules/inventar/templates")]) == 1
    assert 'msgid "A"' in capsys.readouterr().out
    i18n_tools.main(["--path", str(package / "modules/inventar")])
    assert [line for line in capsys.readouterr().out.splitlines() if "msgid" in line] == [
        'msgid "A"',
        'msgid "B"',
    ]
    assert i18n_tools.main(["--path", str(package / "admin")]) == 0


def test_api_ignores_the_menu_cookie(client: TestClient) -> None:
    """Only ``Accept-Language`` picks the language of the API; the cookie is for the web pages."""
    client.cookies.set(i18n.LANGUAGE_COOKIE, "en")

    assert client.get("/api/v1/ping").headers["content-language"] == "de"
    assert client.get("/health").headers["content-language"] == "en"
