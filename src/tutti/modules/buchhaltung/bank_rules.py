# SPDX-License-Identifier: AGPL-3.0-or-later
"""Rules that fill in the entry of a transaction (#696).

A rule says: money of this direction from or to this IBAN, or with this text, goes to that ledger
account and cost center. It only fills in the form of a new entry, somebody still looks at it and
books. The form of an entry offers to remember what was chosen; the same condition again changes
the rule instead of adding a second one.

The IBAN is stored encrypted, so rules are compared after decrypting them. A club has a few dozen.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from tutti import data_crypto
from tutti.config import Settings
from tutti.error_codes import coded
from tutti.i18n import _
from tutti.iban import iban_hint, normalize_iban, valid_iban
from tutti.models import (
    AccountingBankRule,
    AccountingBankTransaction,
    AccountingCostCenter,
    AccountingLedgerAccount,
    EntryDirection,
    LedgerKind,
)
from tutti.modules.buchhaltung.bank_files import comparable
from tutti.modules.buchhaltung.errors import AccountingError, UnknownObjectError
from tutti.modules.buchhaltung.setup import lock_books

MAX_RULES = 500
TEXT_LENGTH = 100
# Shorter texts would fit nearly everything
MIN_TEXT = 3


@dataclass(frozen=True)
class RuleValues:
    """What a rule says; the names are those of ``AccountingBankRule``.

    :param iban: IBAN of the other side in clear, empty for any.
    """

    direction: EntryDirection
    ledger_account_id: uuid.UUID
    cost_center_id: uuid.UUID | None = None
    iban: str = ""
    counterparty: str = ""
    search_text: str = ""


def _clear_iban(settings: Settings, token: str) -> str:
    """Decrypts an IBAN as far as the server can.

    :param settings: Settings of the app with the key for the bank data.
    :param token: Stored value.
    :return: The IBAN, empty for none or without a fitting key.
    """
    if not token:
        return ""
    try:
        return data_crypto.decrypt(settings, token)
    except data_crypto.DataLockedError:
        return ""


def list_rules(db: Session, account_id: uuid.UUID) -> Sequence[AccountingBankRule]:
    """Lists the rules of the club.

    :param db: Database session.
    :param account_id: The account.
    :return: Rules by name and text.
    """
    rule = AccountingBankRule
    return db.scalars(
        select(rule)
        .where(rule.account_id == account_id)
        .options(joinedload(rule.ledger_account), joinedload(rule.cost_center))
        .order_by(rule.counterparty, rule.search_text, rule.created_at, rule.id)
        .execution_options(populate_existing=True)
    ).all()


def find_rule(db: Session, account_id: uuid.UUID, rule_id: uuid.UUID) -> AccountingBankRule:
    """Loads a rule of the club, freshly read.

    :param db: Database session.
    :param account_id: The account.
    :param rule_id: Its id.
    :return: The rule.
    :raises UnknownObjectError: When the club has none with this id.
    """
    rule = AccountingBankRule
    found = db.scalar(
        select(rule)
        .where(rule.id == rule_id, rule.account_id == account_id)
        .options(joinedload(rule.ledger_account), joinedload(rule.cost_center))
        .execution_options(populate_existing=True)
    )
    if found is None:
        raise UnknownObjectError
    return found


def _check_target(
    db: Session, account_id: uuid.UUID, values: RuleValues, kept: AccountingBankRule | None
) -> None:
    """Checks ledger account and cost center of a rule.

    :param db: Database session.
    :param account_id: The account.
    :param values: The rule.
    :param kept: The rule that is changed; what it already names may be archived.
    :raises AccountingError: For one that does not exist here, is archived or holds money.
    """
    ledger = db.get(AccountingLedgerAccount, values.ledger_account_id)
    if ledger is None or ledger.account_id != account_id or ledger.kind == LedgerKind.MONEY:
        raise AccountingError(_("Dieses Sachkonto gibt es nicht."), field="ledger_account_id")
    if ledger.archived and not (kept and kept.ledger_account_id == ledger.id):
        raise coded(
            AccountingError(
                _("Das Sachkonto „%(name)s“ ist archiviert.") % {"name": ledger.name},
                field="ledger_account_id",
            ),
            "archived",
        )
    if values.cost_center_id is None:
        return
    center = db.get(AccountingCostCenter, values.cost_center_id)
    if center is None or center.account_id != account_id:
        raise AccountingError(_("Diese Kostenstelle gibt es nicht."), field="cost_center_id")
    if center.archived and not (kept and kept.cost_center_id == center.id):
        raise coded(
            AccountingError(
                _("Die Kostenstelle „%(name)s“ ist archiviert.") % {"name": center.name},
                field="cost_center_id",
            ),
            "archived",
        )


def _clean(values: RuleValues) -> tuple[str, str]:
    """Checks the condition of a rule.

    :param values: The rule.
    :return: IBAN and text without blanks around them.
    :raises AccountingError: When both are missing or one is wrong.
    """
    iban, text = normalize_iban(values.iban), " ".join(values.search_text.split())
    if values.direction == EntryDirection.TRANSFER:
        raise AccountingError(_("Eine Regel gilt für Einnahmen oder Ausgaben."), field="direction")
    if iban and not valid_iban(iban):
        raise AccountingError(_("Die IBAN ist ungültig. Bitte prüfe sie."), field="iban")
    if text and len(comparable(text)) < MIN_TEXT:
        raise AccountingError(
            _("Der Suchtext braucht mindestens %(min)s Buchstaben oder Ziffern.")
            % {"min": MIN_TEXT},
            field="search_text",
        )
    if len(text) > TEXT_LENGTH:
        raise AccountingError(
            _("Der Text darf höchstens %(max)s Zeichen lang sein.") % {"max": TEXT_LENGTH},
            field="search_text",
        )
    return iban, text


def save_rule(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    values: RuleValues,
    rule_id: uuid.UUID | None = None,
    keep_iban: bool = False,
) -> AccountingBankRule:
    """Adds a rule or changes one; the same condition again changes the one that has it.

    :param db: Database session.
    :param settings: Settings of the app with the key for the bank data.
    :param account_id: The account.
    :param values: What the rule says.
    :param rule_id: Rule to change, ``None`` for a new one.
    :param keep_iban: Keep the stored IBAN of the rule, nobody sees it in full to send it again.
    :return: The rule, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad value, no condition or too many rules.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    """
    lock_books(db, account_id)
    rule = find_rule(db, account_id, rule_id) if rule_id else None
    iban, text = _clean(values)
    if not (iban or text or (rule and keep_iban and rule.iban_token)):
        raise AccountingError(
            _("Eine Regel braucht eine IBAN oder einen Suchtext."), field="search_text"
        )
    if rule is None:
        rule = next(
            (
                each
                for each in list_rules(db, account_id)
                if each.direction == values.direction
                and comparable(each.search_text) == comparable(text)
                and bool(each.iban_token) == bool(iban)
                and _clear_iban(settings, each.iban_token) == iban
            ),
            None,
        )
    _check_target(db, account_id, values, rule)
    if rule is None:
        count = select(func.count()).select_from(AccountingBankRule)
        if db.scalar(count.where(AccountingBankRule.account_id == account_id)) >= MAX_RULES:
            raise AccountingError(
                _("Es gibt schon %(max)s Regeln. Lösche zuerst eine.") % {"max": MAX_RULES},
                409,
                api_code="limit_reached",
            )
        rule = AccountingBankRule(account_id=account_id)
        db.add(rule)
    rule.direction = values.direction
    rule.search_text = text
    rule.ledger_account_id = values.ledger_account_id
    rule.cost_center_id = values.cost_center_id
    rule.counterparty = values.counterparty.strip()[:200]
    if iban:
        rule.iban_token, rule.iban_hint = data_crypto.encrypt(settings, iban), iban_hint(iban)
    elif not keep_iban:
        rule.iban_token, rule.iban_hint = "", ""
    db.flush()
    return rule


def change_rule(
    db: Session,
    settings: Settings,
    account_id: uuid.UUID,
    rule_id: uuid.UUID,
    changes: Mapping[str, Any],
) -> AccountingBankRule:
    """Changes some values of a rule.

    :param db: Database session.
    :param settings: Settings of the app.
    :param account_id: The account.
    :param rule_id: The rule.
    :param changes: New values by name of ``RuleValues``; an empty ``iban`` keeps the stored one,
        ``clear_iban`` removes it.
    :return: The rule, flushed.
    :raises UnknownObjectError: When the club has none with this id.
    :raises AccountingError: For a bad value or no condition left.
    :raises DataLockedError: For an IBAN without ``DATA_ENCRYPTION_KEY``.
    """
    lock_books(db, account_id)
    rule = find_rule(db, account_id, rule_id)
    changes = dict(changes)
    clear = bool(changes.pop("clear_iban", False))
    current = {
        name: getattr(rule, name)
        for name in (
            "direction",
            "ledger_account_id",
            "cost_center_id",
            "counterparty",
            "search_text",
        )
    }
    values = RuleValues(**{**current, **changes})
    return save_rule(db, settings, account_id, values, rule_id, keep_iban=not clear)


def delete_rule(db: Session, account_id: uuid.UUID, rule_id: uuid.UUID) -> None:
    """Deletes a rule; entries made with it stay.

    :param db: Database session.
    :param account_id: The account.
    :param rule_id: The rule.
    :raises UnknownObjectError: When the club has none with this id.
    """
    lock_books(db, account_id)
    db.delete(find_rule(db, account_id, rule_id))
    db.flush()


def remember(
    db: Session,
    settings: Settings,
    transaction: AccountingBankTransaction,
    ledger_account_id: uuid.UUID,
    cost_center_id: uuid.UUID | None,
    search_text: str = "",
) -> AccountingBankRule:
    """Makes a rule from how a transaction was booked.

    :param db: Database session.
    :param settings: Settings of the app.
    :param transaction: The transaction.
    :param ledger_account_id: Ledger account of its entry.
    :param cost_center_id: Cost center of its entry.
    :param search_text: Text the rule looks for, empty for the IBAN of the transaction.
    :return: The rule, flushed.
    :raises AccountingError: When the transaction has no readable IBAN or the text is too short.
    """
    iban = "" if search_text.strip() else _clear_iban(settings, transaction.iban_token)
    if not iban and not search_text.strip():
        raise AccountingError(
            _("Zu diesem Umsatz ist keine IBAN gespeichert. Nimm stattdessen einen Suchtext."),
            field="remember",
        )
    return save_rule(
        db,
        settings,
        transaction.account_id,
        RuleValues(
            direction=EntryDirection.IN if transaction.amount > 0 else EntryDirection.OUT,
            ledger_account_id=ledger_account_id,
            cost_center_id=cost_center_id,
            iban=iban,
            counterparty=transaction.counterparty,
            search_text=search_text,
        ),
    )


def rule_for(
    db: Session, settings: Settings, transaction: AccountingBankTransaction
) -> AccountingBankRule | None:
    """Finds the rule that fits a transaction best.

    :param db: Database session.
    :param settings: Settings of the app.
    :param transaction: The transaction.
    :return: The rule with IBAN and text before one with the IBAN before one with the longest text;
        ``None`` when none fits or its accounts are archived.
    """
    direction = EntryDirection.IN if transaction.amount > 0 else EntryDirection.OUT
    said = comparable(
        f"{transaction.counterparty} {transaction.purpose} {transaction.booking_text}"
    )
    iban = _clear_iban(settings, transaction.iban_token)
    fitting = []
    for rule in list_rules(db, transaction.account_id):
        if rule.direction != direction or rule.ledger_account.archived:
            continue
        if rule.cost_center and rule.cost_center.archived:
            continue
        if rule.search_text and comparable(rule.search_text) not in said:
            continue
        if rule.iban_token and not (iban and _clear_iban(settings, rule.iban_token) == iban):
            continue
        fitting.append(rule)
    return max(
        fitting, key=lambda rule: (bool(rule.iban_token), len(rule.search_text)), default=None
    )
