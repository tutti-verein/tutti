# SPDX-License-Identifier: AGPL-3.0-or-later
"""Move the tuning from the instrument to the part (#282)

Revision ID: 0046
Revises: 0045

Until now the tuning was part of the instrument name ("Klarinette in B", "Klarinette in Es") and
a part had an integer ``part_number``. Now an instrument is only the instrument ("Klarinette"),
the tuning belongs to the part, and the part is a free designation ("1", "Solo", "1+2").

Schema:

* ``score_files``, ``member_instruments``, ``import_parts``: ``part_number INTEGER`` becomes
  ``part VARCHAR(20)`` (value ``part_number::text``), new nullable ``tuning VARCHAR(20)``.
* ``member_instruments``: the unique constraint is now (membership_id, instrument_id, tuning,
  part), NULLS NOT DISTINCT.
* ``score_set_lineup``: ``part_count`` and its check ``part_count_range`` are replaced by
  ``parts VARCHAR(20)[]`` (empty for one unnamed part, otherwise "1" to part_count) and a
  nullable ``tuning``. Unique is (score_set_id, instrument_id, tuning), NULLS NOT DISTINCT, new
  check ``parts_count_range`` (``cardinality(parts) <= 99``).
* ``instrument_synonyms``: new nullable ``tuning`` (the tuning a spelling implies).

Data: instruments named "<base> in <tuning>" with a known tuning are merged per base name:

* Tuning tokens (case-insensitive) become German: c, des/db/d-flat, d, es/eb/e-flat, e, f,
  ges/gb/g-flat, g, as/ab/a-flat, a, b/bb/b-flat, h. "Horn in Es" is the "Althorn", every other
  "Horn in ..." stays "Horn". Names are matched with ``^(.+?)\\s+in\\s+(\\S+)$``.
* Per target name (compared without case) the target is an existing instrument of exactly that
  name which is not itself a source. Without one, the first source by ``sort_order`` is renamed
  and becomes the target. The target takes the smallest ``sort_order`` of the group.
* Every source passes these steps: its rows in ``score_files``, ``member_instruments``,
  ``import_parts`` and ``score_set_lineup`` get its tuning (only where empty, which is always the
  case after this migration added the column); ``inventory_items.details.tuning`` is set where
  empty; rows that would collide with a row of the target are removed (``member_instruments`` on
  (membership_id, tuning, part)) or merged (``score_set_lineup`` on (score_set_id, tuning): the
  parts are united and sorted, numbers first, then words; an empty list, which means one
  unnamed part, gives way to a named one); all five tables are re-pointed to the target; the
  synonyms move along and get the tuning; synonyms (any account) spelled like the target name are
  deleted (the name itself matches); the old name ("Klarinette in B") becomes a standard
  synonym with the tuning, unless that spelling exists in any scope; the source is deleted.
* Synonyms without tuning get one when their text names it, by this simple rule: "<x> in <token>",
  a prefix "<token>-" (only es, des, ges, as, bb, eb, ab, db, gb, b, c, f, g; not e, d, a, h,
  because of "E-Gitarre" and "E-Bass"), or a single word bb, eb, ab, db, gb (also with the flat
  sign), e.g. "Es-Klarinette", "Eb Clarinet", "Clarinet in Bb".
* ``change_seq``: every group with a changed score set (files or lineup) or inventory item
  gets ``groups.change_seq`` + 1 once, and the changed rows take that number, so the apps
  fetch them with the next sync.

Not written: history events (``object_events``) for the moves, instruments that do not match
stay untouched, instruments other than the sources are never deleted.

The migration copies the token table and the regex from ``tutti.parts`` and imports no app code,
so later changes there cannot alter this migration. Risks: short locks (``ACCESS EXCLUSIVE``) on
the touched tables while the columns change and rows are rewritten (``score_files``,
``import_parts``).
"""

import re
import uuid
from collections.abc import Sequence
from typing import Any

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0046"
down_revision: str | None = "0045"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Copy of tutti.parts: spelling (lower case) -> German tuning
TUNING_TOKENS = {
    "c": "C",
    "des": "Des",
    "db": "Des",
    "d♭": "Des",
    "d": "D",
    "es": "Es",
    "eb": "Es",
    "e♭": "Es",
    "e": "E",
    "f": "F",
    "ges": "Ges",
    "gb": "Ges",
    "g♭": "Ges",
    "g": "G",
    "as": "As",
    "ab": "As",
    "a♭": "As",
    "a": "A",
    "b": "B",
    "bb": "B",
    "b♭": "B",
    "h": "H",
}
# Copy of tutti.parts: ("horn", "Es") becomes the Althorn
RENAMED = {("horn", "Es"): "Althorn"}
TUNED_NAME = re.compile(r"^(.+?)\s+in\s+(\S+)$", re.IGNORECASE)
# Spellings of a synonym's own tuning that are safe: not "e", "d", "a", "h" as a prefix
PREFIX_TOKENS = {"es", "des", "ges", "as", "bb", "eb", "ab", "db", "gb", "b", "c", "f", "g"} | {
    "b♭",
    "e♭",
    "a♭",
    "d♭",
    "g♭",
}
FLAT_WORDS = {"bb", "eb", "ab", "db", "gb", "b♭", "e♭", "a♭", "d♭", "g♭"}
PREFIXED = re.compile(r"^([^\s-]+)-\S")

