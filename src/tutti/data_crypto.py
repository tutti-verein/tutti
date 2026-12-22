# SPDX-License-Identifier: AGPL-3.0-or-later
"""Encryption of sensitive data at rest, one key for every module (#719).

Sensitive values (today the IBAN of a person; later further personal data) are stored encrypted
in the database (Fernet: AES-128-CBC with HMAC), so a copy of the database or of a backup does
not show them. The key is the secret ``DATA_ENCRYPTION_KEY``;
during a rotation the former key stands in ``DATA_ENCRYPTION_KEY_PREVIOUS`` and is only used to
read.
Without a key Tutti runs normally: ``available`` is false and the encrypted data (e.g. bank data
and SEPA mandates) are locked with a hint. Nothing here logs or returns a clear value except
``decrypt``.

Command line (run inside the app container, the key comes from the environment):

* ``python -m tutti.data_crypto new`` prints a fresh key.
* ``python -m tutti.data_crypto rekey`` re-encrypts every encrypted value with the current
  key (after the former key moved to ``DATA_ENCRYPTION_KEY_PREVIOUS``) and prints how many it
  changed.
"""

import logging
import sys

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from sqlalchemy import select
from sqlalchemy.orm import Session

from tutti.config import Settings

logger = logging.getLogger(__name__)


class DataLockedError(RuntimeError):
    """No usable ``DATA_ENCRYPTION_KEY`` is set, or a stored value does not fit the keys."""


def _keys(settings: Settings) -> list[Fernet]:
    """Builds the Fernet objects of the current and the former key.

    :param settings: Settings of the app.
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


def decrypt(settings: Settings, token: str) -> str:
    """Decrypts a token with the current or the former key.

    :param settings: Settings of the app.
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


def new_key() -> str:
    """Makes a fresh key.

    :return: A url-safe base64 key of 32 bytes.
    """
    return Fernet.generate_key().decode()


def rekey(db: Session, settings: Settings) -> int:
    """Re-encrypts every stored IBAN with the current key.

    :param db: Database session; the caller commits.
    :param settings: Settings of the app, the current key must be set.
    :return: How many rows were rewritten.
    :raises DataLockedError: Without a key or when a row fits neither key.
    """
    from tutti.models import RegisterBankAccount

    count = 0
    for row in db.scalars(select(RegisterBankAccount).where(RegisterBankAccount.iban_token != "")):
        row.iban_token = encrypt(settings, decrypt(settings, row.iban_token))
        count += 1
    db.flush()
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
            db.commit()
        print(f"re-encrypted {changed} IBANs")
        return 0
    print("usage: python -m tutti.data_crypto new|rekey", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
