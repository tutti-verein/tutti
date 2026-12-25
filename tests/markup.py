# SPDX-License-Identifier: AGPL-3.0-or-later
"""Reads the markup of a rendered page the way assistive technology does (#1103).

Finds controls without an accessible name, ids that appear twice and pages without a title of their
own. It knows the ways the templates name a control, not the whole computation of the standard.
``tests/test_markup.py`` shows that it finds each of them.
"""

import re
from collections import Counter
from dataclasses import dataclass, field
from html import unescape
from html.parser import HTMLParser

# Elements without an end tag
VOID = frozenset(
    {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track"}
    | {"wbr"}
)
FIELDS = frozenset({"input", "select", "textarea"})
# Input types that take their name from their value or are not shown
NAMED_BY_VALUE = frozenset({"submit", "reset", "button"})


@dataclass
class _Control:
    """A button, link or field while the parser is inside of it."""

    tag: str
    attributes: dict[str, str]
    line: int
    labelled: bool = False
    text: str = ""


@dataclass
class _Element:
    """An open element with what it passes on to its children."""

    tag: str
    hidden: bool
    in_label: bool


@dataclass
class Markup(HTMLParser):
    """Collects controls, ids and labels of one page.

    :param page: HTML of the page.
    """

    page: str
    ids: Counter[str] = field(default_factory=Counter)
    labels: set[str] = field(default_factory=set)
    controls: list[_Control] = field(default_factory=list)

    def __post_init__(self) -> None:
        """Parses the page."""
        super().__init__(convert_charrefs=True)
        self._open: list[_Element] = []
        self._inside: list[_Control] = []
        self.feed(self.page)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Takes note of an element.

        :param tag: Name of the element.
        :param attrs: Its attributes.
        """
        attributes = {name: value or "" for name, value in attrs}
        if "id" in attributes:
            self.ids[attributes["id"]] += 1
        # A closed dialog is a hidden ``div``; its fields need names for when it opens
        parent = self._open[-1] if self._open else _Element("", False, False)
        hidden = parent.hidden or (tag != "div" and attributes.get("aria-hidden") == "true")
        if tag == "label" and "for" in attributes:
            self.labels.add(attributes["for"])
        if self._inside and not hidden and tag == "img":
            self._inside[-1].text += attributes.get("alt", "")
        is_field = tag in FIELDS and attributes.get("type") != "hidden"
        if not hidden and (tag == "button" or (tag == "a" and "href" in attributes) or is_field):
            control = _Control(tag, attributes, self.getpos()[0], parent.in_label)
            self.controls.append(control)
            if tag in ("button", "a"):
                self._inside.append(control)
        if tag not in VOID:
            self._open.append(_Element(tag, hidden, parent.in_label or tag == "label"))

    def handle_endtag(self, tag: str) -> None:
        """Closes an element and everything left open inside of it.

        :param tag: Name of the element.
        """
        if not any(element.tag == tag for element in self._open):
            return
        while self._open.pop().tag != tag:
            pass
        if self._inside and self._inside[-1].tag == tag:
            self._inside.pop()

    def handle_data(self, data: str) -> None:
        """Adds text to the control around it.

        :param data: The text.
        """
        if self._inside and not self._open[-1].hidden:
            self._inside[-1].text += data

    @property
    def repeated_ids(self) -> list[str]:
        """Lists the ids more than one element has.

        :return: The ids; an empty one counts from the first on.
        """
        return [name for name, count in self.ids.items() if count > 1 or not name]

    @property
    def unnamed(self) -> list[str]:
        """Lists the controls a screen reader could only announce as "button" or "field".

        :return: Element, line and attributes of each.
        """
        return [
            f"line {control.line}: <{control.tag} {control.attributes}>"
            for control in self.controls
            if not self._has_name(control)
        ]

    def _has_name(self, control: _Control) -> bool:
        """Tells whether a control has an accessible name.

        :param control: The control.
        :return: ``True`` with a text, a label or an attribute that names it.
        """
        attributes = control.attributes
        if any(attributes.get(name, "").strip() for name in ("aria-label", "title")):
            return True
        if any(name in self.ids for name in attributes.get("aria-labelledby", "").split()):
            return True
        if control.tag not in FIELDS:
            return bool(control.text.strip())
        if attributes.get("type") in NAMED_BY_VALUE and attributes.get("value"):
            return True
        if "<html" not in self.page and attributes.get("id"):
            return True  # The label may stand in the page around this part
        return control.labelled or attributes.get("id") in self.labels


def faults_of(page: str, group_name: str, *, start_page: bool = False) -> list[str]:
    """Lists what a screen reader and the tabs of a browser miss in a page.

    :param page: HTML of a whole page or of a part htmx loads; only a whole page needs a title.
    :param group_name: Name of the group.
    :param start_page: Whether it is the start page, the only one called like the group alone.
    :return: One line per fault, empty for none.
    """
    markup = Markup(page)
    faults = [f"repeated id: {name!r}" for name in markup.repeated_ids]
    faults += [f"without a name: {control}" for control in markup.unnamed]
    if "<html" in page:
        found = re.search(r"<title>(.*?)</title>", page, re.S)
        title = unescape(found[1]).strip() if found else ""
        plain = title == f"{group_name} · Tutti" and not start_page
        if title in ("", "Tutti") or plain:
            faults.append(f"without a title of its own: {title!r}")
    return faults


@dataclass
class _Refused(Markup):
    """Collects the text of every element with an id as well, to read what a control refers to."""

    texts: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        """Parses the page."""
        self._ids: list[tuple[int, str]] = []
        super().__post_init__()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        """Takes note of an element and its id.

        :param tag: Name of the element.
        :param attrs: Its attributes.
        """
        super().handle_starttag(tag, attrs)
        name = dict(attrs).get("id")
        if name:
            self.texts.setdefault(name, "")
            if tag not in VOID:
                self._ids.append((len(self._open), name))

    def handle_endtag(self, tag: str) -> None:
        """Closes an element.

        :param tag: Name of the element.
        """
        super().handle_endtag(tag)
        self._ids = [(depth, name) for depth, name in self._ids if depth <= len(self._open)]

    def handle_data(self, data: str) -> None:
        """Adds text to all elements with an id around it.

        :param data: The text.
        """
        super().handle_data(data)
        for _, name in self._ids:
            self.texts[name] += data


def refused_fields(page: str) -> dict[str, str]:
    """Reads the fields a page marks as refused, the way a screen reader comes to them (#1264).

    Each has to be marked for the eye as well, and everything ``aria-describedby`` refers to has
    to be on the page. The message is the last of it, after the help text of the field.

    :param page: HTML of a page or of a part htmx loads.
    :return: The message by the name of the field; the same name twice shows up once.
    """
    markup = _Refused(page)
    found: dict[str, str] = {}
    for control in markup.controls:
        marked = "is-invalid" in control.attributes.get("class", "").split()
        assert marked == (control.attributes.get("aria-invalid") == "true"), control.attributes
        if not marked:
            continue
        described = control.attributes.get("aria-describedby", "").split()
        assert described, control.attributes
        assert [name for name in described if markup.ids[name] != 1] == [], control.attributes
        message = markup.texts[described[-1]].strip()
        assert message, control.attributes
        found[control.attributes["name"]] = message
    return found


def field_names(page: str) -> set[str]:
    """Lists the names of the fields a page has, also those in closed dialogs, without hidden ones.

    :param page: HTML of the page.
    :return: The names.
    """
    return {
        control.attributes["name"]
        for control in Markup(page).controls
        if control.tag in FIELDS and "name" in control.attributes
    }
