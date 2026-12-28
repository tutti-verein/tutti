# SPDX-License-Identifier: AGPL-3.0-or-later
"""Short links of score sets: the kind the module announces to the links of the core (#216).

Whoever scans the label on an archive folder lands on the score set. A label shows the archive
number large, then title, composer or arranger and the storage location, so the folder can be put
back without opening the app.
"""

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.i18n import _, _l
from tutti.links.kinds import LinkKind, LinkTarget
from tutti.models import ScoreSet
from tutti.modules.noten.catalog.service import SCORE_SET_KIND
from tutti.modules.noten.sync.events import score_sets_got_codes

# Everybody who may see the archive may open its links
READ = "noten.lesen"


def resolve_score_sets(
    db: Session, group_id: uuid.UUID, ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, LinkTarget]:
    """Finds score sets of a group for their short links and labels.

    :param db: Database session.
    :param group_id: The group; score sets of other groups are left out.
    :param ids: Ids of the score sets.
    :return: Page, API path and label lines by id.
    """
    score_sets = db.scalars(
        select(ScoreSet)
        .where(ScoreSet.group_id == group_id, ScoreSet.id.in_(list(ids)))
        .options(selectinload(ScoreSet.piece))
    )
    return {score_set.id: score_set_target(score_set) for score_set in score_sets}


def score_set_target(score_set: ScoreSet) -> LinkTarget:
    """Describes one score set for its short link and its label.

    :param score_set: Score set with its piece loaded.
    :return: Page, API path and label lines.
    """
    piece = score_set.piece
    arranger = _("Arr. {name}").format(name=piece.arranger) if piece.arranger else ""
    authors = " · ".join(part for part in (piece.composer, arranger) if part)
    return LinkTarget(
        path=f"/scores/{score_set.id}",
        api_path=f"/scores/{score_set.id}",
        label=piece.title,
        number=score_set.archive_number or "",
        lines=tuple(line for line in (authors, score_set.storage_location or "") if line),
    )


LINK_KIND = LinkKind(
    key=SCORE_SET_KIND,
    label=_l("Notensatz"),
    permission=READ,
    resolve=resolve_score_sets,
    # New codes number the score sets again, short_code reaches the offline sync (#1339)
    created=score_sets_got_codes,
)