UUID_ARRAY = postgresql.ARRAY(sa.Uuid())


def split_tuned_name(name: str) -> tuple[str, str] | None:
    """Splits "Klarinette in B" into ("Klarinette", "B"), "Horn in Es" into ("Althorn", "Es").

    :param name: Instrument name.
    :return: Target name and German tuning, ``None`` when the name holds no known tuning.
    """
    match = TUNED_NAME.match(name.strip())
    if match is None:
        return None
    tuning = TUNING_TOKENS.get(match.group(2).strip().lower())
    if tuning is None:
        return None
    base = match.group(1).strip()
    return RENAMED.get((base.lower(), tuning), base), tuning


def synonym_tuning(text: str) -> str | None:
    """Reads the tuning a synonym's own spelling names.

    :param text: Synonym such as "Es-Klarinette", "Eb Clarinet" or "Clarinet in Bb".
    :return: German tuning, ``None`` when the text names none (by the simple rule above).
    """
    match = TUNED_NAME.match(text.strip())
    if match is not None and match.group(2).strip().lower() in TUNING_TOKENS:
        return TUNING_TOKENS[match.group(2).strip().lower()]
    prefixed = PREFIXED.match(text.strip())
    if prefixed is not None and prefixed.group(1).lower() in PREFIX_TOKENS:
        return TUNING_TOKENS[prefixed.group(1).lower()]
    for word in text.split():
        if word.lower() in FLAT_WORDS:
            return TUNING_TOKENS[word.lower()]
    return None


def part_sort_key(part: str) -> tuple[int, int, str]:
    """Sorts part designations: leading number first, then words.

    :param part: Designation.
    :return: Key for ``sorted``.
    """
    match = re.match(r"^(\d+)", part)
    if match:
        return (0, int(match.group(1)), part.lower())
    return (1, 0, part.lower())


def _add_tuning_and_part(table: str) -> None:
    """Adds ``tuning`` and ``part`` to a table and copies ``part_number`` into ``part``.

    :param table: Table with a ``part_number`` column.
    """
    op.add_column(table, sa.Column("tuning", sa.String(length=20), nullable=True))
    op.add_column(table, sa.Column("part", sa.String(length=20), nullable=True))
    op.execute(f"UPDATE {table} SET part = part_number::text WHERE part_number IS NOT NULL")
    op.drop_column(table, "part_number")


def _restore_part_number(table: str) -> None:
    """Brings ``part_number`` back from ``part`` and drops ``tuning`` and ``part``.

    :param table: Table to convert back; words and combinations in ``part`` are lost.
    """
    op.add_column(table, sa.Column("part_number", sa.Integer(), nullable=True))
    op.execute(f"UPDATE {table} SET part_number = part::integer WHERE part ~ '^[0-9]{{1,9}}$'")
    op.drop_column(table, "part")
    op.drop_column(table, "tuning")


