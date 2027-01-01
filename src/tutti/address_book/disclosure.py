# SPDX-License-Identifier: AGPL-3.0-or-later
"""What the address book adds to the information about a person's data (#1067, #1435).

It names people of other clubs and companies without a link to the card index. The file says so
instead of searching the names.
"""

from tutti.disclosure import Missing, Part, Subject, not_allowed
from tutti.i18n import _


def address_book_part(subject: Subject) -> Part:
    """Says that the address book is not searched.

    Only a module the group has on opens its page, so a right of another one names nobody a page
    that answers 404.

    :param subject: The person.
    :return: The part, the same whether or not there are entries.
    """
    # Imported here: the registry imports ``tutti.disclosure``
    from tutti.modules import enabled_modules

    allowed = any(
        module.address_book is not None and subject.can(module.address_book.read)
        for module in enabled_modules(subject.group)
    )
    why = _("Die Einträge sind mit keiner Person verknüpft. Bitte dort nach dem Namen suchen.")
    return Part(missing=(Missing(_("Adressbuch"), why if allowed else not_allowed()),))
