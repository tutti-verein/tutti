# SPDX-License-Identifier: AGPL-3.0-or-later
"""The regulations of the club in the committee (#752): statute, rules of procedure and more.

A regulation (``CommitteeBylaw``) has versions (``CommitteeBylawVersion``) that run
``draft`` -> ``adopted`` -> ``in_force`` -> ``superseded``. Only a draft is edited; a new draft
starts as a copy of the version in force (or empty when there is none). The outline of a version
is replaced as a whole (``replace_outline``): sections with a number as text ("8", "8a"), a heading
and paragraphs with an optional number and restricted Markdown (lists are Markdown lists inside
the text; rendering is the business of the pages). Nothing of the text of a real club ships with
Tutti, every club enters its own.

``version_at`` answers which version applied on a day, ``compare`` lines two versions up per section
number (added, changed, removed, moved, unchanged), the paragraphs inside likewise. Both are made
for the pages, the PDF, references from minutes and the search of later issues, so they return
plain data and know nothing about HTTP.

Rows are written here only; every change leaves an event in the history (``history.py``). Input
that breaks a rule raises ``CommitteeError`` with a German message.
"""

import uuid
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import date
from difflib import SequenceMatcher
from enum import StrEnum

from sqlalchemy import ScalarSelect, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, aliased

from tutti.change_seq import lock_groups
from tutti.date_limits import check_days
from tutti.error_codes import coded
from tutti.history.service import record_event
from tutti.i18n import _, format_day
from tutti.models import (
    BylawKind,
    BylawStatus,
    CommitteeBylaw,
    CommitteeBylawParagraph,
    CommitteeBylawSection,
    CommitteeBylawVersion,
    Group,
    User,
)
from tutti.models.base import utc_now
from tutti.modules.ausschuss.common import (
    MAX_TEXT,
    CommitteeError,
    changes_of,
    lock_by_id,
    required_text,
    text_or_none,
    values_of,
)
from tutti.modules.ausschuss.history import BYLAW_FIELDS, BYLAW_KIND, BYLAW_VERSION_KIND

# Longest number of a section or paragraph ("8a", "12b")
MAX_NUMBER = 20
# Longest heading of a section, as the column holds it
MAX_HEADING = 300
# Largest outline of a version: a real statute has dozens of sections, this is a broken input
MAX_SECTIONS = 500
MAX_PARAGRAPHS = 200
# Statuses a reader without ``ausschuss.vorlagen`` sees: what applies and what applied
PUBLIC_STATUSES = (BylawStatus.IN_FORCE, BylawStatus.SUPERSEDED)
# Statuses that count as "applied at some day"
APPLIED_STATUSES = PUBLIC_STATUSES


# --- Data ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ParagraphInput:
    """A paragraph as entered: optional number and Markdown text."""

    text: str
    number: str | None = None


@dataclass(frozen=True)
class SectionInput:
    """A section as entered: number, optional heading and its paragraphs in order."""

    number: str
    heading: str | None = None
    paragraphs: Sequence[ParagraphInput] = ()


@dataclass(frozen=True)
class ParagraphView:
    """A paragraph as stored."""

    id: uuid.UUID
    number: str | None
    text: str


@dataclass(frozen=True)
class SectionView:
    """A section as stored, with its paragraphs in order."""

    id: uuid.UUID
    number: str
    heading: str | None
    paragraphs: list[ParagraphView]


class Change(StrEnum):
    """How a section or paragraph differs between two versions."""

    ADDED = "added"
    CHANGED = "changed"
    REMOVED = "removed"
    # Same number and text, but another place in the order
    MOVED = "moved"
    UNCHANGED = "unchanged"


@dataclass
class ParagraphChange:
    """One paragraph in a comparison; ``before`` is ``None`` when added, ``after`` when removed."""

    number: str | None
    change: Change
    before: str | None
    after: str | None


@dataclass
class SectionChange:
    """One section in a comparison, in the order of the later version; removed ones sit where
    they were."""

    number: str
    change: Change
    heading_before: str | None
    heading_after: str | None
    paragraphs: list[ParagraphChange] = field(default_factory=list)


# --- Regulations -----------------------------------------------------------------------------


def list_bylaws(db: Session, group_id: uuid.UUID) -> list[CommitteeBylaw]:
    """Lists the regulations of a group, the statute first.

    :param db: Database session.
    :param group_id: The group.
    :return: Regulations by ``sort`` and title.
    """
    return list(
        db.scalars(
            select(CommitteeBylaw)
            .where(CommitteeBylaw.group_id == group_id)
            .order_by(
                CommitteeBylaw.sort,
                CommitteeBylaw.title,
                CommitteeBylaw.created_at,
                CommitteeBylaw.id,
            )
        )
    )


