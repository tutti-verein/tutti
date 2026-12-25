# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the checker the route sweep reads its pages with (``tests/markup.py``, #1103).

A checker that finds nothing looks like a clean page, so every fault it knows is shown to it once.
"""

import pytest

from tests.markup import faults_of

PAGE = "<html><head>{title}</head><body>{body}</body></html>"
OWN = "<title>Termine · Kapelle · Tutti</title>"


def faults(body: str = "", title: str = OWN, **more: bool) -> list[str]:
    """Checks a small whole page of the group "Kapelle".

    :param body: Markup of the page.
    :param title: Its title element.
    :param more: Further arguments of ``faults_of``.
    :return: What the checker found.
    """
    return faults_of(PAGE.format(title=title, body=body), "Kapelle", **more)


@pytest.mark.parametrize(
    "body",
    [
        '<button type="button"><i class="bi bi-pencil"></i></button>',
        '<button type="button"><span aria-hidden="true">x</span></button>',
        '<button type="button" aria-labelledby="gone"></button>',
        '<a href="/x"><img src="x.png" alt=""></a>',
        '<input name="amount">',
        '<label>Betrag</label><input id="amount" name="amount">',
        '<select name="kind"><option>Probe</option></select>',
    ],
)
def test_a_control_without_a_name_is_found(body: str) -> None:
    """An icon alone, a missing reference or a label that names nothing is no name."""
    (fault,) = faults(body)

    assert fault.startswith("without a name: line 1")


@pytest.mark.parametrize(
    "body",
    [
        '<button type="button">Speichern</button>',
        '<button type="button" aria-label="Bearbeiten"><i class="bi bi-pencil"></i></button>',
        '<h2 id="head">Kasse</h2><button type="button" aria-labelledby="head"></button>',
        '<a href="/x"><img src="x.png" alt="Logo"></a>',
        '<label for="amount">Betrag</label><input id="amount" name="amount">',
        '<label>Betrag <input name="amount"></label>',
        '<input type="hidden" name="token">',
    ],
)
def test_a_named_control_is_no_fault(body: str) -> None:
    """Every way the templates name a control counts."""
    assert faults(body) == []


def test_a_repeated_or_empty_id_is_found() -> None:
    """Two elements with one id break labels and anchors."""
    assert faults('<p id="a"></p><p id="b"></p><p id="a"></p>') == ["repeated id: 'a'"]
    assert faults('<p id=""></p>') == ["repeated id: ''"]


@pytest.mark.parametrize(
    "title", ["", "<title></title>", "<title>Tutti</title>", "<title>Kapelle · Tutti</title>"]
)
def test_a_whole_page_without_a_title_of_its_own_is_found(title: str) -> None:
    """No title at all is a fault like one that several pages share."""
    (fault,) = faults(title=title)

    assert fault.startswith("without a title of its own")


def test_the_start_page_and_a_part_need_no_title_of_their_own() -> None:
    """The start page is called like the group, a part htmx loads stands in a page with a title."""
    assert faults(title="<title>Kapelle · Tutti</title>", start_page=True) == []
    assert faults(title="", start_page=True) != []
    assert faults_of("<p>Teil</p>", "Kapelle") == []
