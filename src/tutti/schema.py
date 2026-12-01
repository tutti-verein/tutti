# SPDX-License-Identifier: AGPL-3.0-or-later
"""Compares the schema of the database with the migrations this code ships with.

With several instances the migrations run once as a step of their own (``scripts/start.sh
migrate``) instead of at every start. The readiness check (``/health/ready``) uses this module to
keep an instance out of the load balancer while the database is behind its code.

A database ahead of the code does not count as a problem (#370): during a rolling update the
migration runs first, and the old instances keep serving until the new ones are ready. That relies
on migrations being backwards compatible (expand/contract, ``docs/architektur/skalierung.md``). A
revision the code does not know cannot be one of its ancestors, so it is taken as newer.
"""

import logging
from functools import lru_cache
from pathlib import Path

from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)

# The migrations lie next to src/ in the repository and in the image (/app/alembic)
MIGRATIONS = Path(__file__).resolve().parents[2] / "alembic"


def _script() -> ScriptDirectory | None:
    """Opens the shipped migrations.

    :return: The script directory, ``None`` when the migrations are not next to the code.
    """
    if not (MIGRATIONS / "versions").is_dir():
        logger.warning("Migrations not found at %s, the schema check is skipped", MIGRATIONS)
        return None
    return ScriptDirectory(str(MIGRATIONS))


@lru_cache
def expected_heads() -> frozenset[str] | None:
    """Reads the newest revisions of the shipped migrations once.

    :return: The head revisions, ``None`` when the migrations are not next to the code.
    """
    script = _script()
    return None if script is None else frozenset(script.get_heads())


@lru_cache
def known_revisions() -> frozenset[str]:
    """Reads every revision of the shipped migrations once.

    :return: All revision ids, empty when the migrations are not next to the code.
    """
    script = _script()
    return frozenset() if script is None else frozenset(r.revision for r in script.walk_revisions())


def schema_problem(db: Session) -> str | None:
    """Tells whether the database is ready for this code.

    Ready means: every revision in ``alembic_version`` is either a head of this code or one it
    does not know (newer, from a later image). A known revision that is not a head means the
    database is behind, and so does a missing head when all revisions are known.

    :param db: Database session.
    :return: ``None`` when it is, otherwise ``schema`` (migrations missing).
    :raises sqlalchemy.exc.OperationalError: When the database cannot be reached.
    """
    heads = expected_heads()
    db.execute(text("SELECT 1"))
    if heads is None:
        return None
    try:
        current = frozenset(db.scalars(text("SELECT version_num FROM alembic_version")))
    except DBAPIError:
        db.rollback()
        return "schema"
    if current == heads:
        return None
    newer = current - known_revisions()
    if newer and current - newer <= heads:
        _report_newer(newer)
        return None
    return "schema"


@lru_cache
def _report_newer(revisions: frozenset[str]) -> None:
    """Logs once per set of revisions that the database is ahead of this code.

    A revision from another branch (a development database after switching branches) looks the
    same as a newer one; the log line tells the operator why the instance is ready anyway.

    :param revisions: Revisions in the database the shipped migrations do not know.
    """
    logger.info(
        "Database has revisions this code does not know (%s), taken as newer; ready",
        ", ".join(sorted(revisions)),
    )
