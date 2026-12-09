# SPDX-License-Identifier: AGPL-3.0-or-later
"""Texts in the source language, for what is stored or written to files others read back.

The interface follows the language of the request, but some texts leave it: the area names and
field labels in an export whose columns the import of the inventory list reads again (#200).
They stay German whatever language the user has, like column names do, so a file written in
English can still be read. What the history stores is no such text: it keeps keys and raw values
(#581, #586).
"""

from babel.support import LazyProxy

from tutti.i18n import gettext
from tutti.stored_text import in_source_language


def german(text: object) -> str:
    """Returns the German form of a marked text.

    :param text: A ``_l`` text such as the label of an area, or a plain string.
    :return: The text as written in the source, translated into German.
    """
    return in_source_language(lambda: str(text))


def lazy_format(message: str, **values: object) -> LazyProxy:
    """Builds a text with values that is translated when it is shown.

    For labels in module constants that carry a value, e.g. the name of an area. Mark the text
    with ``N_`` at the call: ``lazy_format(N_("Items: {area}"), area=area.label)``.

    :param message: German text with ``{name}`` placeholders, marked with ``N_``.
    :param values: Values for the placeholders; lazy texts are translated when shown.
    :return: Proxy that formats the translation of ``message`` on every use.
    """
    return LazyProxy(
        lambda: gettext(message).format(**{key: str(value) for key, value in values.items()}),
        enable_cache=False,
    )
