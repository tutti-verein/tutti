# SPDX-License-Identifier: AGPL-3.0-or-later
"""Filter form of the people lists of the organisation module (#609).

The request list of a project and the card index of helpers share one filter form, the partial
``organisation/_list_filter.html``: a search field with a magnifier, selects, check boxes, the
button "Filtern" (``static/js/list-filter.js`` colors it and names it "Filter anwenden" while the
fields differ from the applied filter), "Zurücksetzen", the line "3 von 244 Personen" and one
removable chip per applied filter. The routes describe their fields with the classes here; this
module only builds the description and the links, it does not filter.

Every link (chips, form action) ends in ``#treffer``, so the page opens at the results instead of
the top. "Zurücksetzen" goes to the plain page, at the top.
"""

from dataclasses import dataclass, field
from urllib.parse import urlencode

from tutti.i18n import _

# Anchor of the result line; links of the filter jump there
RESULTS_ANCHOR = "treffer"


@dataclass(frozen=True)
class FilterOption:
    """One choice of a select.

    :param value: Value sent in the query.
    :param label: Text shown in the list and in the chip.
    """

    value: str
    label: str


@dataclass(frozen=True)
class FilterSelect:
    """A select of the filter; the template adds the choice "Alle" with an empty value.

    :param name: Query parameter.
    :param label: Label above the field and start of the chip ("Kreis: Aktive").
    :param options: The choices.
    :param value: The applied value, empty for all.
    """

    name: str
    label: str
    options: tuple[FilterOption, ...]
    value: str = ""

    @property
    def chosen_label(self) -> str:
        """Finds the text of the applied value.

        :return: The label of the chosen option, the raw value when it is not listed (a circle
            that was removed from the list), empty when nothing is chosen.
        """
        for option in self.options:
            if option.value == self.value:
                return option.label
        return self.value


@dataclass(frozen=True)
class FilterCheck:
    """A check box of the filter, sent as ``<name>=true``.

    :param name: Query parameter.
    :param label: Label beside the box, also the text of the chip.
    :param checked: Whether it is applied.
    """

    name: str
    label: str
    checked: bool = False


@dataclass(frozen=True)
class FilterChip:
    """An applied filter shown above the results, a link that removes it.

    :param label: Text such as "Name: Muster".
    :param url: The page with every other filter, at the results.
    """

    label: str
    url: str


@dataclass(frozen=True)
class ListFilter:
    """Everything the partial ``organisation/_list_filter.html`` shows.

    :param key: Prefix of the element ids (``request``, ``helper``).
    :param action: Path of the page.
    :param search_label: Visible label of the search field.
    :param search_chip: Start of the chip of the search ("Name", "Suche").
    :param query: The applied search text.
    :param selects: The selects, in form order.
    :param checks: The check boxes, in form order.
    :param keep: Query parameters kept by every link and the form but not shown (a mode such as
        the deletion suggestions of the card index).
    :param shown: Number of people shown.
    :param total: Number of people without filter.
    """

    key: str
    action: str
    search_label: str
    search_chip: str
    query: str = ""
    selects: tuple[FilterSelect, ...] = ()
    checks: tuple[FilterCheck, ...] = ()
    keep: dict[str, str] = field(default_factory=dict)
    shown: int = 0
    total: int = 0

    @property
    def params(self) -> list[tuple[str, str]]:
        """Lists the applied filter as query parameters, in form order.

        :return: Pairs of name and value; empty fields are left out.
        """
        pairs = [("q", self.query.strip())] if self.query.strip() else []
        pairs += [(each.name, each.value) for each in self.selects if each.value]
        pairs += [(each.name, "true") for each in self.checks if each.checked]
        return pairs

    @property
    def active(self) -> bool:
        """Tells whether any filter of the form is applied.

        :return: ``True`` when the list is narrowed by the form (``keep`` does not count).
        """
        return bool(self.params)

    @property
    def results_url(self) -> str:
        """Builds the form action, which opens the page at the results.

        :return: Path with the anchor of the result line.
        """
        return f"{self.action}#{RESULTS_ANCHOR}"

    @property
    def reset_url(self) -> str:
        """Builds the link "Zurücksetzen": the page without filter, at the top, in the kept mode.

        :return: Path with the kept parameters only.
        """
        return f"{self.action}?{urlencode(self.keep)}" if self.keep else self.action

    def _url(self, pairs: list[tuple[str, str]]) -> str:
        """Builds a link to the page with the given filter and the kept parameters.

        :param pairs: Query parameters of the filter.
        :return: Path, query and the anchor of the results.
        """
        query = urlencode([*pairs, *self.keep.items()])
        return f"{self.action}?{query}#{RESULTS_ANCHOR}" if query else self.results_url

    @property
    def chips(self) -> list[FilterChip]:
        """Builds one chip per applied filter.

        :return: Chips in form order; each one links to the page without its filter.
        """
        pairs = self.params
        labels: dict[str, str] = {}
        if self.query.strip():
            labels["q"] = _("{field}: {value}").format(
                field=self.search_chip, value=self.query.strip()
            )
        for each in self.selects:
            if each.value:
                labels[each.name] = _("{field}: {value}").format(
                    field=each.label, value=each.chosen_label
                )
        for each in self.checks:
            if each.checked:
                labels[each.name] = each.label
        return [
            FilterChip(labels[name], self._url([pair for pair in pairs if pair[0] != name]))
            for name, _value in pairs
        ]
