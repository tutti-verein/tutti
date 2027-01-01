# SPDX-License-Identifier: AGPL-3.0-or-later
"""Loan terms of a group (#419): one plain text per scope, kept here and printed on the slip.

The scopes come from the modules (``LoanKind.terms_scopes``): the scores have one, the inventory
one per area. Each scope names the permission that may change its text, so the Notenwart keeps the
terms of the scores and the Inventarwart those of instruments and clothing; the board holds every
permission. Every member may read the texts, they concern whoever borrows something.

The text is plain: blank lines separate paragraphs, single line breaks stay, a line starting with
``# `` is a heading. No HTML and no further markup. ``terms_blocks`` splits it by these rules, and
the slip (``slip_render``) and the pages (macro ``terms_text`` in ``templates/_terms.html``, #437)
both draw from it, so browser and paper show the same structure. An empty text deletes the terms
of the scope, so a slip without terms looks as before. Tutti ships no sample text, the club is
responsible for its own.

A member confirms the terms of an object in the app (#421): ``object_terms`` names the text that
applies, ``terms_digest`` lets the confirmation prove it was given for the text the member read.
"""

import hashlib
import re
import uuid
from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from tutti.access import GroupContext
from tutti.display_text import shown
from tutti.i18n import N_, _, format_number
from tutti.loans.kinds import LoanKind, TermsScope
from tutti.models import Group, LoanTerms
from tutti.models.base import utc_now

# Longest text of one scope, in characters after removing surrounding white space
MAX_LENGTH = 20_000
# Longest text taken in before cleaning; anything longer is refused at once, so a huge body
# costs no work (form and API leave the length to this check, after the permission of the scope)
RAW_LIMIT = 4 * MAX_LENGTH
# A line of this prefix is a heading, on the slip and on the pages
HEADING_PREFIX = "# "
# Blank lines (with nothing but white space) separate the paragraphs of the terms
PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n")
# ``{max}`` is filled after translating, with the separator of the language
TOO_LONG = N_("Höchstens {max} Zeichen.")
# More than one blank line in a row says nothing more than one
BLANK_LINES = re.compile(r"\n{3,}")


class TermsError(ValueError):
    """The text cannot be saved, with a German message for the form."""

    field = "text"


@dataclass(frozen=True)
class TermsBlock:
    """One heading or paragraph of a terms text, as slip and pages draw it (#437).

    :param kind: ``heading`` for a line starting with ``# ``, ``paragraph`` for the lines between.
    :param text: Text without the prefix of a heading; the lines of a paragraph joined by line
        breaks, each without white space around.
    :param gap_before: Whether a blank line separates the block from the one before; false for the
        first block and for a block that directly follows another line.
    """

    kind: Literal["heading", "paragraph"]
    text: str
    gap_before: bool = False

    @property
    def lines(self) -> list[str]:
        """Lines of the block, in the order of the text.

        :return: The one line of a heading, the lines of a paragraph.
        """
        return self.text.split("\n")


def terms_blocks(text: str) -> list[TermsBlock]:
    """Splits the plain text of loan terms into headings and paragraphs.

    Blank lines (also with spaces) separate paragraphs, a line starting with ``# `` (after white
    space at its start) is a heading, every other line belongs to the paragraph around it; a
    heading inside a paragraph splits it. A ``#`` without a space after it is text. Blank lines at
    the edges give nothing, Windows line breaks count as one.

    :param text: Text as stored.
    :return: The blocks in the order of the text, empty for a text of nothing but white space.
    """
    blocks: list[TermsBlock] = []
    for paragraph in PARAGRAPH_BREAK.split(text.replace("\r\n", "\n").strip()):
        lines = [line.strip() for line in paragraph.split("\n") if line.strip()]
        gap = bool(blocks)
        run: list[str] = []
        for line in lines:
            if not line.startswith(HEADING_PREFIX):
                run.append(line)
                continue
            if run:
                blocks.append(TermsBlock("paragraph", "\n".join(run), gap))
                run, gap = [], False
            blocks.append(TermsBlock("heading", line.removeprefix(HEADING_PREFIX).strip(), gap))
            gap = False
        if run:
            blocks.append(TermsBlock("paragraph", "\n".join(run), gap))
    return blocks


