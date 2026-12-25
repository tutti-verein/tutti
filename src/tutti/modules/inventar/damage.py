# SPDX-License-Identifier: AGPL-3.0-or-later
"""Damage and loss a member reports about an item issued to them (#425).

Under "Meine Ausrüstung" a member with ``inventar.eigene`` reports damage or loss of an item the
group issued to them, with a text and optionally a photo. The report becomes an open repair
(``maintenance.create_record``) of the primary group of the item, also when a partner group
issued it: maintenance stays with the owner like the history. The record keeps who reported it
(``InventoryMaintenance.reported_by_membership_id``) and what (``report_kind``), the history the
event ``damage_reported``. The photo is an attachment of the item like any other photo
(``attachments.add_attachment``: EXIF removed, storage quota, files gone on a rollback), linked
to the record and never the cover.

The member sees their own reports of the item with kind, their own text (``report_text``, not
the work those who look after the item write into ``description``), day and status, never costs,
company, invoice, result or notes (``MyReport``). Those who look after the inventory find the
open reports on the page "Wartung" (``open_reports``). Pages and the API check that the item is
issued to the member (``mine.my_item``) before calling ``report``.

A member of a partner group reports into the history of the owner group without actor
(``anonymous_actor``): that group sees "ein Mitglied von <Gruppe>", never the name.

Against misuse (#425 review): at most ``MAX_OPEN_REPORTS`` open reports per item and member and
at most ``MAX_REPORT_PHOTOS`` photos of reports per item (``ReportLimitError``), next to the rate
limit ``reports`` of the routes.
"""

import uuid
from collections.abc import Collection
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import date

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.history.actor import anonymous_actor
from tutti.i18n import _
from tutti.models import (
    AttachmentKind,
    Group,
    InventoryAttachment,
    InventoryItem,
    InventoryMaintenance,
    MaintenanceKind,
    MaintenanceStatus,
    Membership,
    ReportKind,
    User,
)
from tutti.modules.inventar.attachments import add_attachment, lock_item
from tutti.modules.inventar.maintenance import (
    MAX_LENGTHS,
    OPEN_STATUSES,
    REPORT_LABELS,
    STATUS_LABELS,
    MaintenanceValues,
    Report,
    Reporter,
    create_record,
    reporter_of,
    with_reporter,
)
from tutti.modules.inventar.service import InventoryConflict

# Longest text of a report, the length of the description of a record
MAX_REPORT_LENGTH = MAX_LENGTHS["description"]
# Open reports one member may have about one item; more wait until the first are dealt with
MAX_OPEN_REPORTS = 3
# Photos of reports per item, of all members, so reports never fill the 50 places of an item
MAX_REPORT_PHOTOS = 10


class ReportLimitError(InventoryConflict):
    """A report over the limits per item, with a German message at the field it concerns.

    The web shows it at its field, the API answers 409 with code ``too_many_reports``.
    """

    api_code = "too_many_reports"


@dataclass(frozen=True)
class MyReport:
    """A report as the member who made it sees it: no costs, company or notes.

    :param record: The maintenance record of the report.
    """

    record: InventoryMaintenance

    @property
    def id(self) -> uuid.UUID:
        """Names the record.

        :return: Id of the maintenance record.
        """
        return self.record.id

    @property
    def kind(self) -> ReportKind:
        """Tells what was reported.

        :return: Damage or loss.
        """
        assert self.record.report_kind is not None
        return self.record.report_kind

    @property
    def kind_label(self) -> str:
        """Names what was reported, in German.

        :return: ``Schaden`` or ``Verlust``.
        """
        return str(REPORT_LABELS[self.kind])

    @property
    def text(self) -> str:
        """Returns the text of the report as the member sent it.

        :return: ``report_text`` of the record, never the work, workshop or costs that those who
            look after the item write into ``description``.
        """
        assert self.record.report_text is not None
        return self.record.report_text

    @property
    def reported_on(self) -> date:
        """Tells the day of the report.

        :return: ``reported_on`` of the record.
        """
        return self.record.reported_on

    @property
    def status(self) -> MaintenanceStatus:
        """Tells where the report stands.

        :return: Status of the record.
        """
        return self.record.status

    @property
    def status_label(self) -> str:
        """Names where the report stands, in German.

        :return: e.g. ``Offen`` or ``Erledigt``.
        """
        return str(STATUS_LABELS[self.record.status])

    @property
    def is_open(self) -> bool:
        """Tells whether the report still waits for those who look after the item.

        :return: ``True`` while the record is open or in progress.
        """
        return self.record.status in OPEN_STATUSES

    @property
    def done_on(self) -> date | None:
        """Tells when the report was dealt with.

        :return: Day the record was finished, ``None`` before.
        """
        return self.record.done_on


