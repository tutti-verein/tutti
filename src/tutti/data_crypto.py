# SPDX-License-Identifier: AGPL-3.0-or-later
"""Encryption of sensitive data at rest, one key for every module (#719).

Sensitive values (the IBAN of a person, of a bank account of the club and of whoever pays the club
or gets money from it, the file of a fee run; later further personal data) are stored encrypted in
the database (Fernet: AES-128-CBC with HMAC), so a copy of the database or of a backup does not
show them. The key is the secret ``DATA_ENCRYPTION_KEY``; during a rotation the former key stands
in ``DATA_ENCRYPTION_KEY_PREVIOUS`` and is only used to read.
Without a key Tutti runs normally: ``available`` is false and the encrypted data (e.g. bank data
and SEPA mandates) are locked with a hint. Nothing here logs or returns a clear value except
``decrypt``.

Command line (run inside the app container, the key comes from the environment):

* ``python -m tutti.data_crypto new`` prints a fresh key.
* ``python -m tutti.data_crypto rekey`` re-encrypts every value that still has the former key
  with the current one (after the former key moved to ``DATA_ENCRYPTION_KEY_PREVIOUS``) and prints
  how many it changed. The app may go on running, and a run that was cut off is simply started
  again. Only when it ends without an error does nothing need the former key any more.
"""

import logging
import sys
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any, Protocol

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from pydantic import SecretStr
from sqlalchemy import inspect, select, tuple_, update
from sqlalchemy.orm import Session

from tutti.config import Settings

logger = logging.getLogger(__name__)

# Rows re-encrypted in one transaction; until it ends nobody else can change them
REKEY_ROWS = 500
# The same for whole files, one can have more than a megabyte
REKEY_FILES = 5
# How often it goes through all tables for values that got the former key meanwhile
REKEY_ROUNDS = 3


class DataLockedError(RuntimeError):
    """No usable ``DATA_ENCRYPTION_KEY`` is set, or a stored value does not fit the keys."""


class KeySource(Protocol):
    """What reading needs from the settings: the current and the former key."""

    @property
    def data_encryption_key(self) -> SecretStr:
        """The current key, empty when none is set."""

    @property
    def data_encryption_key_previous(self) -> SecretStr:
        """The former key during a rotation, otherwise empty."""


@dataclass(frozen=True)
class EncryptionKeys:
    """The keys alone, for commands that run without the settings of the app.

    :param data_encryption_key: Value of ``DATA_ENCRYPTION_KEY``.
    :param data_encryption_key_previous: Value of ``DATA_ENCRYPTION_KEY_PREVIOUS``.
    """

    data_encryption_key: SecretStr = field(default=SecretStr(""))
    data_encryption_key_previous: SecretStr = field(default=SecretStr(""))


def _keys(settings: KeySource) -> list[Fernet]:
    """Builds the Fernet objects of the current and the former key.

    :param settings: Settings of the app or the keys alone.
    :return: The current key first, then the former one; empty without a key.
    :raises DataLockedError: When a key is set but is no valid Fernet key.
    """
    result: list[Fernet] = []
    for secret in (settings.data_encryption_key, settings.data_encryption_key_previous):
        value = secret.get_secret_value().strip()
        if not value:
            continue
        try:
            result.append(Fernet(value.encode()))
        except (ValueError, TypeError) as error:
            raise DataLockedError("DATA_ENCRYPTION_KEY is not a valid key") from error
    return result


def available(settings: Settings) -> bool:
    """Tells whether bank data can be stored and read.

    :param settings: Settings of the app.
    :return: ``True`` with a valid ``DATA_ENCRYPTION_KEY``.
    """
    if not settings.data_encryption_key.get_secret_value().strip():
        return False
    try:
        return bool(_keys(settings))
    except DataLockedError:
        return False


def warn_about_invalid_keys(settings: Settings) -> None:
    """Tells the operator at the start that a set key is no valid Fernet key (#977).

    Without a check the bank data would just stay locked and the cause would only show in a
    page hint. An empty key is a valid choice (the data stay locked on purpose) and is not
    reported. The log names the variable, never its value.

    :param settings: Settings of the app.
    """
    for name, secret in (
        ("DATA_ENCRYPTION_KEY", settings.data_encryption_key),
        ("DATA_ENCRYPTION_KEY_PREVIOUS", settings.data_encryption_key_previous),
    ):
        value = secret.get_secret_value().strip()
        if not value:
            continue
        try:
            Fernet(value.encode())
        except (ValueError, TypeError):
            logger.warning(
                "%s is set but is no valid key, the encrypted data stay locked; "
                "create one with: python -m tutti.data_crypto new",
                name,
            )