@dataclass(frozen=True)
class ScopeTerms:
    """A scope with its current text, for the page and the API.

    :param scope: The scope as its module announces it.
    :param module_key: Key of the module the scope belongs to.
    :param module: Label of that module.
    :param text: Current text, empty without terms.
    :param updated_at: When it was changed last, ``None`` without terms.
    :param updated_by: Name of who changed it last, empty when unknown.
    :param editable: Whether the user may change it.
    """

    scope: TermsScope
    module_key: str
    module: str
    text: str
    updated_at: datetime | None
    updated_by: str
    editable: bool


def available_scopes(group: Group) -> list[TermsScope]:
    """Lists the scopes of loan terms of the modules the group has on.

    :param group: The group.
    :return: Scopes in registry order, the scores before the areas of the inventory.
    """
    # Imported here: the module registry imports the loan kinds of the core
    from tutti.modules import terms_scope_sections

    return [scope for _key, _label, scopes in terms_scope_sections(group) for scope in scopes]


def scope_in_group(group: Group, key: str) -> TermsScope:
    """Finds a scope of the modules the group has on.

    :param group: The group.
    :param key: Key of the scope.
    :return: The scope.
    :raises LookupError: For a key no module of the group announces.
    """
    for scope in available_scopes(group):
        if scope.key == key:
            return scope
    raise LookupError(key)


def editable_scopes(ctx: GroupContext) -> list[TermsScope]:
    """Lists the scopes whose text the user may change.

    :param ctx: Group context of the request.
    :return: Scopes in registry order.
    """
    return [scope for scope in available_scopes(ctx.group) if ctx.can(scope.permission)]


def terms_rows(db: Session, group: Group) -> dict[str, LoanTerms]:
    """Loads the stored terms of a group, of switched-off modules too.

    :param db: Database session.
    :param group: The group.
    :return: Row by scope key.
    """
    rows = db.scalars(select(LoanTerms).where(LoanTerms.group_id == group.id))
    return {row.scope: row for row in rows}


def terms_for(db: Session, group: Group) -> dict[str, str]:
    """Gives the texts of loan terms of a group.

    :param db: Database session.
    :param group: The group.
    :return: Text by scope key; scopes without terms are missing.
    """
    return {key: row.text for key, row in terms_rows(db, group).items() if row.text}


def scope_terms(db: Session, ctx: GroupContext) -> list[tuple[str, list[ScopeTerms]]]:
    """Puts together every scope of the group with its text, for the page and the API.

    :param db: Database session.
    :param ctx: Group context of the request.
    :return: Pairs of module label and its scopes, in registry order.
    """
    # Imported here: the module registry imports the loan kinds of the core
    from tutti.modules import terms_scope_sections

    rows = terms_rows(db, ctx.group)
    sections = []
    for key, label, scopes in terms_scope_sections(ctx.group):
        entries = []
        for scope in scopes:
            row = rows.get(scope.key)
            entries.append(
                ScopeTerms(
                    scope=scope,
                    module_key=key,
                    module=label,
                    text=row.text if row is not None else "",
                    updated_at=row.updated_at if row is not None else None,
                    updated_by=(row.updated_by_name or "") if row is not None else "",
                    editable=ctx.can(scope.permission),
                )
            )
        sections.append((label, entries))
    return sections


def too_long() -> str:
    """Words the message for a text above ``MAX_LENGTH``, in the language of the request.

    :return: ``Höchstens 20.000 Zeichen.`` (German), ``At most 20,000 characters.`` (English).
    """
    return _(TOO_LONG).format(max=format_number(MAX_LENGTH))