def bylaw_in_group(db: Session, group: Group, bylaw_id: uuid.UUID) -> CommitteeBylaw:
    """Loads a regulation of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param bylaw_id: Id of the regulation.
    :return: The regulation.
    :raises LookupError: when it does not exist in this group.
    """
    bylaw = db.get(CommitteeBylaw, bylaw_id)
    if bylaw is None or bylaw.group_id != group.id:
        raise LookupError(bylaw_id)
    return bylaw


def version_of(db: Session, bylaw: CommitteeBylaw, version_id: uuid.UUID) -> CommitteeBylawVersion:
    """Loads a version of a regulation.

    :param db: Database session.
    :param bylaw: The regulation, already checked against the group.
    :param version_id: Id of the version.
    :return: The version.
    :raises LookupError: when it does not belong to this regulation.
    """
    version = db.get(CommitteeBylawVersion, version_id)
    if version is None or version.bylaw_id != bylaw.id:
        raise LookupError(version_id)
    return version


def _check_statute_free(db: Session, group_id: uuid.UUID, own_id: uuid.UUID | None) -> None:
    """Refuses a second statute in a group.

    :param db: Database session.
    :param group_id: The group.
    :param own_id: The regulation that becomes the statute, ``None`` for a new one.
    :raises CommitteeError: when another regulation of the group is the statute.
    """
    taken = db.scalar(
        select(CommitteeBylaw.id).where(
            CommitteeBylaw.group_id == group_id,
            CommitteeBylaw.kind == BylawKind.STATUTE,
            CommitteeBylaw.id != own_id if own_id is not None else True,
        )
    )
    if taken is not None:
        raise coded(
            CommitteeError(_("Die Gruppe hat schon eine Satzung."), "kind"), "already_exists"
        )


@contextmanager
def _statute_unique_guard(db: Session, kind: BylawKind) -> Iterator[None]:
    """Runs changes in a savepoint; a second statute from a concurrent request becomes a message.

    ``_check_statute_free`` runs before; two requests at once can both pass it, then the partial
    unique index refuses the second. The savepoint keeps the session usable after that. The
    changes must be made inside the block, because opening a savepoint writes what is pending.

    :param db: Database session.
    :param kind: The kind the regulation gets; only a statute can hit the index.
    :raises CommitteeError: when the index refuses a second statute.
    """
    try:
        with db.begin_nested():
            yield
            db.flush()
    except IntegrityError as error:
        if kind != BylawKind.STATUTE:
            raise
        raise coded(
            CommitteeError(_("Die Gruppe hat schon eine Satzung."), "kind"), "already_exists"
        ) from error


def create_bylaw(
    db: Session, group: Group, kind: BylawKind, title: str | None, sort: int | None = None
) -> CommitteeBylaw:
    """Creates a regulation without versions.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param kind: Kind of the regulation; a group has one ``statute``.
    :param title: Title, e.g. "Satzung".
    :param sort: Place in the list; ``None`` puts it last.
    :return: The regulation.
    :raises CommitteeError: for a missing or too long title or a second statute.
    """
    title = required_text(title, "title", _("Der Titel"))
    if kind == BylawKind.STATUTE:
        _check_statute_free(db, group.id, None)
    if sort is None:
        sort = (
            db.scalar(
                select(func.coalesce(func.max(CommitteeBylaw.sort), -1)).where(
                    CommitteeBylaw.group_id == group.id
                )
            )
            + 1
        )
    bylaw = CommitteeBylaw(group_id=group.id, kind=kind, title=title, sort=sort)
    with _statute_unique_guard(db, kind):
        db.add(bylaw)
    record_event(
        db,
        group_id=group.id,
        kind=BYLAW_KIND,
        object_id=bylaw.id,
        event="created",
        data=values_of(bylaw, BYLAW_FIELDS),
    )
    return bylaw


def update_bylaw(
    db: Session,
    bylaw: CommitteeBylaw,
    *,
    title: str | None = None,
    kind: BylawKind | None = None,
    sort: int | None = None,
) -> CommitteeBylaw:
    """Changes title, kind or place of a regulation; ``None`` leaves a value as it is.

    :param db: Database session, the caller commits.
    :param bylaw: The regulation.
    :param title: New title.
    :param kind: New kind; the statute is unique per group.
    :param sort: New place in the list.
    :return: The regulation.
    :raises CommitteeError: for an empty title or a second statute.
    """
    before = values_of(bylaw, BYLAW_FIELDS)
    if title is not None:
        bylaw.title = required_text(title, "title", _("Der Titel"))
    if kind is not None and kind != bylaw.kind and kind == BylawKind.STATUTE:
        _check_statute_free(db, bylaw.group_id, bylaw.id)
    with _statute_unique_guard(db, kind or bylaw.kind):
        if kind is not None:
            bylaw.kind = kind
        if sort is not None:
            bylaw.sort = sort
    changes = changes_of(before, values_of(bylaw, BYLAW_FIELDS))
    if changes:
        record_event(
            db,
            group_id=bylaw.group_id,
            kind=BYLAW_KIND,
            object_id=bylaw.id,
            event="updated",
            data={"changes": changes},
        )
    return bylaw


