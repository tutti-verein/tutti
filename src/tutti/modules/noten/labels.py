# SPDX-License-Identifier: AGPL-3.0-or-later
"""Labels for archive folders (#216): which score sets, in which order, with which lines.

The same selection serves the page, the PDF and the API: chosen ids, or the filters of the score
list, narrowed to a range of archive numbers if given. Labels come in the order of the archive
numbers, compared like a person would ("A-9" before "A-10"), so a sheet can be stuck on the
folders shelf by shelf.
"""

import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.config import Settings
from tutti.labels.render import MAX_LABELS, Label
from tutti.links.service import link_url, links_for
from tutti.models import Group, ScoreSet
from tutti.modules.noten.catalog.service import SCORE_SET_KIND, ScoreFilters, search_score_sets
from tutti.modules.noten.links import score_set_target
from tutti.parts import is_number

# Digits and the rest of an archive number, for the natural order
_PARTS = re.compile(r"(\d+)")


@dataclass(frozen=True)
class LabelSelection:
    """Which score sets get a label.

    :param ids: Chosen score sets; when given, the filters are ignored.
    :param filters: Filters of the score list (search term, composer, genre, status, loan).
    :param archive_from: First archive number of a range, inclusive; empty for no lower bound.
    :param archive_to: Last archive number of a range, inclusive; empty for no upper bound.
    """

    ids: tuple[uuid.UUID, ...] = ()
    filters: ScoreFilters = field(default_factory=ScoreFilters)
    archive_from: str = ""
    archive_to: str = ""


def natural_key(text: str) -> tuple[tuple[int, int | str], ...]:
    """Splits a text into numbers and the rest, so "A-9" sorts before "A-10".

    :param text: An archive number.
    :return: Comparable parts; numbers compare as numbers, the rest without case.
    """
    return tuple(
        (0, int(part)) if is_number(part) else (1, part.casefold())
        for part in _PARTS.split(text)
        if part
    )


def selected_score_sets(
    db: Session, group_id: uuid.UUID, selection: LabelSelection
) -> list[ScoreSet]:
    """Finds the score sets of a selection, in the order of their archive numbers.

    :param db: Database session.
    :param group_id: The group; score sets of other groups are never selected.
    :param selection: Ids or filters and range.
    :return: At most ``MAX_LABELS + 1`` score sets, so the caller can tell that there were too many;
        score sets without archive number come last, by title.
    """
    if selection.ids:
        found: Sequence[ScoreSet] = db.scalars(
            select(ScoreSet)
            .where(ScoreSet.group_id == group_id, ScoreSet.id.in_(selection.ids))
            .options(selectinload(ScoreSet.piece))
        ).all()
    else:
        filters = ScoreFilters(
            query=selection.filters.query,
            composer=selection.filters.composer,
            genre=selection.filters.genre,
            status=selection.filters.status,
            loan=selection.filters.loan,
            per_page=10_000,
        )
        found, _ = search_score_sets(db, group_id, filters)
    # The range narrows filters only; chosen score sets are printed as chosen
    archive_from = "" if selection.ids else selection.archive_from.strip()
    archive_to = "" if selection.ids else selection.archive_to.strip()
    lower = natural_key(archive_from) if archive_from else None
    upper = natural_key(archive_to) if archive_to else None
    chosen = [
        score_set
        for score_set in found
        if (lower is None and upper is None)
        or (
            score_set.archive_number
            and (lower is None or natural_key(score_set.archive_number) >= lower)
            and (upper is None or natural_key(score_set.archive_number) <= upper)
        )
    ]
    chosen.sort(
        key=lambda score_set: (
            score_set.archive_number is None,
            natural_key(score_set.archive_number or ""),
            score_set.piece.title.casefold(),
        )
    )
    return chosen[: MAX_LABELS + 1]


def score_set_labels(
    db: Session, settings: Settings, group: Group, score_sets: Sequence[ScoreSet]
) -> list[Label]:
    """Fills one label per score set; creates missing short links.

    :param db: Database session; new links are flushed, the caller commits.
    :param settings: Settings naming the public address for the QR codes.
    :param group: Group of the score sets, its name goes to the bottom of each label.
    :param score_sets: Score sets with their pieces loaded.
    :return: Labels in the given order.
    """
    codes = links_for(db, group.id, SCORE_SET_KIND, [score_set.id for score_set in score_sets])
    labels = []
    for score_set in score_sets:
        target = score_set_target(score_set)
        labels.append(
            Label(
                url=link_url(settings, codes[score_set.id]),
                title=target.label,
                number=target.number,
                lines=target.lines,
                footer=group.name,
            )
        )
    return labels