def reports_by_item(
    db: Session, membership_id: uuid.UUID, item_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, list[MyReport]]:
    """Loads the reports one member made about some items, the newest first.

    :param db: Database session.
    :param membership_id: Membership of the member asking.
    :param item_ids: Items issued to the member, already loaded through their loans.
    :return: Reports per item; items without any are missing.
    """
    if not item_ids:
        return {}
    rows = db.scalars(
        select(InventoryMaintenance)
        .where(
            InventoryMaintenance.reported_by_membership_id == membership_id,
            InventoryMaintenance.item_id.in_(list(item_ids)),
        )
        .order_by(
            InventoryMaintenance.reported_on.desc(),
            InventoryMaintenance.created_at.desc(),
            InventoryMaintenance.id.desc(),
        )
    )
    found: dict[uuid.UUID, list[MyReport]] = {}
    for record in rows:
        found.setdefault(record.item_id, []).append(MyReport(record))
    return found


@dataclass(frozen=True)
class OpenReport:
    """A report of a member that waits for those who look after the item, for the page "Wartung".

    :param record: The maintenance record of the report.
    :param item: Its item.
    :param reporter: Who reported it, without the name of a member of another group.
    """

    record: InventoryMaintenance
    item: InventoryItem
    reporter: Reporter


def open_reports(db: Session, group: Group) -> list[OpenReport]:
    """Lists the reports of members about the group's own items that are not dealt with yet.

    :param db: Database session.
    :param group: The primary group of the items.
    :return: Open or in-progress reports, the oldest first, so nothing waits too long.
    """
    rows = db.execute(
        select(InventoryMaintenance, InventoryItem)
        .options(with_reporter())
        .join(InventoryItem, InventoryItem.id == InventoryMaintenance.item_id)
        .where(
            InventoryMaintenance.group_id == group.id,
            InventoryMaintenance.report_kind.is_not(None),
            InventoryMaintenance.status.in_(OPEN_STATUSES),
        )
        .order_by(
            InventoryMaintenance.reported_on,
            InventoryMaintenance.created_at,
            InventoryMaintenance.id,
        )
    ).all()
    found = []
    for record, item in rows:
        reporter = reporter_of(record)
        assert reporter is not None
        found.append(OpenReport(record, item, reporter))
    return found


def report(
    db: Session,
    settings: Settings,
    item: InventoryItem,
    membership: Membership,
    kind: ReportKind,
    text: str,
    *,
    user: User | None = None,
    photo: bytes | None = None,
    filename: str | None = None,
    check_quota: bool = True,
) -> MyReport:
    """Turns a member's report about an item issued to them into an open repair.

    :param db: Database session, the caller commits or, on an error, rolls back (the stored photo
        then goes again).
    :param settings: Settings naming the file store and the quota.
    :param item: The item, checked by the caller to be issued to the member (``mine.my_item``).
    :param membership: Membership of the member in the group that issued the item.
    :param kind: Damage or loss.
    :param text: What happened, required, at most ``MAX_REPORT_LENGTH`` characters.
    :param user: Who uploads the photo, the member's user.
    :param photo: Bytes of a photo (``attachment_files.read_upload``), ``None`` without.
    :param filename: Name of the uploaded photo.
    :param check_quota: Refuse a photo when the storage of the account is full; seeds leave it out.
    :return: The report.
    :raises InventoryError: For an empty or too long text, naming the field ``description``.
    :raises ReportLimitError: For a fourth open report of the member about the item (field
        ``description``) or an eleventh photo of reports of the item (field ``photo``).
    :raises AttachmentError: For a photo that is no picture, broken, or one too many for the item.
    :raises QuotaExceededError: When the account has used up its storage.
    :raises LookupError: When the item was deleted in the meantime.
    """
    # Parallel reports about the item count one after the other
    lock_item(db, item.id)
    _check_limits(db, item, membership, with_photo=photo is not None)
    # The owner group must not learn the name of a member of the partner group, also not from
    # events that listeners write at the flush, hence the flush inside the block
    partner = membership.group_id != item.group_id
    with anonymous_actor(db) if partner else nullcontext():
        record = _store(
            db, settings, item, membership, kind, text, user, photo, filename, check_quota
        )
        db.flush()
    return MyReport(record)


