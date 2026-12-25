# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo data of the audit of the books (#704): two auditors who looked at the demo club.

The year before is audited and closed with its report, one entry with a question and its answer. The
running books are being audited: a sample is drawn, some of it checked, one question waits for the
treasurer. The auditors are two of the invented members. Questions and answers are invented.
"""

from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings
from tutti.groups.roles import standard_role
from tutti.models import (
    AccountingAudit,
    AccountingAuditMark,
    AccountingFiscalYear,
    AuditAdvice,
    AuditMarkState,
    Group,
    Membership,
    User,
)
from tutti.modules.buchhaltung import audit_report, audits
from tutti.seed.members import SUBJECT_PREFIX

# Which of the invented members audit; the first ones have other tasks in the demo
AUDITORS = (5, 6)
ROLE = "kassenpruefer"
SAMPLE = 8
FINDINGS = (
    "Die Kasse ist übersichtlich geführt, alle Fragen wurden sofort beantwortet. Wir empfehlen, "
    "Barbelege noch am selben Tag zu fotografieren."
)


def _marks(db: Session, row: AccountingAudit) -> list[AccountingAuditMark]:
    """Reads the drawn entries of an audit.

    :param db: Database session.
    :param row: The audit.
    :return: The marks by the number of their entry.
    """
    marks = db.scalars(select(AccountingAuditMark).where(AccountingAuditMark.audit_id == row.id))
    return sorted(marks, key=lambda mark: mark.entry.number)


def seed_audits(
    db: Session,
    settings: Settings,
    group: Group,
    before: AccountingFiscalYear,
    running: AccountingFiscalYear,
) -> None:
    """Writes a closed audit and one that is going on.

    :param db: Database session, the caller commits.
    :param settings: Settings naming the file store.
    :param group: Leading group of the books.
    :param before: The closed fiscal year.
    :param running: The newest fiscal year something is booked in.
    """
    members = db.execute(
        select(Membership, User)
        .join(User, Membership.user_id == User.id)
        .where(Membership.group_id == group.id, User.oidc_subject.startswith(SUBJECT_PREFIX))
        .order_by(User.oidc_subject)
    ).all()
    if len(members) <= max(AUDITORS):
        return
    treasurer = members[0][1]
    first, second = (members[index][1] for index in AUDITORS)
    for index in AUDITORS:
        members[index][0].roles.append(standard_role(db, group.id, ROLE))
    db.flush()
    account_id = group.account_id

    def begin(year: AccountingFiscalYear) -> AccountingAudit:
        """Starts an audit of a year and draws a sample.

        :param year: The year.
        :return: The audit.
        """
        values = audits.AuditValues(fiscal_year_id=year.id, auditor_ids=[first.id, second.id])
        row = audits.start_audit(db, group, first, values)
        audits.draw_sample(db, account_id, row.id, first, size=SAMPLE)
        return row

    def note(
        row: AccountingAudit,
        mark: AccountingAuditMark,
        user: User,
        state: AuditMarkState,
        text: str = "",
    ) -> None:
        """Marks a drawn entry.

        :param row: The audit.
        :param mark: The mark of the entry.
        :param user: Who looked at it.
        :param state: What they think.
        :param text: What they wrote.
        """
        audits.mark_entry(db, account_id, row.id, mark.entry_id, user, state, text)

    done = begin(before)
    asked, *others = _marks(db, done)
    note(done, asked, first, AuditMarkState.QUESTION, "Wo ist das beschlossen worden?")
    audits.answer_question(
        db,
        account_id,
        done.id,
        asked.entry_id,
        treasurer,
        "Der Ausschuss in der Sitzung davor, das Protokoll liegt im Ordner.",
    )
    note(done, asked, first, AuditMarkState.CHECKED)
    for index, mark in enumerate(others):
        note(done, mark, (first, second)[index % 2], AuditMarkState.CHECKED)
    audit_report.close_audit(db, settings, group, done.id, second, AuditAdvice.DISCHARGE, FINDINGS)

    going_on = begin(running)
    waiting, *rest = _marks(db, going_on)
    note(
        going_on,
        waiting,
        second,
        AuditMarkState.QUESTION,
        "Gibt es dazu noch eine Rechnung oder einen Beschluss?",
    )
    for mark in rest[: SAMPLE // 2]:
        note(going_on, mark, first, AuditMarkState.CHECKED)
    db.flush()