def delete_bylaw(db: Session, bylaw: CommitteeBylaw) -> None:
    """Deletes a regulation that never applied, with its drafts.

    A regulation with an adopted, valid or superseded version stays: others may refer to its
    text, and it is the record of what applied.

    :param db: Database session, the caller commits.
    :param bylaw: The regulation.
    :raises CommitteeError: when a version is more than a draft.
    """
    bylaw = lock_bylaw(db, bylaw.id)
    kept = db.scalar(
        select(func.count())
        .select_from(CommitteeBylawVersion)
        .where(
            CommitteeBylawVersion.bylaw_id == bylaw.id,
            CommitteeBylawVersion.status != BylawStatus.DRAFT,
        )
    )
    if kept:
        raise coded(
            CommitteeError(
                _("Eine Ordnung mit beschlossenen Fassungen kann nicht gelöscht werden.")
            ),
            "in_use",
        )
    record_event(
        db,
        group_id=bylaw.group_id,
        kind=BYLAW_KIND,
        object_id=bylaw.id,
        event="deleted",
        data={"title": bylaw.title},
    )
    db.delete(bylaw)
    db.flush()


# --- Versions --------------------------------------------------------------------------------


def list_versions(
    db: Session, bylaw: CommitteeBylaw, statuses: Sequence[BylawStatus] | None = None
) -> list[CommitteeBylawVersion]:
    """Lists the versions of a regulation, the newest first.

    :param db: Database session.
    :param bylaw: The regulation.
    :param statuses: Only versions in these statuses; ``None`` for all.
    :return: Versions by day in force, then creation, the newest first.
    """
    query = select(CommitteeBylawVersion).where(CommitteeBylawVersion.bylaw_id == bylaw.id)
    if statuses is not None:
        query = query.where(CommitteeBylawVersion.status.in_(list(statuses)))
    return list(
        db.scalars(
            query.order_by(
                CommitteeBylawVersion.in_force_from.desc().nulls_first(),
                CommitteeBylawVersion.created_at.desc(),
                CommitteeBylawVersion.id.desc(),
            )
        )
    )