def clean_text(text: str) -> str:
    """Tidies a text from a form: unified line breaks, no white space at line ends or around.

    :param text: Text as sent.
    :return: The text to store, empty for nothing but white space.
    :raises TermsError: When it is longer than ``MAX_LENGTH`` characters, or than ``RAW_LIMIT``
        before cleaning.
    """
    if len(text) > RAW_LIMIT:
        raise TermsError(too_long())
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    cleaned = BLANK_LINES.sub("\n\n", "\n".join(line.rstrip() for line in lines)).strip()
    if len(cleaned) > MAX_LENGTH:
        raise TermsError(too_long())
    return cleaned


def store_terms(
    db: Session,
    group: Group,
    scope: str,
    text: str,
    by_id: uuid.UUID | None,
    by_name: str | None,
) -> None:
    """Writes the cleaned text of one scope, or deletes it when empty, without checks of rights.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param scope: Key of the scope.
    :param text: Cleaned text (``clean_text``); empty deletes the terms.
    :param by_id: Id of the user who changed it, ``None`` for an import.
    :param by_name: Name of who changed it, ``None`` when unknown.
    """
    if not text:
        db.execute(
            delete(LoanTerms).where(LoanTerms.group_id == group.id, LoanTerms.scope == scope)
        )
        return
    values = {
        "text": text,
        "updated_at": utc_now(),
        "updated_by_id": by_id,
        "updated_by_name": by_name,
    }
    # One statement, so two people saving the first text at once do not collide on the key
    statement = insert(LoanTerms).values(group_id=group.id, scope=scope, **values)
    db.execute(statement.on_conflict_do_update(index_elements=["group_id", "scope"], set_=values))
    # The statement passes the identity map; rows loaded before read the new values again
    for loaded in list(db.identity_map.values()):
        if isinstance(loaded, LoanTerms):
            db.expire(loaded)


def set_terms(db: Session, ctx: GroupContext, scope_key: str, text: str) -> str:
    """Changes the loan terms of one scope, as the page and the API do.

    :param db: Database session, the caller commits.
    :param ctx: Group context of the request.
    :param scope_key: Key of the scope.
    :param text: Text as sent; white space around is removed, empty deletes the terms.
    :return: The stored text, empty when the terms were deleted.
    :raises LookupError: For a scope no module of the group announces.
    :raises PermissionError: Without the permission of the scope.
    :raises TermsError: For a text over ``MAX_LENGTH`` characters.
    """
    scope = scope_in_group(ctx.group, scope_key)
    if not ctx.can(scope.permission):
        raise PermissionError(scope.key)
    cleaned = clean_text(text)
    before = terms_rows(db, ctx.group).get(scope.key)
    former_id, former_text = (before.id, before.text) if before is not None else (None, "")
    store_terms(db, ctx.group, scope.key, cleaned, ctx.user.id, ctx.user.display_name)
    if cleaned != former_text:
        _record_change(db, ctx.group, scope.key, former_id)
    return cleaned


def _record_change(db: Session, group: Group, scope: str, former_id: uuid.UUID | None) -> None:
    """Tells in the change log of the group that the terms of a scope changed (#1458).

    :param db: Database session, the caller commits.
    :param group: The group.
    :param scope: Key of the scope.
    :param former_id: Id of the row before, ``None`` when there was none.
    """
    # Imported here: the kinds of the core name the scopes of the modules
    from tutti.history.core_kinds import TERMS_TABLE
    from tutti.history.recorded import ONLY_CHANGED, record

    query = select(LoanTerms.id).where(LoanTerms.group_id == group.id, LoanTerms.scope == scope)
    row_id = former_id or db.scalar(query)
    if row_id is not None:
        changes = {"text": list(ONLY_CHANGED)}
        record(db, TERMS_TABLE, row_id, group.id, "updated", name=scope, changes=changes)