def encrypt(settings: Settings, text: str) -> str:
    """Encrypts a text with the current key.

    :param settings: Settings of the app.
    :param text: The clear text (an IBAN).
    :return: The token as text.
    :raises DataLockedError: Without a valid current key.
    """
    if not available(settings):
        raise DataLockedError("DATA_ENCRYPTION_KEY is not set")
    return (
        Fernet(settings.data_encryption_key.get_secret_value().strip().encode())
        .encrypt(text.encode())
        .decode()
    )


def decrypt(settings: KeySource, token: str) -> str:
    """Decrypts a token with the current or the former key.

    :param settings: Settings of the app or the keys alone.
    :param token: A value made by ``encrypt``.
    :return: The clear text.
    :raises DataLockedError: Without a key or when no key fits the token.
    """
    keys = _keys(settings)
    if not keys:
        raise DataLockedError("DATA_ENCRYPTION_KEY is not set")
    try:
        return MultiFernet(keys).decrypt(token.encode()).decode()
    except InvalidToken as error:
        raise DataLockedError("the stored value does not fit DATA_ENCRYPTION_KEY") from error


def renew(settings: Settings, token: str) -> str:
    """Encrypts a stored value anew, for whoever copies it from one row to another.

    A plain copy could keep the former key alive: ``rekey`` may be through with the table it goes
    to while the row it comes from is still to be done.

    :param settings: Settings of the app.
    :param token: A value made by ``encrypt``.
    :return: The same value with the current key; the token as it is when no key can read it.
    """
    try:
        return encrypt(settings, decrypt(settings, token))
    except DataLockedError:
        return token


def new_key() -> str:
    """Makes a fresh key.

    :return: A url-safe base64 key of 32 bytes.
    """
    return Fernet.generate_key().decode()


def _encrypted_columns() -> tuple[Any, ...]:
    """Lists the columns with an encrypted value.

    :return: Attributes of the models; the empty text stands for no value.
    """
    from tutti.models import (
        AccountingBankRule,
        AccountingBankTransaction,
        AccountingExpenseClaim,
        AccountingExpensePayment,
        AccountingMoneyAccount,
        AccountingPayoutDetails,
        RegisterBankAccount,
        RegisterCreditor,
        RegisterFeeRun,
        RegisterSettings,
    )

    return (
        RegisterBankAccount.iban_token,
        RegisterSettings.iban_token,
        RegisterCreditor.iban_token,
        # A whole file with the IBANs of a fee run
        RegisterFeeRun.file_token,
        AccountingMoneyAccount.iban_token,
        AccountingBankTransaction.iban_token,
        AccountingBankRule.iban_token,
        AccountingExpenseClaim.iban_token,
        AccountingExpensePayment.iban_token,
        AccountingPayoutDetails.iban_token,
    )


def _block_size(column: Any) -> int:
    """Tells how many rows are read and locked at once.

    :param column: One of ``_encrypted_columns``.
    :return: Few for whole files, so neither memory nor the locks last long.
    """
    return REKEY_FILES if column.key == "file_token" else REKEY_ROWS


def count_unreadable(db: Session, keys: KeySource) -> tuple[int, int]:
    """Tries to decrypt every stored value, to tell whether the keys fit a database.

    :param db: Database session, only read.
    :param keys: Settings of the app or the keys alone; no or an invalid key reads nothing.
    :return: Number of encrypted values and how many of them cannot be read.
    """
    counts = [_count_in(db, keys, column) for column in _encrypted_columns()]
    return sum(total for total, _lost in counts), sum(lost for _total, lost in counts)


def _count_in(db: Session, keys: KeySource, column: Any) -> tuple[int, int]:
    """Tries to decrypt every stored value of one column.

    :param db: Database session, only read.
    :param keys: Settings of the app or the keys alone.
    :param column: One of ``_encrypted_columns``.
    :return: Number of encrypted values and how many of them cannot be read.
    """
    total = unreadable = 0
    tokens = select(column).where(column != "")
    for token in db.scalars(tokens.execution_options(yield_per=_block_size(column))):
        total += 1
        try:
            decrypt(keys, token)
        except DataLockedError:
            unreadable += 1
    return total, unreadable