def upgrade() -> None:
    """Changes the schema, then merges the tuned instruments (see the module docstring)."""
    # score_files and import_parts: tuning + part
    _add_tuning_and_part("score_files")
    _add_tuning_and_part("import_parts")

    # member_instruments: tuning + part, new unique constraint
    op.drop_constraint("uq_member_instruments_membership_id", "member_instruments", type_="unique")
    _add_tuning_and_part("member_instruments")
    op.create_unique_constraint(
        op.f("uq_member_instruments_membership_id"),
        "member_instruments",
        ["membership_id", "instrument_id", "tuning", "part"],
        postgresql_nulls_not_distinct=True,
    )

    # score_set_lineup: part_count -> parts, tuning, new unique and check
    op.add_column("score_set_lineup", sa.Column("tuning", sa.String(length=20), nullable=True))
    op.add_column(
        "score_set_lineup",
        sa.Column(
            "parts",
            postgresql.ARRAY(sa.String(length=20)),
            server_default=sa.text("'{}'"),
            nullable=False,
        ),
    )
    op.execute(
        "UPDATE score_set_lineup SET parts = ARRAY(SELECT n::varchar(20) "
        "FROM generate_series(1, part_count) AS n) WHERE part_count > 1"
    )
    op.drop_constraint(
        op.f("ck_score_set_lineup_part_count_range"), "score_set_lineup", type_="check"
    )
    op.drop_constraint("uq_score_set_lineup_score_set_id", "score_set_lineup", type_="unique")
    op.drop_column("score_set_lineup", "part_count")
    op.create_unique_constraint(
        op.f("uq_score_set_lineup_score_set_id"),
        "score_set_lineup",
        ["score_set_id", "instrument_id", "tuning"],
        postgresql_nulls_not_distinct=True,
    )
    op.create_check_constraint(
        op.f("ck_score_set_lineup_parts_count_range"),
        "score_set_lineup",
        "cardinality(parts) <= 99",
    )

    # instrument_synonyms: tuning
    op.add_column("instrument_synonyms", sa.Column("tuning", sa.String(length=20), nullable=True))

    _merge_tuned_instruments(op.get_bind())
    _tune_synonyms(op.get_bind())


def _merge_tuned_instruments(bind: sa.Connection) -> None:
    """Merges "<base> in <tuning>" instruments into one instrument per base name.

    :param bind: Connection of the migration.
    """
    instruments = bind.execute(
        sa.text("SELECT id, name, sort_order FROM instruments ORDER BY sort_order, name, id")
    ).all()

    # target name (lower case) -> {"name": target name, "sources": [(id, name, order, tuning)]}
    groups: dict[str, dict[str, Any]] = {}
    for row in instruments:
        split = split_tuned_name(row.name)
        if split is None:
            continue
        target_name, tuning = split
        entry = groups.setdefault(target_name.lower(), {"name": target_name, "sources": []})
        entry["sources"].append((row.id, row.name, row.sort_order, tuning))
    if not groups:
        return

    source_ids = {source[0] for entry in groups.values() for source in entry["sources"]}
    # Rows that change, collected before anything moves, for change_seq at the end
    affected_sets = _ids(
        bind,
        "SELECT DISTINCT score_set_id FROM score_files WHERE instrument_id = ANY(:ids) "
        "UNION SELECT DISTINCT score_set_id FROM score_set_lineup WHERE instrument_id = ANY(:ids)",
        source_ids,
    )
    affected_items = _ids(
        bind, "SELECT id FROM inventory_items WHERE instrument_id = ANY(:ids)", source_ids
    )

    existing = {row.name.lower(): row for row in instruments if row.id not in source_ids}
    for key, entry in groups.items():
        sources = entry["sources"]
        order = min(
            [source[2] for source in sources]
            + ([existing[key].sort_order] if key in existing else [])
        )
        if key in existing:
            target_id = existing[key].id
            target_name = existing[key].name
        else:
            target_id = sources[0][0]
            target_name = entry["name"]
            bind.execute(
                sa.text("UPDATE instruments SET name = :name WHERE id = :id"),
                {"name": target_name, "id": target_id},
            )
        bind.execute(
            sa.text("UPDATE instruments SET sort_order = :order WHERE id = :id"),
            {"order": order, "id": target_id},
        )
        for source_id, source_name, _, tuning in sources:
            _merge_source(bind, source_id, source_name, tuning, target_id, target_name)

    _bump_change_seq(bind, affected_sets, affected_items)


def _ids(bind: sa.Connection, statement: str, ids: set[uuid.UUID]) -> list[uuid.UUID]:
    """Runs a query with ``:ids`` and returns the first column.

    :param bind: Connection of the migration.
    :param statement: SQL with an ``ANY(:ids)`` condition.
    :param ids: Values for ``:ids``.
    :return: The ids found.
    """
    query = sa.text(statement).bindparams(sa.bindparam("ids", type_=UUID_ARRAY))
    return [row[0] for row in bind.execute(query, {"ids": list(ids)})]


