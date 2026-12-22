# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the start warning about an invalid ``DATA_ENCRYPTION_KEY`` (#977).

An empty key is a valid choice and silent, a valid key is silent too, a set but invalid key (the
usual mistake is ``openssl rand -hex 32``) is named in the log, and the log never contains the
value. The encryption itself is covered by ``test_register_fees.py``.
"""

import logging

import pytest
from pydantic import SecretStr

from tutti import data_crypto
from tutti.config import Settings


def keys(settings: Settings, current: str, previous: str = "") -> Settings:
    """Sets the two keys of the settings of a test.

    :param settings: Settings of the test.
    :param current: Value of ``DATA_ENCRYPTION_KEY``.
    :param previous: Value of ``DATA_ENCRYPTION_KEY_PREVIOUS``.
    :return: The same settings.
    """
    settings.data_encryption_key = SecretStr(current)
    settings.data_encryption_key_previous = SecretStr(previous)
    return settings


def test_valid_and_empty_keys_stay_silent(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """No key and a proper key are no reason to warn."""
    with caplog.at_level(logging.WARNING, logger="tutti.data_crypto"):
        data_crypto.warn_about_invalid_keys(keys(settings, ""))
        data_crypto.warn_about_invalid_keys(
            keys(settings, data_crypto.new_key(), data_crypto.new_key())
        )

    assert caplog.text == ""


def test_an_invalid_key_is_named_without_its_value(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """A hex key as made by ``openssl rand -hex 32`` is reported by variable name only."""
    hex_key = "0123456789abcdef" * 4

    with caplog.at_level(logging.WARNING, logger="tutti.data_crypto"):
        data_crypto.warn_about_invalid_keys(keys(settings, hex_key))

    assert "DATA_ENCRYPTION_KEY is set but is no valid key" in caplog.text
    assert hex_key not in caplog.text
    assert not data_crypto.available(settings)


def test_an_invalid_former_key_is_named_too(
    settings: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    """During a rotation a broken ``DATA_ENCRYPTION_KEY_PREVIOUS`` is reported on its own."""
    with caplog.at_level(logging.WARNING, logger="tutti.data_crypto"):
        data_crypto.warn_about_invalid_keys(keys(settings, data_crypto.new_key(), "kaputt"))

    assert "DATA_ENCRYPTION_KEY_PREVIOUS is set but is no valid key" in caplog.text
    assert "DATA_ENCRYPTION_KEY is set" not in caplog.text