def lock_bylaw(db: Session, bylaw_id: uuid.UUID) -> CommitteeBylaw:
    """Locks a regulation until the transaction ends, so changes of its versions run one by one.

    The group is locked first, as for every change of the committee (``events``).

    :param db: Database session.
    :param bylaw_id: The regulation.
    :return: The regulation with its current values.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_groups(db, db.scalars(select(CommitteeBylaw.group_id).filter_by(id=bylaw_id)).all())
    return lock_by_id(db, CommitteeBylaw, bylaw_id)


def lock_version(db: Session, version: CommitteeBylawVersion) -> CommitteeBylawVersion:
    """Locks the regulation of a version and reads the version freshly.

    :param db: Database session.
    :param version: The version.
    :return: The version with its current values.
    :raises RowGoneError: when it was deleted in the meantime.
    """
    lock_bylaw(db, version.bylaw_id)
    return lock_by_id(db, CommitteeBylawVersion, version.id)


def require_draft(version: CommitteeBylawVersion) -> None:
    """Refuses a change of a version that is no draft.

    :param version: The version.
    :raises CommitteeError: when it is adopted, in force or superseded.
    """
    if version.status != BylawStatus.DRAFT:
        raise coded(
            CommitteeError(
                _(
                    "Nur ein Entwurf kann bearbeitet werden. "
                    "Für Änderungen eine neue Fassung anlegen."
                )
            ),
            "closed",
        )


def create_version(
    db: Session, bylaw: CommitteeBylaw, created_by: User | None, label: str | None = None
) -> CommitteeBylawVersion:
    """Starts a draft: a copy of the version in force, or empty when none is.

    :param db: Database session, the caller commits.
    :param bylaw: The regulation.
    :param created_by: Who starts it.
    :param label: Name of the version, e.g. "Fassung 2027".
    :return: The draft.
    :raises CommitteeError: when the regulation has a draft already.
    """
    label = text_or_none(label, "label", _("Der Name der Fassung"))
    lock_bylaw(db, bylaw.id)
    if db.scalar(
        select(CommitteeBylawVersion.id).where(
            CommitteeBylawVersion.bylaw_id == bylaw.id,
            CommitteeBylawVersion.status == BylawStatus.DRAFT,
        )
    ):
        raise coded(
            CommitteeError(_("Es gibt schon einen Entwurf. Bitte den vorhandenen bearbeiten.")),
            "already_exists",
        )
    base = db.scalar(
        select(CommitteeBylawVersion).where(
            CommitteeBylawVersion.bylaw_id == bylaw.id,
            CommitteeBylawVersion.status == BylawStatus.IN_FORCE,
        )
    )
    draft = CommitteeBylawVersion(
        bylaw_id=bylaw.id,
        group_id=bylaw.group_id,
        status=BylawStatus.DRAFT,
        label=label,
        based_on_id=base.id if base is not None else None,
        created_by_id=created_by.id if created_by is not None else None,
    )
    db.add(draft)
    db.flush()
    if base is not None:
        replace_outline(
            db,
            draft,
            [
                SectionInput(
                    section.number,
                    section.heading,
                    [ParagraphInput(each.text, each.number) for each in section.paragraphs],
                )
                for section in outline_of(db, base)
            ],
            record=False,
        )
    record_event(
        db,
        group_id=bylaw.group_id,
        kind=BYLAW_VERSION_KIND,
        object_id=draft.id,
        event="created",
        data={
            "bylaw_id": str(bylaw.id),
            "label": label,
            "based_on_id": str(base.id) if base is not None else None,
        },
    )
    return draft


def update_version_label(
    db: Session, version: CommitteeBylawVersion, label: str | None
) -> CommitteeBylawVersion:
    """Renames a draft.

    :param db: Database session, the caller commits.
    :param version: The version.
    :param label: New name, empty clears it.
    :return: The version.
    :raises CommitteeError: when it is no draft or the name is too long.
    """
    version = lock_version(db, version)
    require_draft(version)
    new = text_or_none(label, "label", _("Der Name der Fassung"))
    if new != version.label:
        old, version.label = version.label, new
        db.flush()
        record_event(
            db,
            group_id=version.group_id,
            kind=BYLAW_VERSION_KIND,
            object_id=version.id,
            event="updated",
            data={"changes": {"label": [old, new]}},
        )
    return version


def delete_version(db: Session, version: CommitteeBylawVersion) -> None:
    """Deletes a draft with its outline.

    :param db: Database session, the caller commits.
    :param version: The version.
    :raises CommitteeError: when it is no draft.
    """
    version = lock_version(db, version)
    require_draft(version)
    record_event(
        db,
        group_id=version.group_id,
        kind=BYLAW_VERSION_KIND,
        object_id=version.id,
        event="deleted",
        data={"bylaw_id": str(version.bylaw_id), "label": version.label},
    )
    db.delete(version)
    db.flush()


# --- Outline ---------------------------------------------------------------------------------


def outline_of(db: Session, version: CommitteeBylawVersion) -> list[SectionView]:
    """Reads the outline of a version in order.

    :param db: Database session.
    :param version: The version.
    :return: Sections with their paragraphs.
    """
    sections = list(
        db.scalars(
            select(CommitteeBylawSection)
            .where(CommitteeBylawSection.version_id == version.id)
            .order_by(CommitteeBylawSection.sort, CommitteeBylawSection.number)
        )
    )
    paragraphs: dict[uuid.UUID, list[ParagraphView]] = {section.id: [] for section in sections}
    if sections:
        for paragraph in db.scalars(
            select(CommitteeBylawParagraph)
            .where(CommitteeBylawParagraph.section_id.in_(list(paragraphs)))
            .order_by(CommitteeBylawParagraph.section_id, CommitteeBylawParagraph.sort)
        ):
            paragraphs[paragraph.section_id].append(
                ParagraphView(paragraph.id, paragraph.number, paragraph.text)
            )
    return [
        SectionView(section.id, section.number, section.heading, paragraphs[section.id])
        for section in sections
    ]


def _checked_number(
    value: str | None, field_name: str, label: str, *, required: bool
) -> str | None:
    """Checks the number of a section or paragraph.

    :param value: The number as entered.
    :param field_name: Field the message belongs to.
    :param label: German name for the message.
    :param required: Whether a number must be there.
    :return: The number without surrounding blanks, ``None`` for none.
    :raises CommitteeError: for a missing, too long or multi-line number.
    """
    number = (value or "").strip()
    if not number:
        if required:
            raise CommitteeError(_("{label} fehlt.").format(label=label), field_name)
        return None
    if len(number) > MAX_NUMBER or "\n" in number or "\x00" in number:
        raise CommitteeError(
            _("{label} ist zu lang (höchstens {limit} Zeichen).").format(
                label=label, limit=MAX_NUMBER
            ),
            field_name,
        )
    return number


def prepare_outline(
    sections: Sequence[SectionInput],
) -> list[tuple[str, str | None, list[tuple[str | None, str]]]]:
    """Checks an outline against the rules of ``replace_outline`` and normalises it.

    The one place for these rules: the pages, the API and the import of an account archive all
    go through it, so a version that would be refused when typed is not stored by an import either.

    :param sections: The outline in order.
    :return: ``(number, heading, [(paragraph number, text)])`` per section, cleaned.
    :raises CommitteeError: when a number is missing, double or too long, a text is too long or
        empty, or the outline is larger than the limits.
    """
    if len(sections) > MAX_SECTIONS:
        raise CommitteeError(
            _("Es sind höchstens {limit} Paragraphen möglich.").format(limit=MAX_SECTIONS),
            "sections",
        )
    prepared: list[tuple[str, str | None, list[tuple[str | None, str]]]] = []
    seen: set[str] = set()
    for place, section in enumerate(sections):
        row = f"sections.{place}"
        number = _checked_number(
            section.number, f"{row}.number", _("Die Nummer eines Paragraphen"), required=True
        )
        assert number is not None
        if number in seen:
            raise CommitteeError(
                _("Die Paragraphennummer {number} kommt doppelt vor.").format(number=number),
                f"{row}.number",
            )
        seen.add(number)
        heading = text_or_none(section.heading, f"{row}.heading", _("Die Überschrift"), MAX_HEADING)
        if len(section.paragraphs) > MAX_PARAGRAPHS:
            raise CommitteeError(
                _("Ein Paragraph hat höchstens {limit} Absätze.").format(limit=MAX_PARAGRAPHS),
                f"{row}.paragraphs",
            )
        paragraph_numbers: set[str] = set()
        paragraphs: list[tuple[str | None, str]] = []
        for position, paragraph in enumerate(section.paragraphs):
            line = f"{row}.paragraphs.{position}"
            paragraph_number = _checked_number(
                paragraph.number, f"{line}.number", _("Die Nummer eines Absatzes"), required=False
            )
            if paragraph_number is not None:
                if paragraph_number in paragraph_numbers:
                    raise CommitteeError(
                        _("Die Absatznummer {number} kommt in § {section} doppelt vor.").format(
                            number=paragraph_number, section=number
                        ),
                        f"{line}.number",
                    )
                paragraph_numbers.add(paragraph_number)
            text = (paragraph.text or "").replace("\r\n", "\n").strip()
            if not text:
                raise CommitteeError(_("Ein Absatz darf nicht leer sein."), f"{line}.text")
            if len(text) > MAX_TEXT or "\x00" in text:
                raise CommitteeError(_("Ein Absatz ist zu lang."), f"{line}.text")
            paragraphs.append((paragraph_number, text))
        prepared.append((number, heading, paragraphs))
    return prepared


def replace_outline(
    db: Session,
    version: CommitteeBylawVersion,
    sections: Sequence[SectionInput],
    *,
    record: bool = True,
) -> list[SectionView]:
    """Replaces the whole outline of a draft.

    :param db: Database session, the caller commits.
    :param version: The draft.
    :param sections: The new outline in order; section numbers are unique, paragraph numbers
        unique inside their section.
    :param record: Whether to leave an event; a copy for a new draft does not.
    :return: The outline as stored.
    :raises CommitteeError: when the version is no draft, a number is missing, double or too long,
        a text is too long or empty, or the outline is larger than the limits.
    """
    version = lock_version(db, version)
    require_draft(version)
    prepared = prepare_outline(sections)

    for old in db.scalars(
        select(CommitteeBylawSection).where(CommitteeBylawSection.version_id == version.id)
    ):
        db.delete(old)
    db.flush()
    for position, (number, heading, paragraphs) in enumerate(prepared):
        section_row = CommitteeBylawSection(
            version_id=version.id,
            group_id=version.group_id,
            sort=position,
            number=number,
            heading=heading,
        )
        db.add(section_row)
        db.flush()
        for index, (paragraph_number, text) in enumerate(paragraphs):
            db.add(
                CommitteeBylawParagraph(
                    section_id=section_row.id,
                    group_id=version.group_id,
                    sort=index,
                    number=paragraph_number,
                    text=text,
                )
            )
    version.updated_at = utc_now()
    db.flush()
    if record:
        record_event(
            db,
            group_id=version.group_id,
            kind=BYLAW_VERSION_KIND,
            object_id=version.id,
            event="outline",
            data={
                "sections": len(prepared),
                "paragraphs": sum(len(each[2]) for each in prepared),
            },
        )
    return outline_of(db, version)


# --- Status ----------------------------------------------------------------------------------


def adopt_version(
    db: Session,
    version: CommitteeBylawVersion,
    *,
    adopted_on: date | None,
    adopted_by: str | None,
    decision_id: uuid.UUID | None = None,
) -> CommitteeBylawVersion:
    """Marks a draft as adopted by a body on a day.

    :param db: Database session, the caller commits.
    :param version: The draft.
    :param adopted_on: Day of the decision.
    :param adopted_by: Body that decided, e.g. "Mitgliederversammlung".
    :param decision_id: The decision of the group that adopted it; the caller has checked the
        group and the right to see it (``loading.decision_in_group``).
    :return: The version.
    :raises CommitteeError: when it is no draft, has no section or the day is missing.
    """
    version = lock_version(db, version)
    require_draft(version)
    if adopted_on is None:
        raise CommitteeError(_("Das Datum des Beschlusses fehlt."), "adopted_on")
    # Historic: the first statute of a club may be older than 1900
    check_days(CommitteeError, version, historic=True, adopted_on=adopted_on)
    if not outline_of(db, version):
        raise coded(
            CommitteeError(_("Eine Fassung ohne Paragraphen kann nicht beschlossen werden.")),
            "conflict",
        )
    version.adopted_on = adopted_on
    version.adopted_by = text_or_none(adopted_by, "adopted_by", _("Das Organ"))
    version.decision_id = decision_id
    version.status = BylawStatus.ADOPTED
    db.flush()
    record_event(
        db,
        group_id=version.group_id,
        kind=BYLAW_VERSION_KIND,
        object_id=version.id,
        event="status",
        data={
            "status": [BylawStatus.DRAFT.value, BylawStatus.ADOPTED.value],
            "adopted_on": adopted_on,
            "adopted_by": version.adopted_by,
            "decision_id": str(decision_id) if decision_id else None,
        },
    )
    return version


def put_in_force(
    db: Session, version: CommitteeBylawVersion, *, in_force_from: date | None
) -> CommitteeBylawVersion:
    """Puts an adopted version in force; the one in force until now is superseded.

    :param db: Database session, the caller commits.
    :param version: The adopted version.
    :param in_force_from: First day it applies.
    :return: The version.
    :raises CommitteeError: when it is not adopted, the day is missing or not after the day the
        version in force until now applies from.
    """
    version = lock_version(db, version)
    if version.status != BylawStatus.ADOPTED:
        raise coded(
            CommitteeError(_("Nur eine beschlossene Fassung kann in Kraft gesetzt werden.")),
            "conflict",
        )
    if in_force_from is None:
        raise CommitteeError(_("Das Datum des Inkrafttretens fehlt."), "in_force_from")
    check_days(CommitteeError, version, historic=True, in_force_from=in_force_from)
    current = db.scalar(
        select(CommitteeBylawVersion).where(
            CommitteeBylawVersion.bylaw_id == version.bylaw_id,
            CommitteeBylawVersion.status == BylawStatus.IN_FORCE,
        )
    )
    if current is not None:
        if current.in_force_from is not None and in_force_from <= current.in_force_from:
            raise CommitteeError(
                _("Die Fassung muss nach der bisherigen (ab {day}) in Kraft treten.").format(
                    day=format_day(current.in_force_from)
                ),
                "in_force_from",
            )
        current.status = BylawStatus.SUPERSEDED
        # The partial unique index allows one version in force, so the old one goes first
        db.flush()
        record_event(
            db,
            group_id=current.group_id,
            kind=BYLAW_VERSION_KIND,
            object_id=current.id,
            event="status",
            data={"status": [BylawStatus.IN_FORCE.value, BylawStatus.SUPERSEDED.value]},
        )
    version.in_force_from = in_force_from
    version.status = BylawStatus.IN_FORCE
    db.flush()
    record_event(
        db,
        group_id=version.group_id,
        kind=BYLAW_VERSION_KIND,
        object_id=version.id,
        event="status",
        data={
            "status": [BylawStatus.ADOPTED.value, BylawStatus.IN_FORCE.value],
            "in_force_from": in_force_from,
        },
    )
    return version


def version_at(db: Session, bylaw: CommitteeBylaw, day: date) -> CommitteeBylawVersion | None:
    """Finds the version that applied on a day.

    :param db: Database session.
    :param bylaw: The regulation.
    :param day: The day, e.g. the day of a meeting.
    :return: The newest version in force or superseded whose first day is not after ``day``;
        ``None`` before the first one applied.
    """
    return db.scalar(
        select(CommitteeBylawVersion)
        .where(
            CommitteeBylawVersion.bylaw_id == bylaw.id,
            CommitteeBylawVersion.status.in_(list(APPLIED_STATUSES)),
            CommitteeBylawVersion.in_force_from <= day,
        )
        .order_by(
            CommitteeBylawVersion.in_force_from.desc(),
            CommitteeBylawVersion.created_at.desc(),
            CommitteeBylawVersion.id.desc(),
        )
        .limit(1)
    )


def applying_version_id(day: date) -> ScalarSelect[uuid.UUID]:
    """Builds the id of the version that applies on a day, for a query over ``CommitteeBylaw``.

    A version put in force with a later day has the status "in force" from the moment it is entered.
    Until its day the one before it applies, although that one has the status "superseded" (#1088).

    :param day: The day, usually today.
    :return: The subquery, correlated to the regulation of the outer query.
    """
    each = aliased(CommitteeBylawVersion)
    return (
        select(each.id)
        .where(
            each.bylaw_id == CommitteeBylaw.id,
            each.status.in_(list(APPLIED_STATUSES)),
            each.in_force_from <= day,
        )
        # The order of ``list_versions``, so search and pages agree on two versions of one day
        .order_by(each.in_force_from.desc(), each.created_at.desc(), each.id.desc())
        .limit(1)
        .correlate(CommitteeBylaw)
        .scalar_subquery()
    )


def applying_version(
    versions: Iterable[CommitteeBylawVersion], day: date
) -> CommitteeBylawVersion | None:
    """Picks the version that applies on a day from the versions of a regulation.

    :param versions: Versions as ``list_versions`` returns them, the newest first.
    :param day: The day, usually today.
    :return: The version, see ``applying_version_id``; ``None`` while none applies.
    """
    for each in versions:
        # Every version that applied has a day (constraint ``in_force_has_day``)
        if (
            each.status in APPLIED_STATUSES
            and each.in_force_from is not None
            and each.in_force_from <= day
        ):
            return each
    return None


def shown_statuses(
    versions: Sequence[CommitteeBylawVersion], day: date
) -> dict[uuid.UUID, BylawStatus]:
    """Tells what to call each version on a day; the stored status knows no days.

    :param versions: Versions of one regulation as ``list_versions`` returns them.
    :param day: The day, usually today.
    :return: Status by version. ``in_force`` is only the one that applies, a version whose day is
        still to come counts as ``adopted``.
    """
    applying = applying_version(versions, day)
    shown = {}
    for each in versions:
        if each.status not in APPLIED_STATUSES:
            shown[each.id] = each.status
        elif each is applying:
            shown[each.id] = BylawStatus.IN_FORCE
        elif each.in_force_from is not None and each.in_force_from > day:
            shown[each.id] = BylawStatus.ADOPTED
        else:
            shown[each.id] = BylawStatus.SUPERSEDED
    return shown


def upcoming_version(
    versions: Iterable[CommitteeBylawVersion], day: date
) -> CommitteeBylawVersion | None:
    """Picks the next version that is entered but applies only later.

    :param versions: Versions of one regulation.
    :param day: The day, usually today.
    :return: The one with the nearest day after ``day``, ``None`` without one.
    """
    coming = [
        each
        for each in versions
        if each.status in APPLIED_STATUSES
        and each.in_force_from is not None
        and each.in_force_from > day
    ]
    return min(coming, key=lambda each: each.in_force_from, default=None)


# --- Comparison ------------------------------------------------------------------------------


def _moved(before: list[str], after: list[str]) -> set[str]:
    """Finds the keys that changed their place relative to the others.

    :param before: Keys in the earlier order.
    :param after: Keys in the later order.
    :return: Keys of both lists that are not part of the longest common run in the same order.
    """
    common_before = [key for key in before if key in set(after)]
    common_after = [key for key in after if key in set(before)]
    matcher = SequenceMatcher(None, common_before, common_after, autojunk=False)
    kept: set[str] = set()
    for block in matcher.get_matching_blocks():
        kept.update(common_before[block.a : block.a + block.size])
    return set(common_before) - kept


def _paragraph_keys(paragraphs: Sequence[ParagraphView]) -> list[str]:
    """Names the paragraphs of a section for the comparison: by number, else by place.

    :param paragraphs: Paragraphs in order.
    :return: One key each; numbers as written, paragraphs without one as ``#1``, ``#2``…
    """
    keys = []
    unnumbered = 0
    for paragraph in paragraphs:
        if paragraph.number is not None:
            keys.append(f"n:{paragraph.number}")
        else:
            unnumbered += 1
            keys.append(f"#{unnumbered}")
    return keys


def _normal(text: str) -> str:
    """Normalises a text for the comparison: line ends and surrounding blanks do not count.

    :param text: Markdown text.
    :return: The text for comparing.
    """
    return text.replace("\r\n", "\n").strip()


def _compare_paragraphs(
    before: Sequence[ParagraphView], after: Sequence[ParagraphView]
) -> list[ParagraphChange]:
    """Compares the paragraphs of one section.

    :param before: Paragraphs of the earlier version.
    :param after: Paragraphs of the later version.
    :return: Changes in the order of the later version, removed ones where they were.
    """
    keys_before = _paragraph_keys(before)
    keys_after = _paragraph_keys(after)
    by_before = dict(zip(keys_before, before, strict=True))
    by_after = dict(zip(keys_after, after, strict=True))
    moved = _moved(keys_before, keys_after)
    return [
        _paragraph_change(key, by_before.get(key), by_after.get(key), key in moved)
        for key in _merged_order(keys_before, keys_after)
    ]


def _paragraph_change(
    key: str, old: ParagraphView | None, new: ParagraphView | None, moved: bool
) -> ParagraphChange:
    """Judges one paragraph.

    :param key: Its key.
    :param old: In the earlier version.
    :param new: In the later version.
    :param moved: Whether it changed its place.
    :return: The change.
    """
    number = (new or old).number  # type: ignore[union-attr]
    if old is None:
        return ParagraphChange(number, Change.ADDED, None, new.text)  # type: ignore[union-attr]
    if new is None:
        return ParagraphChange(number, Change.REMOVED, old.text, None)
    if _normal(old.text) != _normal(new.text):
        return ParagraphChange(number, Change.CHANGED, old.text, new.text)
    return ParagraphChange(number, Change.MOVED if moved else Change.UNCHANGED, old.text, new.text)


def _merged_order(before: list[str], after: list[str]) -> list[str]:
    """Merges two orders of keys: the later order, removed keys after their former predecessor.

    :param before: Keys of the earlier version.
    :param after: Keys of the later version.
    :return: All keys once.
    """
    merged = list(after)
    placed = set(after)
    for index, key in enumerate(before):
        if key in placed:
            continue
        predecessor = next(
            (before[each] for each in range(index - 1, -1, -1) if before[each] in placed), None
        )
        merged.insert(merged.index(predecessor) + 1 if predecessor is not None else 0, key)
        placed.add(key)
    return merged


def compare(earlier: Sequence[SectionView], later: Sequence[SectionView]) -> list[SectionChange]:
    """Lines two outlines up per section number.

    A section is ``added`` or ``removed`` when its number is in one version only, ``changed`` when
    the heading or a paragraph differs, ``moved`` when only its place in the order differs and
    ``unchanged`` otherwise. Paragraphs match by number (those without one by their place among
    the unnumbered) and are judged the same way.

    :param earlier: Outline of the earlier version.
    :param later: Outline of the later version.
    :return: One entry per section number, in the order of the later version, removed sections
        after the one that preceded them.
    """
    by_before = {section.number: section for section in earlier}
    by_after = {section.number: section for section in later}
    keys_before = [section.number for section in earlier]
    keys_after = [section.number for section in later]
    moved = _moved(keys_before, keys_after)
    result = []
    for number in _merged_order(keys_before, keys_after):
        old, new = by_before.get(number), by_after.get(number)
        if old is None:
            result.append(
                SectionChange(
                    number,
                    Change.ADDED,
                    None,
                    new.heading,  # type: ignore[union-attr]
                    _compare_paragraphs([], new.paragraphs),  # type: ignore[union-attr]
                )
            )
            continue
        if new is None:
            result.append(
                SectionChange(
                    number,
                    Change.REMOVED,
                    old.heading,
                    None,
                    _compare_paragraphs(old.paragraphs, []),
                )
            )
            continue
        paragraphs = _compare_paragraphs(old.paragraphs, new.paragraphs)
        if old.heading != new.heading or any(
            each.change in (Change.ADDED, Change.CHANGED, Change.REMOVED, Change.MOVED)
            for each in paragraphs
        ):
            change = Change.CHANGED
        else:
            change = Change.MOVED if number in moved else Change.UNCHANGED
        result.append(SectionChange(number, change, old.heading, new.heading, paragraphs))
    return result