def _merge_source(
    bind: sa.Connection,
    source_id: uuid.UUID,
    source_name: str,
    tuning: str,
    target_id: uuid.UUID,
    target_name: str,
) -> None:
    """Gives one source instrument's rows its tuning and moves them to the target.

    :param bind: Connection of the migration.
    :param source_id: Instrument "Klarinette in B".
    :param source_name: Its old name, kept as a synonym.
    :param tuning: Its tuning ("B").
    :param target_id: Instrument that remains; equal to ``source_id`` for the renamed source.
    :param target_name: Its name.
    """
    params = {"source": source_id, "target": target_id, "tuning": tuning}
    # 1. Tuning first: afterwards the rows no longer say which instrument they came from
    for table in ("score_files", "member_instruments", "import_parts", "score_set_lineup"):
        bind.execute(
            sa.text(
                f"UPDATE {table} SET tuning = :tuning "
                "WHERE instrument_id = :source AND tuning IS NULL"
            ),
            params,
        )
    # 2. Inventory items keep it as detail "Stimmung" (key tuning), where not already filled
    bind.execute(
        sa.text(
            "UPDATE inventory_items SET details = details || "
            "jsonb_build_object('tuning', CAST(:tuning AS text)) "
            "WHERE instrument_id = :source AND coalesce(details->>'tuning', '') = ''"
        ),
        params,
    )

    if source_id != target_id:
        # 3a. Members who already play the same tuning and part on the target
        bind.execute(
            sa.text(
                "DELETE FROM member_instruments s USING member_instruments t "
                "WHERE s.instrument_id = :source AND t.instrument_id = :target "
                "AND s.membership_id = t.membership_id "
                "AND s.tuning IS NOT DISTINCT FROM t.tuning "
                "AND s.part IS NOT DISTINCT FROM t.part"
            ),
            params,
        )
        # 3b. Lineup lines of the same score set and tuning: unite the parts
        _merge_lineup(bind, params)
        # 4. Re-point
        for table in (
            "score_files",
            "member_instruments",
            "import_parts",
            "score_set_lineup",
            "inventory_items",
        ):
            bind.execute(
                sa.text(
                    f"UPDATE {table} SET instrument_id = :target WHERE instrument_id = :source"
                ),
                params,
            )
        # 5a. Synonyms follow with the tuning
        bind.execute(
            sa.text(
                "UPDATE instrument_synonyms SET tuning = :tuning "
                "WHERE instrument_id = :source AND tuning IS NULL"
            ),
            params,
        )
        bind.execute(
            sa.text(
                "UPDATE instrument_synonyms SET instrument_id = :target "
                "WHERE instrument_id = :source"
            ),
            params,
        )
    else:
        bind.execute(
            sa.text(
                "UPDATE instrument_synonyms SET tuning = :tuning "
                "WHERE instrument_id = :source AND tuning IS NULL"
            ),
            params,
        )
    # 5b. The target's own name needs no synonym
    bind.execute(
        sa.text("DELETE FROM instrument_synonyms WHERE lower(synonym) = lower(:name)"),
        {"name": target_name},
    )
    # 5c. The old name stays recognisable and implies the tuning
    bind.execute(
        sa.text(
            "INSERT INTO instrument_synonyms (id, instrument_id, account_id, synonym, tuning) "
            "SELECT :id, :target, NULL, CAST(:old_name AS varchar), CAST(:tuning AS varchar) "
            "WHERE NOT EXISTS (SELECT 1 FROM instrument_synonyms "
            "WHERE lower(synonym) = lower(:old_name))"
        ),
        {**params, "id": uuid.uuid4(), "old_name": source_name},
    )
    # 6. The source is empty now
    if source_id != target_id:
        bind.execute(sa.text("DELETE FROM instruments WHERE id = :source"), params)


def _merge_lineup(bind: sa.Connection, params: dict[str, Any]) -> None:
    """Unites lineup lines of the source with a line of the target in the same set and tuning.

    :param bind: Connection of the migration.
    :param params: ``source``, ``target`` and ``tuning``.
    """
    lines = bind.execute(
        sa.text(
            "SELECT s.id AS source_line, s.parts AS source_parts, t.id AS target_line, "
            "t.parts AS target_parts FROM score_set_lineup s JOIN score_set_lineup t "
            "ON t.score_set_id = s.score_set_id AND t.tuning IS NOT DISTINCT FROM s.tuning "
            "WHERE s.instrument_id = :source AND t.instrument_id = :target"
        ),
        params,
    ).all()
    for line in lines:
        parts = sorted(set(line.source_parts) | set(line.target_parts), key=part_sort_key)
        bind.execute(
            sa.text("UPDATE score_set_lineup SET parts = :parts WHERE id = :id"),
            {"parts": parts, "id": line.target_line},
        )
        bind.execute(
            sa.text("DELETE FROM score_set_lineup WHERE id = :id"), {"id": line.source_line}
        )


