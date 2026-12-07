# SPDX-License-Identifier: AGPL-3.0-or-later
"""Setlists as objects other modules may refer to (#453): a project names its concert program.

The score archive announces the kind ``noten.setlist`` in ``ModuleSpec.reference_kinds``; the
organisation stores only the id and asks here for name, date and links (the setlist and the
folder of it, "Mappe"). Seeing them needs ``noten.lesen``, like the setlists themselves. Only
setlists of the group are found, repertoire folders (#408) included.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import case, select
from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.i18n import _, _l
from tutti.models import Setlist, SetlistKind
from tutti.references.kinds import ReferenceKind, ReferenceTarget

# German names of the occasions, as the lists of setlists show them
KIND_LABELS = {
    SetlistKind.CONCERT: _l("Konzert"),
    SetlistKind.REHEARSAL: _l("Probe"),
    SetlistKind.PARADE: _l("Umzug"),
    SetlistKind.REPERTOIRE: _l("Repertoire"),
}


def target_of(setlist: Setlist) -> ReferenceTarget:
    """Describes a setlist for the page of a project.

    :param setlist: The setlist.
    :return: Name, occasion and day, the page of the setlist and its folder ("Mappe").
    """
    facts = [str(KIND_LABELS.get(setlist.kind, ""))]
    if setlist.event_date is not None:
        facts.append(setlist.event_date.strftime("%d.%m.%Y"))
    if setlist.location:
        facts.append(setlist.location)
    return ReferenceTarget(
        label=setlist.name,
        path=f"/setlists/{setlist.id}",
        detail=" · ".join(fact for fact in facts if fact),
        day=setlist.event_date,
        links=((_("Mappe"), f"/folder/{setlist.id}"),),
    )


def describe_setlists(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, ReferenceTarget]:
    """Names setlists of a group by id.

    :param db: Database session.
    :param group_id: The group; setlists of others are left out.
    :param ids: Ids of the setlists.
    :return: Target by id.
    """
    if not ids:
        return {}
    found = db.scalars(
        select(Setlist).where(Setlist.group_id == group_id, Setlist.id.in_(list(ids)))
    )
    return {setlist.id: target_of(setlist) for setlist in found}


def search_setlists(
    db: Session, group_id: uuid.UUID, text: str, limit: int
) -> dict[uuid.UUID, ReferenceTarget]:
    """Finds setlists of a group by name; without text the coming ones first.

    :param db: Database session.
    :param group_id: The group.
    :param text: Part of the name, may be empty.
    :param limit: Most results.
    :return: Target by id, coming setlists by day first, then the others newest first.
    """
    query = select(Setlist).where(Setlist.group_id == group_id)
    if text:
        query = query.where(Setlist.name.ilike(f"%{text}%"))
    coming = case((Setlist.event_date >= today(), 0), else_=1)
    query = query.order_by(
        coming,
        case((Setlist.event_date >= today(), Setlist.event_date), else_=None).asc(),
        Setlist.event_date.desc().nulls_last(),
        Setlist.name,
    ).limit(limit)
    return {setlist.id: target_of(setlist) for setlist in db.scalars(query)}


REFERENCE_KIND = ReferenceKind(
    key="noten.setlist",
    label=_l("Setlist"),
    plural=_l("Setlists"),
    permission="noten.lesen",
    describe=describe_setlists,
    search=search_setlists,
)
