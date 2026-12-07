# SPDX-License-Identifier: AGPL-3.0-or-later
"""Shows a German label in the language of the request, marked with ``N_`` or ``_l`` (#559).

Registries such as the modules, the navigation, the history kinds and the statistics figures keep
German labels in their constants. A constant is marked with ``N_`` (a plain string) or ``_l`` (a
lazy text, translated when it is shown). ``gettext`` takes only the first kind, a lazy text is not
hashable, so code that shows labels of other packages goes through ``shown``.

The unit of inventory items is a stored value, and its default "Stück" (``DEFAULT_UNIT``) is
stored in German in every language (#579). ``shown_unit`` translates only this default for the
page; units the group entered itself are names and stay as they are.
"""

from babel.support import LazyProxy

from tutti.i18n import _, gettext

# Unit every inventory category allows and the unit of an item without one (#527). Stored in
# German in the database, API and exports; only the page translates it (``shown_unit``, #579)
DEFAULT_UNIT = "Stück"


def shown(label: object) -> str:
    """Translates a label for the language of the current request.

    :param label: German text marked with ``N_``, or a lazy text made with ``_l``.
    :return: The label in the current language; the text itself when it has no translation.
    """
    if isinstance(label, LazyProxy):
        return str(label)
    return gettext(str(label))


def is_default_unit(value: str | None) -> bool:
    """Tells whether a unit is the implicit "Stück", whatever the case.

    Also the Jinja test ``default_unit`` (``item.unit is default_unit``).

    :param value: The unit as entered or stored, ``None`` or empty for "Stück".
    :return: ``True`` for "Stück" in any case and for an empty value.
    """
    cleaned = (value or "").strip().casefold()
    return not cleaned or cleaned == DEFAULT_UNIT.casefold()


def shown_unit(unit: str | None) -> str:
    """Names the unit of an item or stock in the language of the current request (#579).

    :param unit: The stored unit, ``None`` or empty for the default "Stück".
    :return: The translated default (e.g. "pcs") for "Stück" in any case and for an empty
        unit; any other unit unchanged.
    """
    if is_default_unit(unit):
        return _("Stück")
    return (unit or "").strip()


def named_default_unit() -> str:
    """Names the default unit in messages that clients of the API also read (#579).

    The API stores and expects "Stück"; a translated message therefore names the stored value
    as well, so a client does not send the translation back and gets refused again.

    :return: "Stück" in German, e.g. "pcs (Stück)" in English.
    """
    shown = shown_unit(DEFAULT_UNIT)
    return DEFAULT_UNIT if shown == DEFAULT_UNIT else f"{shown} ({DEFAULT_UNIT})"