def _bump_change_seq(
    bind: sa.Connection, score_sets: list[uuid.UUID], items: list[uuid.UUID]
) -> None:
    """Gives the changed score sets and inventory items the next change number of their group.

    :param bind: Connection of the migration.
    :param score_sets: Score sets whose files or lineup changed.
    :param items: Inventory items that point to another instrument now.
    """
    if not score_sets and not items:
        return
    ids = {"sets": score_sets, "items": items}
    bind.execute(
        sa.text(
            "UPDATE groups SET change_seq = change_seq + 1 WHERE id IN ("
            "SELECT group_id FROM score_sets WHERE id = ANY(:sets) "
            "UNION SELECT group_id FROM inventory_items WHERE id = ANY(:items))"
        ).bindparams(
            sa.bindparam("sets", type_=UUID_ARRAY), sa.bindparam("items", type_=UUID_ARRAY)
        ),
        ids,
    )
    bind.execute(
        sa.text(
            "UPDATE score_sets SET change_seq = groups.change_seq FROM groups "
            "WHERE groups.id = score_sets.group_id AND score_sets.id = ANY(:sets)"
        ).bindparams(sa.bindparam("sets", type_=UUID_ARRAY)),
        ids,
    )
    bind.execute(
        sa.text(
            "UPDATE inventory_items SET change_seq = groups.change_seq FROM groups "
            "WHERE groups.id = inventory_items.group_id AND inventory_items.id = ANY(:items)"
        ).bindparams(sa.bindparam("items", type_=UUID_ARRAY)),
        ids,
    )


def _tune_synonyms(bind: sa.Connection) -> None:
    """Sets the tuning of synonyms without one whose text names it.

    :param bind: Connection of the migration.
    """
    rows = bind.execute(
        sa.text("SELECT id, synonym FROM instrument_synonyms WHERE tuning IS NULL")
    ).all()
    for row in rows:
        tuning = synonym_tuning(row.synonym)
        if tuning is not None:
            bind.execute(
                sa.text("UPDATE instrument_synonyms SET tuning = :tuning WHERE id = :id"),
                {"tuning": tuning, "id": row.id},
            )


def downgrade() -> None:
    """Restores the old columns; tunings, word parts and merged instruments are not restored.

    Data loss: the tuning columns are dropped; ``part`` becomes ``part_number`` only for plain
    numbers (words and combinations like "1+2" become NULL); a lineup line gets ``part_count``
    = number of parts (at least 1). When a score set has several lines for one instrument (one
    per tuning), only the line with the most parts stays, and member instruments that only
    differ in tuning collapse into one row. The instruments that were merged in ``upgrade`` are
    not split again, and the changed ``instruments`` rows and synonyms stay as they are.
    """
    op.drop_column("instrument_synonyms", "tuning")

    # score_set_lineup
    op.drop_constraint(
        op.f("ck_score_set_lineup_parts_count_range"), "score_set_lineup", type_="check"
    )
    op.drop_constraint("uq_score_set_lineup_score_set_id", "score_set_lineup", type_="unique")
    op.add_column("score_set_lineup", sa.Column("part_count", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE score_set_lineup SET part_count = least(99, greatest(1, cardinality(parts)))"
    )
    # One line per (score_set_id, instrument_id): keep the one with the most parts
    op.execute(
        "DELETE FROM score_set_lineup WHERE id IN (SELECT id FROM ("
        "SELECT id, row_number() OVER (PARTITION BY score_set_id, instrument_id "
        "ORDER BY part_count DESC, tuning NULLS FIRST, id) AS position "
        "FROM score_set_lineup) ranked WHERE position > 1)"
    )
    op.alter_column("score_set_lineup", "part_count", nullable=False)
    op.drop_column("score_set_lineup", "parts")
    op.drop_column("score_set_lineup", "tuning")
    op.create_unique_constraint(
        op.f("uq_score_set_lineup_score_set_id"),
        "score_set_lineup",
        ["score_set_id", "instrument_id"],
    )
    op.create_check_constraint(
        op.f("ck_score_set_lineup_part_count_range"),
        "score_set_lineup",
        "part_count BETWEEN 1 AND 99",
    )

    # member_instruments: duplicates must go before the old constraint exists
    op.drop_constraint("uq_member_instruments_membership_id", "member_instruments", type_="unique")
    _restore_part_number("member_instruments")
    op.execute(
        "DELETE FROM member_instruments WHERE id IN (SELECT id FROM ("
        "SELECT id, row_number() OVER (PARTITION BY membership_id, instrument_id, part_number "
        "ORDER BY id) AS position FROM member_instruments) ranked WHERE position > 1)"
    )
    op.create_unique_constraint(
        op.f("uq_member_instruments_membership_id"),
        "member_instruments",
        ["membership_id", "instrument_id", "part_number"],
        postgresql_nulls_not_distinct=True,
    )

    _restore_part_number("import_parts")
    _restore_part_number("score_files")