def slip_terms(
    db: Session, group: Group, kind: LoanKind, object_ids: Collection[uuid.UUID]
) -> list[tuple[str, str]]:
    """Picks the loan terms for the objects on a slip: each scope involved once.

    :param db: Database session.
    :param group: The lending group, whose terms apply.
    :param kind: Kind of the loans on the slip.
    :param object_ids: Ids of the objects on the slip, parts of a set included.
    :return: Label and text per scope with terms, in the order of ``kind.terms_scopes``; empty
        when none of the scopes involved has a text.
    """
    if not kind.terms_scopes or not object_ids:
        return []
    if kind.terms_scope_of is not None:
        involved = set(kind.terms_scope_of(db, group.id, object_ids).values())
    else:
        involved = {kind.terms_scopes[0].key}
    texts = terms_for(db, group)
    return [
        (str(scope.label), texts[scope.key])
        for scope in kind.terms_scopes
        if scope.key in involved and texts.get(scope.key)
    ]


def terms_by_object(
    db: Session, group: Group, kind: LoanKind, object_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, tuple[str, str]]:
    """Names the loan terms that apply to each of several lent objects, for confirmations (#421).

    :param db: Database session.
    :param group: The lending group, whose terms apply.
    :param kind: Kind of the loans.
    :param object_ids: Ids of the objects.
    :return: Label of the scope and its text by object id; objects whose scope has no text (or
        that the group no longer sees, ``LoanKind.terms_scope_of``) are missing.
    """
    if not kind.terms_scopes or not object_ids:
        return {}
    if kind.terms_scope_of is not None:
        scope_of = dict(kind.terms_scope_of(db, group.id, object_ids))
    else:
        scope_of = dict.fromkeys(object_ids, kind.terms_scopes[0].key)
    labels = {scope.key: str(scope.label) for scope in kind.terms_scopes}
    texts = terms_for(db, group)
    return {
        object_id: (labels[key], texts[key])
        for object_id, key in scope_of.items()
        if key in labels and texts.get(key)
    }


def object_terms(
    db: Session, group: Group, kind: LoanKind, object_id: uuid.UUID
) -> tuple[str, str] | None:
    """Names the loan terms that apply to one lent object, for its confirmation (#421).

    :param db: Database session.
    :param group: The lending group, whose terms apply.
    :param kind: Kind of the loan.
    :param object_id: Id of the object.
    :return: Label of the scope and its text, ``None`` when the scope of the object has no text.
    """
    return terms_by_object(db, group, kind, [object_id]).get(object_id)


def terms_digest(text: str | None) -> str:
    """Fingerprints a terms text, so a confirmation proves which text the member read (#421).

    :param text: The text, ``None`` or empty when there are no terms.
    :return: SHA-256 of the UTF-8 text as 64 hex digits; the same value for no terms and an
        empty text.
    """
    return hashlib.sha256((text or "").encode()).hexdigest()


def terms_scope_key(label: object) -> str:
    """Finds the key of the scope a terms label belongs to, for the history (#581).

    ``terms_by_object`` names terms by label; the history stores the key, so the page can name
    the scope in the language of whoever reads it.

    :param label: Label of a scope as ``terms_by_object`` returned it.
    :return: The key of the scope, the label as text when no scope has it.
    """
    # Imported here: the module registry imports the loans package
    from tutti.modules import all_terms_scopes

    for scope in all_terms_scopes().values():
        if scope.label is label or str(scope.label) == str(label):
            return scope.key
    return str(label)


def terms_scope_label(value: object) -> object:
    """Names the scope of confirmed terms stored in the history, in the language of the request.

    :param value: Key of the scope (also a former one), or its German label in events before
        #581.
    :return: The label of the scope; unknown values and ``None`` unchanged.
    """
    from tutti.modules import all_terms_scopes
    from tutti.stored_text import stored_label

    scopes = all_terms_scopes()
    if isinstance(value, str) and value in scopes:
        return shown(scopes[value].label)
    return stored_label(value, {key: scope.label for key, scope in scopes.items()})
