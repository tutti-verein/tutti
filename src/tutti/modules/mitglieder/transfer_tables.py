# SPDX-License-Identifier: AGPL-3.0-or-later
"""Which tables and columns of the card index travel in the account export (#1042).

Export and import read the columns from the models instead of naming them, so a column somebody adds
later travels along; ``tests/test_register_transfer.py`` makes sure that a new table is named here
or left out on purpose.
"""

from typing import Any

from sqlalchemy import Column

from tutti.groups.transfer_rows import target_of
from tutti.models import (
    RegisterAreaPeriod,
    RegisterBankAccess,
    RegisterBankAccount,
    RegisterChangeNotice,
    RegisterConsent,
    RegisterContact,
    RegisterCreditor,
    RegisterFeeCharge,
    RegisterFeeCoverage,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
    RegisterFeeKind,
    RegisterFeeRun,
    RegisterFeeRunExclusion,
    RegisterFeeRunKind,
    RegisterField,
    RegisterFieldValue,
    RegisterFunctionPeriod,
    RegisterHonour,
    RegisterHonourCondition,
    RegisterHonourOffice,
    RegisterInstrument,
    RegisterMandate,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterPerson,
    RegisterPersonFee,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterRelation,
    RegisterSettings,
    RegisterStatusPeriod,
    RegisterTeacher,
    RegisterValue,
    ValueKind,
)

# Raised when an older Tutti could misread the file; new columns alone need no new version
REGISTER_VERSION = 1
REGISTER_FILE = "mitglieder.json"
# Column in the file for the IBAN in clear text, ``iban_token`` in the database
IBAN = "iban"

# The tables, those that others refer to first. Left out: access links, which only work on the
# installation that made them, what an app has to forget, and the choices of earlier imports.
MODELS: tuple[type, ...] = (
    RegisterValue,
    RegisterField,
    RegisterOwnList,
    RegisterOwnListColumn,
    RegisterHonour,
    RegisterHonourCondition,
    RegisterHonourOffice,
    RegisterFeeKind,
    RegisterSettings,
    RegisterCreditor,
    RegisterPerson,
    RegisterContact,
    RegisterStatusPeriod,
    RegisterAreaPeriod,
    RegisterFunctionPeriod,
    RegisterInstrument,
    RegisterConsent,
    RegisterFieldValue,
    RegisterRelation,
    RegisterPersonHonour,
    RegisterPersonQualification,
    RegisterTeacher,
    RegisterPersonFee,
    RegisterBankAccount,
    RegisterMandate,
    RegisterBankAccess,
    RegisterChangeNotice,
    RegisterFeeRun,
    RegisterFeeRunKind,
    RegisterFeeRunExclusion,
    RegisterFeeCharge,
    RegisterFeeCoverage,
    RegisterFeeDebit,
    RegisterFeeDebitCharge,
)

# Written anew by the import: the account, the numbers of the offline sync and what belongs to
# files. The file of a fee run stays with the installation that made it: two places that hand out
# the same direct debits would be one too many (#720). The transaction that paid a charge belongs to
# the books, which may stay behind.
NOT_EXPORTED = frozenset(
    {
        "account_id",
        "change_seq",
        "photo_key",
        "photo_size_bytes",
        "certificate_key",
        "certificate_type",
        "certificate_size_bytes",
        "proof_key",
        "proof_type",
        "proof_size_bytes",
        "file_token",
        "bank_transaction_id",
    }
)

# List a value has to come from, by table and column
VALUE_KINDS: dict[tuple[type, str], ValueKind] = {
    (RegisterStatusPeriod, "value_id"): ValueKind.STATUS,
    (RegisterAreaPeriod, "value_id"): ValueKind.AREA,
    (RegisterFunctionPeriod, "value_id"): ValueKind.FUNCTION,
    (RegisterRelation, "kind_value_id"): ValueKind.RELATION,
    (RegisterPersonQualification, "kind_value_id"): ValueKind.QUALIFICATION,
    (RegisterHonour, "function_value_id"): ValueKind.FUNCTION,
    (RegisterHonourOffice, "value_id"): ValueKind.FUNCTION,
    (RegisterFeeKind, "suggest_status_id"): ValueKind.STATUS,
    (RegisterOwnList, "status_id"): ValueKind.STATUS,
    (RegisterOwnList, "area_id"): ValueKind.AREA,
    (RegisterOwnList, "function_id"): ValueKind.FUNCTION,
}

# Folder of the files by table, the one of the table export, so the archive holds a file once
FOLDERS: dict[type, str] = {
    RegisterPerson: "photos",
    RegisterPersonHonour: "certificates",
    RegisterPersonQualification: "proofs",
}


def columns(model: type) -> dict[str, Column[Any]]:
    """Lists the columns of a table that travel.

    :param model: The model.
    :return: Column by its name in the file; users stay behind, so no column names one.
    """
    table = model.__table__  # type: ignore[attr-defined]
    return {
        IBAN if column.name == "iban_token" else column.name: column
        for column in table.columns
        if column.name not in NOT_EXPORTED and target_of(column) != "users"
    }
