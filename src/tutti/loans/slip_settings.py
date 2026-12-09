# SPDX-License-Identifier: AGPL-3.0-or-later
"""Lines to sign on the loan slip of a group (#420): two switches, kept on the group.

A group decides whether its slips end with a confirmation of receipt and lines for place and
date, recipient and issuer (``Group.slip_signatures``), and whether a line for a parent or
guardian follows (``Group.slip_guardian_line``). Tutti keeps no birth dates, so that line is
printed for every recipient once it is on; it only adds to the other lines and is ignored while
they are off (``effective_guardian_line``). The signed paper stays with the club, no scan of it is
stored (decision of 01.12.2026).

Both switches belong to the whole group, not to a module, so they are changed by who runs the
group (``gruppe.verwalten``) and by whoever may write in a module that lends, the one whose slip it
is (the right of its scope of loan terms, e.g. ``noten.schreiben``, #666); every member may read
them. The page of the loan terms
(``terms_routes``) and the API (``slip_settings_api``) use the functions here.
"""

from dataclasses import dataclass

from tutti.access import GroupContext
from tutti.loans.terms import editable_scopes
from tutti.models import Group
from tutti.permissions import GROUP_ADMIN

# Id of the section on the page of the loan terms, the target after saving
SIGNATURES_ANCHOR = "signatures"


@dataclass(frozen=True)
class SlipSettings:
    """The switches of the lines to sign, as stored.

    :param signatures: Whether the slip prints the confirmation and the lines to sign.
    :param guardian_line: Whether the line for a parent or guardian is switched on; printed only
        together with ``signatures``.
    """

    signatures: bool
    guardian_line: bool

    @property
    def effective_guardian_line(self) -> bool:
        """Tells whether the slip really prints the line for a parent or guardian.

        :return: ``True`` only when both switches are on.
        """
        return self.signatures and self.guardian_line


def slip_settings(group: Group) -> SlipSettings:
    """Reads the switches of a group.

    :param group: The group.
    :return: The switches as stored.
    """
    return SlipSettings(signatures=group.slip_signatures, guardian_line=group.slip_guardian_line)


def may_change_slip_settings(ctx: GroupContext) -> bool:
    """Tells whether the user may switch the lines to sign of the group.

    The slip of a loan belongs to the module that lends, and its lines to sign are one setting of
    the group, so whoever may change the loan terms of a scope (the write right of a switched-on
    lending module) may change them, like those terms (#666).

    :param ctx: Group context of the request.
    :return: ``True`` for who runs the group (``gruppe.verwalten``, the board, the app admin) and
        for whoever holds the right of at least one scope of loan terms.
    """
    return ctx.can(GROUP_ADMIN) or bool(editable_scopes(ctx))


def may_open_terms_page(ctx: GroupContext) -> bool:
    """Tells whether the page of the loan terms opens for the user.

    The page holds the terms of every scope and the lines to sign; both rules lead to the same
    people (``editable_scopes`` is part of ``may_change_slip_settings``), so it opens for whoever
    may change one of them.

    :param ctx: Group context of the request.
    :return: ``True`` when the user may change the terms of a scope or runs the group.
    """
    return may_change_slip_settings(ctx)


def store_slip_settings(group: Group, *, signatures: bool, guardian_line: bool) -> SlipSettings:
    """Sets both switches of a group, without checking rights (the caller does).

    The guardian line is kept as sent while the other lines are off, so switching them on again
    brings it back as it was.

    :param group: The group, loaded in the session that commits.
    :param signatures: Whether the slip prints the confirmation and the lines to sign.
    :param guardian_line: Whether it adds the line for a parent or guardian.
    :return: The stored switches.
    """
    group.slip_signatures = signatures
    group.slip_guardian_line = guardian_line
    return slip_settings(group)