def _check_limits(
    db: Session, item: InventoryItem, membership: Membership, *, with_photo: bool
) -> None:
    """Refuses a report over the limits per item, against a member flooding it.

    :param db: Database session, the item is locked.
    :param item: The item.
    :param membership: Membership of the member.
    :param with_photo: Whether the report brings a photo.
    :raises ReportLimitError: Over ``MAX_OPEN_REPORTS`` or ``MAX_REPORT_PHOTOS``.
    """
    open_count = db.scalar(
        select(func.count()).where(
            InventoryMaintenance.item_id == item.id,
            InventoryMaintenance.reported_by_membership_id == membership.id,
            InventoryMaintenance.status.in_(OPEN_STATUSES),
        )
    )
    if open_count >= MAX_OPEN_REPORTS:
        raise ReportLimitError(
            _(
                "Zu diesem Gegenstand sind schon {count} Meldungen von dir offen. "
                "Bitte warte, bis das Inventar sie bearbeitet hat."
            ).format(count=MAX_OPEN_REPORTS),
            field="description",
        )
    if not with_photo:
        return
    photo_count = db.scalar(
        select(func.count())
        .select_from(InventoryAttachment)
        .join(InventoryMaintenance, InventoryMaintenance.id == InventoryAttachment.maintenance_id)
        .where(
            InventoryAttachment.item_id == item.id,
            InventoryAttachment.kind == AttachmentKind.PHOTO,
            InventoryMaintenance.report_kind.is_not(None),
        )
    )
    if photo_count >= MAX_REPORT_PHOTOS:
        raise ReportLimitError(
            _(
                "Zu diesem Gegenstand gibt es schon {count} Fotos aus Meldungen. "
                "Bitte melde ohne Foto."
            ).format(count=MAX_REPORT_PHOTOS),
            field="photo",
        )


def _store(
    db: Session,
    settings: Settings,
    item: InventoryItem,
    membership: Membership,
    kind: ReportKind,
    text: str,
    user: User | None,
    photo: bytes | None,
    filename: str | None,
    check_quota: bool,
) -> InventoryMaintenance:
    """Writes the repair of a report and its photo, in the actor the caller chose.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store and the quota.
    :param item: The item, locked.
    :param membership: Membership of the reporting member.
    :param kind: Damage or loss.
    :param text: What happened.
    :param user: Who uploads the photo.
    :param photo: Bytes of a photo, ``None`` without.
    :param filename: Name of the uploaded photo.
    :param check_quota: Refuse a photo when the storage of the account is full.
    :return: The new record.
    :raises InventoryError: For a text the record cannot take.
    :raises AttachmentError: For a photo that cannot be stored.
    :raises QuotaExceededError: When the account has used up its storage.
    """
    record = create_record(
        db,
        item,
        MaintenanceValues(
            kind=MaintenanceKind.REPAIR, status=MaintenanceStatus.OPEN, description=text
        ),
        report=Report(kind, membership),
    )
    if photo is not None:
        add_attachment(
            db,
            settings,
            item,
            AttachmentKind.PHOTO,
            photo,
            filename,
            user=user,
            check_quota=check_quota,
            cover=False,
            maintenance=record,
        )
    return record
