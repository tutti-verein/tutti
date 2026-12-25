# SPDX-License-Identifier: AGPL-3.0-or-later
"""Saving and resetting the order of the modules of a group (#738).

The stored order (``Group.module_order``) is read by ``tutti.modules.ordered_modules``, which
drives sidebar, start page, administration menus and statistics cards. This file only writes it,
after checking the keys; who may call it (``gruppe.verwalten``) is decided by the route.
"""

from collections.abc import Sequence

from tutti.i18n import N_, _
from tutti.models import Group
from tutti.modules import MODULES

NOT_A_MODULE = N_("Unbekanntes Modul in der Reihenfolge.")
DUPLICATE_MODULE = N_("Ein Modul steht mehrfach in der Reihenfolge.")
TOO_MANY_MODULES = N_("Zu viele Module in der Reihenfolge.")


class ModuleOrderError(ValueError):
    """The submitted order is not a list of distinct, known module keys."""

    def __init__(self, message: str, field: str) -> None:
        """Stores the message and the field.

        :param message: Text for the user, translated.
        :param field: ``modules``, or the place of the refused key like ``modules.2``.
        """
        super().__init__(message)
        self.field = field


def save_module_order(group: Group, keys: Sequence[str]) -> list[str]:
    """Stores the order of the modules of a group.

    Keys of modules that are switched off are allowed, so the order is kept while a module is
    off. Modules missing from ``keys`` follow at the end in the default order when displayed.
    The caller commits.

    :param group: Group to change.
    :param keys: Module keys, first to last.
    :return: The stored list.
    :raises ModuleOrderError: when a key names no module, a key repeats, or the list is longer
        than the number of modules.
    """
    keys = list(keys)
    if len(keys) > len(MODULES):
        raise ModuleOrderError(_(TOO_MANY_MODULES), "modules")
    known = {module.key for module in MODULES}
    for place, key in enumerate(keys):
        if key not in known:
            raise ModuleOrderError(_(NOT_A_MODULE), f"modules.{place}")
    for place, key in enumerate(keys):
        if key in keys[:place]:
            raise ModuleOrderError(_(DUPLICATE_MODULE), f"modules.{place}")
    group.module_order = keys
    return keys


def reset_module_order(group: Group) -> None:
    """Returns a group to the default order of the modules; the caller commits.

    :param group: Group to change.
    """
    group.module_order = None


def clean_module_order(value: object) -> list[str] | None:
    """Reads an order from untrusted data such as an account export.

    :param value: Value of ``module_order`` in the archive, ``None`` when it has none.
    :return: The known, distinct keys in their order, ``None`` (default order) when the value is
        not a list or nothing usable is left.
    """
    if not isinstance(value, list):
        return None
    known = {module.key for module in MODULES}
    keys = [key for key in dict.fromkeys(value) if isinstance(key, str) and key in known]
    return keys or None