def _locked_blocks(db: Session, column: Any) -> Iterator[list[tuple[tuple[Any, ...], str]]]:
    """Reads the encrypted values of a column in blocks, each locked until the caller commits.

    :param db: Database session.
    :param column: One of ``_encrypted_columns``.
    :return: Iterator over blocks of primary key and token as they are now.
    """
    keys = tuple(inspect(column.class_).primary_key)
    block = select(*keys, column).where(column != "").order_by(*keys)
    # FOR NO KEY UPDATE: rows that merely refer to one of these can still be added elsewhere
    block = block.limit(_block_size(column)).with_for_update(key_share=True)
    query = block
    while rows := db.execute(query).all():
        yield [(tuple(row[:-1]), row[-1]) for row in rows]
        query = block.where(tuple_(*keys) > tuple_(*rows[-1][:-1]))


def _is_current(settings: Settings, token: str) -> bool:
    """Tells whether a stored value has the current key.

    :param settings: Settings of the app.
    :param token: A value made by ``encrypt``.
    :return: ``False`` when it needs the former key.
    """
    try:
        decrypt(EncryptionKeys(settings.data_encryption_key), token)
    except DataLockedError:
        return False
    return True


def rekey(db: Session, settings: Settings) -> int:
    """Re-encrypts every stored value that has the former key, next to the running app.

    Every row is locked before it is read, so a value somebody changes meanwhile is never put back
    to the former one. Each block is **committed here**, nobody has to wait for all of them. At the
    end it looks for values that got the former key meanwhile and does them as well.

    :param db: Database session.
    :param settings: Settings of the app, the current key must be set.
    :return: How many rows were rewritten.
    :raises DataLockedError: Without a key or when a row fits neither key; nothing is rewritten
        when that is so from the start. Also when values with the former key keep coming.
    """
    if not available(settings):
        raise DataLockedError("DATA_ENCRYPTION_KEY is not set")
    lost = {
        column.class_.__tablename__: unreadable
        for column in _encrypted_columns()
        if (unreadable := _count_in(db, settings, column)[1])
    }
    if lost:
        where = ", ".join(f"{table}: {number}" for table, number in sorted(lost.items()))
        raise DataLockedError(
            f"nothing was changed, some values fit neither DATA_ENCRYPTION_KEY nor "
            f"DATA_ENCRYPTION_KEY_PREVIOUS ({where}); set the key they were made with, or enter "
            "these IBANs again or remove them, then run rekey again; the file of a fee run "
            "(register_fee_runs) cannot be made again, empty its file_token in the database"
        )
    count = left = 0
    for _round in range(REKEY_ROUNDS):
        count += _rekey_tables(db, settings)
        left = count_unreadable(db, EncryptionKeys(settings.data_encryption_key))[1]
        if not left:
            return count
    raise DataLockedError(
        f"{left} value(s) still need DATA_ENCRYPTION_KEY_PREVIOUS, keep it; something goes on "
        "writing with the former key: restart every process of the app and run rekey again"
    )


def _rekey_tables(db: Session, settings: Settings) -> int:
    """Goes through all tables once and commits after each block.

    :param db: Database session.
    :param settings: Settings of the app.
    :return: How many rows were rewritten.
    :raises DataLockedError: When a row fits neither key.
    """
    count = 0
    for column in _encrypted_columns():
        model = column.class_
        keys = tuple(inspect(model).primary_key)
        for block in _locked_blocks(db, column):
            former = [(key, token) for key, token in block if not _is_current(settings, token)]
            for key, token in former:
                # No change for the apps: they never see the token, only the hint
                db.execute(
                    update(model)
                    .where(*(each == value for each, value in zip(keys, key, strict=True)))
                    .values({column.key: encrypt(settings, decrypt(settings, token))})
                )
            count += len(former)
            db.commit()
    return count


def main(argv: list[str]) -> int:
    """Runs the command line.

    :param argv: ``new`` or ``rekey``.
    :return: The exit code.
    """
    if argv[:1] == ["new"]:
        print(new_key())
        return 0
    if argv[:1] == ["rekey"]:
        from sqlalchemy.orm import sessionmaker

        from tutti.config import get_settings
        from tutti.db import make_engine

        settings = get_settings()
        with sessionmaker(make_engine(settings.database_url))() as db:
            try:
                changed = rekey(db, settings)
            except DataLockedError as error:
                print(f"error: {error}", file=sys.stderr)
                return 1
        print(f"re-encrypted {changed} values, all have the current key now")
        return 0
    print("usage: python -m tutti.data_crypto new|rekey", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
