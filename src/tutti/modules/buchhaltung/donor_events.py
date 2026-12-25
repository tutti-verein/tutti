# SPDX-License-Identifier: AGPL-3.0-or-later
"""Mapper event that keeps donors in step with the member register (#700).

A donor linked to a person of the register takes name and address from there (decision of
22.12.2026). They are copied, so a list of donors needs no other module and the donor keeps them
when the person is erased: the books have to be kept longer than the register. So an erasure does
not reach the copy (``docs/datenschutz.md``), and neither does a later change of anything else: only
a new name or a new address is copied, so an erased address stays with the donor when the person
comes back (#1067). Importing this module registers the event.
"""

from sqlalchemy import Connection, event, inspect, select, update

from tutti.models import AccountingDonor, RegisterPerson
from tutti.modules.buchhaltung.events import next_change

ADDRESS_FIELDS = ("street", "postal_code", "city", "country")
NAME_FIELDS = ("first_name", "last_name")


def register_values(person: RegisterPerson) -> dict[str, str]:
    """Reads what a donor takes from a person of the register.

    :param person: The person.
    :return: Values by column of ``AccountingDonor``.
    """
    return {
        "name": " ".join(part for part in (person.first_name, person.last_name) if part),
        "street": person.street,
        "postal_code": person.postal_code,
        "city": person.city,
        "country": person.country,
    }


def _person_changed(mapper, connection: Connection, target: RegisterPerson) -> None:  # noqa: ANN001
    """Copies a changed name or address to the donor.

    :param mapper: Mapper of ``RegisterPerson``.
    :param connection: Connection of the flush.
    :param target: The person.
    """
    values = register_values(target)
    if target.erased_on is not None or not values["name"]:
        return
    state = inspect(target)
    if not any(state.attrs[name].history.has_changes() for name in NAME_FIELDS):
        del values["name"]
    if not any(state.attrs[name].history.has_changes() for name in ADDRESS_FIELDS):
        for name in ADDRESS_FIELDS:
            del values[name]
    if not values:
        return
    donor = AccountingDonor
    row = connection.execute(
        select(donor.id, donor.account_id, *(getattr(donor, name) for name in values)).where(
            donor.person_id == target.id
        )
    ).first()
    if row is None or all(getattr(row, name) == value for name, value in values.items()):
        return
    seq = next_change(connection, row.account_id)
    connection.execute(
        update(donor)
        # The link may have been cut since the row was read
        .where(donor.id == row.id, donor.person_id == target.id)
        .values(change_seq=seq, **values)
    )


event.listen(RegisterPerson, "after_update", _person_changed)
