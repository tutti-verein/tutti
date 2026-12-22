# SPDX-License-Identifier: AGPL-3.0-or-later
"""Guards that the example ``compose.yaml`` hands every app setting of ``.env.example`` on.

The compose names each variable explicitly instead of loading the whole ``.env`` with
``env_file``, so a setting that is documented in ``.env.example`` but missing in
``x-tutti.environment`` silently has no effect in a Docker deployment (#386).
"""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).parent.parent

# Variables of .env.example meant for compose itself or for running outside Docker, not the app
NOT_FOR_THE_APP = {
    "PUID",
    "PGID",
    "TUTTI_DATA_DIR",
    "TUTTI_DB_DIR",
    "POSTGRES_DB",
    "POSTGRES_USER",
    "POSTGRES_PASSWORD",
    # The image fixes /data and compose builds DATABASE_URL from the POSTGRES_* values
    "DATA_DIR",
    "DATABASE_URL",
    # Read by the WAL-G containers of compose.backup.yaml (#142), never by the app;
    # tests/test_walg_backup.py checks that file against .env.example
    "WALG_ARCHIVE_TIMEOUT",
    "WALG_BACKUP_INTERVAL_HOURS",
    "WALG_COMPRESSION_METHOD",
    "WALG_PG_USER",
    "WALG_RESTORE_BACKUP",
    "WALG_RESTORE_PG_MAJOR",
    "WALG_RESTORE_TARGET_TIME",
    "WALG_RETAIN_FULL",
    "WALG_S3_ACCESS_KEY_ID",
    "WALG_S3_ENDPOINT",
    "WALG_S3_FORCE_PATH_STYLE",
    "WALG_S3_PREFIX",
    "WALG_S3_REGION",
}

VARIABLE = re.compile(r"^#?\s?([A-Z][A-Z0-9_]+)=", re.MULTILINE)


def documented_variables() -> set[str]:
    """Collects the variables that ``.env.example`` sets or shows commented out.

    :return: the variable names, without image versions (``*_VERSION``) and compose-only values
    """
    names = set(VARIABLE.findall((ROOT / ".env.example").read_text()))
    return {name for name in names if not name.endswith("_VERSION")} - NOT_FOR_THE_APP


def passed_variables() -> set[str]:
    """Reads the variables that ``x-tutti.environment`` of ``compose.yaml`` hands to the container.

    :return: the variable names shared by the app, worker, migrate and mcp services
    """
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    return set(compose["x-tutti"]["environment"])


def test_compose_passes_every_documented_setting() -> None:
    """Every app setting of ``.env.example`` reaches the container of the example compose."""
    missing = documented_variables() - passed_variables()
    assert not missing, f"compose.yaml does not pass these to the container: {sorted(missing)}"


def test_the_exceptions_still_exist() -> None:
    """The exception list names only variables that ``.env.example`` still documents."""
    names = set(VARIABLE.findall((ROOT / ".env.example").read_text()))
    assert names >= NOT_FOR_THE_APP, sorted(NOT_FOR_THE_APP - names)
