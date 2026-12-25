# SPDX-License-Identifier: AGPL-3.0-or-later
"""The report of an audit (#704): preview, closing the audit and the stored PDF.

Closing checks the locked books once more, draws the report and freezes the audit with it: what was
handed to the assembly is what stays here, its checksum is in the audit log of the books. Whatever
the auditors did not get to is named in the report, it does not stop them from closing.
"""

import hashlib
import logging
import uuid

from sqlalchemy.orm import Session

from tutti.clock import today
from tutti.config import Settings
from tutti.file_cleanup import delete_after_rollback
from tutti.filestore import file_store
from tutti.i18n import _
from tutti.models import AccountingAudit, AuditAdvice, Group, QuotaMetric, User
from tutti.models.base import utc_now
from tutti.modules.buchhaltung import audit, audit_view, audits
from tutti.modules.buchhaltung.audit_pdf import AuditReport, render_audit
from tutti.modules.buchhaltung.errors import AccountingError
from tutti.quotas.usage import ensure_room
from tutti.storage import accounting_document_key

logger = logging.getLogger(__name__)

MAX_FINDINGS = 5000


def collect(
    db: Session, row: AccountingAudit, advice: AuditAdvice | None = None, findings: str = ""
) -> AuditReport:
    """Collects what the report says, as the books are now.

    :param db: Database session.
    :param row: The audit.
    :param advice: The recommendation, ``None`` for a preview.
    :param findings: What the auditors write themselves.
    :return: The report.
    """
    return AuditReport(
        audit=row,
        check=audit_view.check_period(db, row),
        figures=audit_view.mark_figures(db, row),
        talked=audit_view.talked_about(db, row),
        advice=advice,
        findings=findings,
        created_at=utc_now(),
    )


def close_audit(
    db: Session,
    settings: Settings,
    group: Group,
    audit_id: uuid.UUID,
    user: User,
    advice: AuditAdvice,
    findings: str = "",
    version: int | None = None,
) -> AccountingAudit:
    """Closes an audit with its report; there is no way back.

    :param db: Database session.
    :param settings: Settings naming the file store and the quotas.
    :param group: The leading group, its design is used.
    :param audit_id: The audit.
    :param user: One of its auditors.
    :param advice: Whether they recommend the discharge.
    :param findings: What they write themselves.
    :param version: Number of notes in the whole audit the page showed, ``None`` when it does not
        matter.
    :return: The closed audit, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: When it is closed already, somebody else asks, nothing was checked, the
        text is too long, something was noted meanwhile, or an objection to the discharge has
        no reason.
    :raises QuotaExceededError: When the storage of the account is full.
    """
    findings = findings.strip()
    if len(findings) > MAX_FINDINGS:
        raise AccountingError(
            _("Der Text darf höchstens %(count)s Zeichen haben.") % {"count": MAX_FINDINGS},
            field="findings",
        )
    if advice == AuditAdvice.NO_DISCHARGE and not findings:
        raise AccountingError(
            _("Bitte schreib, warum ihr die Entlastung nicht empfehlt."), field="findings"
        )
    # The counter of the storage is locked before the books, as everywhere
    ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE)
    row = audits.lock_audit(db, group.account_id, audit_id, user)
    audit.check_books(db, group.account_id)
    report = collect(db, row, advice, findings)
    if version is not None and version != report.figures.notes:
        raise AccountingError(
            _("In dieser Kassenprüfung gibt es inzwischen neue Vermerke. Bitte sieh sie dir an."),
            409,
            api_code="version_conflict",
        )
    if not report.figures.checked:
        raise AccountingError(
            _("Es ist noch keine Buchung geprüft. Zieh zuerst eine Stichprobe."), 409
        )
    content, store = render_audit(settings, group, report), file_store(settings)
    key = accounting_document_key(group.account_id, today().year, f"{uuid.uuid4()}.pdf")
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, content)
    row.storage_key, row.size = key, len(content)
    row.sha256 = hashlib.sha256(content).hexdigest()
    row.advice, row.findings = advice, findings
    row.closed_at, row.closed_by_id = report.created_at, user.id
    db.flush()
    audits.log_closed(db, row)
    return row


def file_name(row: AccountingAudit) -> str:
    """Names the download of a report.

    :param row: The audit.
    :return: For example ``kassenpruefung-2026.pdf``, ASCII only.
    """
    year = row.fiscal_year
    whole = (row.starts_on, row.ends_on) == (year.starts_on, year.ends_on)
    period = year.name if whole else f"{row.starts_on.isoformat()}_{row.ends_on.isoformat()}"
    state = "" if row.closed_at else "-vorschau"
    return f"kassenpruefung-{period.replace('/', '-')}{state}.pdf"


def report_pdf(db: Session, settings: Settings, group: Group, row: AccountingAudit) -> bytes:
    """Reads the report of a closed audit, or draws a preview of an open one.

    :param db: Database session.
    :param settings: Settings naming the file store.
    :param group: The leading group.
    :param row: The audit.
    :return: The PDF file.
    :raises AccountingError: When the stored file is missing or was changed.
    """
    if row.storage_key is None:
        return render_audit(settings, group, collect(db, row))
    try:
        with file_store(settings).local_path(row.storage_key) as path:
            content = path.read_bytes()
    except Exception:  # store errors: OSError, botocore ClientError
        logger.exception("The report of an audit could not be read")
        content = b""
    if hashlib.sha256(content).hexdigest() != row.sha256:
        raise AccountingError(
            _("Die Datei des Prüfberichts fehlt oder wurde verändert."),
            409,
            api_code="file_damaged",
        )
    return content
