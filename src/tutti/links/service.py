# SPDX-License-Identifier: AGPL-3.0-or-later
"""Short links: creating codes, resolving a scanned code and counting the scans.

A code is created the first time an object needs one (its page, a label, the API) and stays for
good. Resolving checks everything a page of the object would check: membership, the state of the
account, the module of the kind and its permission. Every failure before the permission answers
404, so a code tells outsiders nothing, not even whether it exists.
"""

import secrets
import uuid
from collections.abc import Collection
from dataclasses import dataclass

from fastapi import HTTPException, Request, status
from sqlalchemy import Connection, delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tutti.access import GroupContext, load_group_context
from tutti.config import Settings
from tutti.i18n import N_
from tutti.links.kinds import LinkKind, LinkTarget
from tutti.models import AccountState, Group, ObjectLink, User
from tutti.models.base import utc_now
from tutti.stats.daily import bump
from tutti.stats.figures import StatFigure

# Upper case letters and digits without look-alikes (0/O, 1/I/L), so a code can also be typed
ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
# 31^10 is about 8 * 10^14 codes; guessing one that exists is hopeless, and the code gives no
# rights anyway
CODE_LENGTH = 10
# Path of the short links, also announced to the app in GET /api/v1/server
LINK_PATH = "/l/"
# Attempts to draw a code that is not taken yet; a clash is already unlikely at the first
CODE_ATTEMPTS = 5


@dataclass(frozen=True)
class ResolvedLink:
    """A code that leads to an object the user may open.

    :param link: The stored link.
    :param ctx: Group context of the user in the group of the object.
    :param kind: Kind of the object.
    :param target: Page, API path and name of the object.
    """

    link: ObjectLink
    ctx: GroupContext
    kind: LinkKind
    target: LinkTarget


def new_code() -> str:
    """Draws a random code.

    :return: ``CODE_LENGTH`` characters of ``ALPHABET``.
    """
    return "".join(secrets.choice(ALPHABET) for _ in range(CODE_LENGTH))


def normalise_code(code: str) -> str | None:
    """Reads a code as typed or scanned: case, spaces and dashes do not matter.

    :param code: Code from the path.
    :return: The code in stored form, ``None`` when it cannot be one.
    """
    cleaned = code.strip().upper().replace("-", "").replace(" ", "")
    if len(cleaned) != CODE_LENGTH or any(char not in ALPHABET for char in cleaned):
        return None
    return cleaned


def link_url(settings: Settings, code: str) -> str:
    """Builds the full address of a short link, as printed in a QR code.

    :param settings: Settings naming the public address of the installation.
    :param code: The code.
    :return: ``<BASE_URL>/l/<code>``.
    """
    return f"{settings.base_url.rstrip('/')}{LINK_PATH}{code}"


def all_link_kinds() -> dict[str, LinkKind]:
    """Lists the link kinds of every registered module, switched on or not.

    :return: Kinds by key.
    """
    from tutti.modules import MODULES

    return {kind.key: kind for module in MODULES for kind in module.link_kinds}


def may_create_links(group: Group) -> bool:
    """Tells whether new codes may be stored for a group.

    A read-only account takes reads only, and its pages are plain GETs, so the check is not left
    to ``load_group_context``: objects without a code just have none until the account is open.

    :param group: Group of the objects.
    :return: ``False`` for a read-only account.
    """
    return group.account.state != AccountState.READ_ONLY


def links_for(
    db: Session,
    group_id: uuid.UUID,
    kind: str,
    object_ids: Collection[uuid.UUID],
    *,
    create: bool = True,
) -> dict[uuid.UUID, str]:
    """Returns the codes of several objects of a group, creating the missing ones.

    :param db: Database session; new codes are flushed, the caller commits.
    :param group_id: Group of the objects, the caller checked that they belong to it.
    :param kind: Kind of the objects.
    :param object_ids: Their ids.
    :param create: Store codes for objects without one; ``False`` leaves them out of the result.
    :return: Code by object id.
    """
    ids = list(dict.fromkeys(object_ids))
    if not ids:
        return {}
    codes = {
        link.object_id: link.code
        for link in db.scalars(
            select(ObjectLink).where(
                ObjectLink.group_id == group_id,
                ObjectLink.kind == kind,
                ObjectLink.object_id.in_(ids),
            )
        )
    }
    missing = [object_id for object_id in ids if object_id not in codes]
    if create and missing:
        codes.update(_create_many(db, group_id, kind, missing))
        spec = all_link_kinds().get(kind)
        if spec is not None and spec.created is not None:
            spec.created(db, missing)
    return codes


def _create_many(
    db: Session, group_id: uuid.UUID, kind: str, object_ids: list[uuid.UUID]
) -> dict[uuid.UUID, str]:
    """Stores codes for many objects in one statement, a label sheet of a whole archive.

    Rows that clash (code taken, or a parallel request was first) are skipped by the database and
    then handled one by one by ``_create``.

    :param db: Database session.
    :param group_id: Group of the objects.
    :param kind: Kind of the objects.
    :param object_ids: Objects without a code.
    :return: Code by object id.
    """
    db.flush()
    now = utc_now()
    rows = [
        {
            "id": uuid.uuid4(),
            "group_id": group_id,
            "kind": kind,
            "object_id": object_id,
            "code": new_code(),
            "created_at": now,
        }
        for object_id in object_ids
    ]
    stored = db.execute(
        pg_insert(ObjectLink)
        .values(rows)
        .on_conflict_do_nothing()
        .returning(ObjectLink.object_id, ObjectLink.code)
    ).all()
    codes = {object_id: code for object_id, code in stored}
    for object_id in object_ids:
        if object_id not in codes:
            codes[object_id] = _create(db, group_id, kind, object_id)
    return codes


def link_for(
    db: Session, group_id: uuid.UUID, kind: str, object_id: uuid.UUID, *, create: bool = True
) -> str | None:
    """Returns the code of one object of a group, creating it on first use.

    :param db: Database session; a new code is flushed, the caller commits.
    :param group_id: Group of the object, the caller checked that it belongs to it.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :param create: Store a code when the object has none yet.
    :return: The code; ``None`` when there is none and ``create`` is ``False``.
    """
    return links_for(db, group_id, kind, [object_id], create=create).get(object_id)


def _create(db: Session, group_id: uuid.UUID, kind: str, object_id: uuid.UUID) -> str:
    """Stores a new code for an object, or the one a parallel request stored first.

    :param db: Database session.
    :param group_id: Group of the object.
    :param kind: Kind of the object.
    :param object_id: Its id.
    :return: The code of the object.
    :raises RuntimeError: When no free code was found after ``CODE_ATTEMPTS`` draws.
    """
    # Write what is pending first, so only the new link runs inside the savepoint
    db.flush()
    for _ in range(CODE_ATTEMPTS):
        link = ObjectLink(group_id=group_id, kind=kind, object_id=object_id, code=new_code())
        try:
            with db.begin_nested():
                db.add(link)
                db.flush()
        except IntegrityError:
            # Either the object got its link in the meantime or the code is taken
            existing = db.scalar(
                select(ObjectLink.code).where(
                    ObjectLink.group_id == group_id,
                    ObjectLink.kind == kind,
                    ObjectLink.object_id == object_id,
                )
            )
            if existing is not None:
                return existing
            continue
        return link.code
    raise RuntimeError("No free short link code found")


def resolve_code(db: Session, request: Request, user: User, code: str) -> ResolvedLink:
    """Finds the object of a code, with every check of its page.

    :param db: Database session of the request.
    :param request: Current request, for the state of the account.
    :param user: The logged-in user, from the session or a token.
    :param code: Code from the path.
    :return: The link with context and target.
    :raises HTTPException: 404 for an unknown code, a group the user is no member of, a switched
        off module and a deleted object; 403 for a member without the permission of the kind.
    """
    normalised = normalise_code(code)
    link = (
        db.scalar(select(ObjectLink).where(ObjectLink.code == normalised)) if normalised else None
    )
    group = db.get(Group, link.group_id) if link is not None else None
    if link is None or group is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    # 404 for outsiders and accounts marked for deletion, like every page of the group
    ctx = load_group_context(group.slug, user, db, request)
    kind = _usable_kind(ctx, link.kind)
    if kind is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    if not ctx.can(kind.permission):
        raise HTTPException(status.HTTP_403_FORBIDDEN)
    target = kind.resolve(db, group.id, [link.object_id]).get(link.object_id)
    if target is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND)
    return ResolvedLink(link=link, ctx=ctx, kind=kind, target=target)


def _usable_kind(ctx: GroupContext, key: str) -> LinkKind | None:
    """Finds a link kind among the modules the group has switched on.

    The permission is checked by the caller, so a member without it gets 403 like on the page.

    :param ctx: Group context of the request.
    :param key: Stored kind.
    :return: The kind, ``None`` when its module is off.
    """
    from tutti.modules import enabled_modules

    return next(
        (
            kind
            for module in enabled_modules(ctx.group)
            for kind in module.link_kinds
            if kind.key == key
        ),
        None,
    )


def count_open(db: Session, resolved: ResolvedLink) -> None:
    """Counts one opened short link in the statistics of its module, without the person.

    A read-only account is not counted, it takes no writes.

    :param db: Database session, the caller commits.
    :param resolved: The opened link.
    """
    group = resolved.ctx.group
    if not may_create_links(group):
        return
    bump(db, group.account_id, group.id, f"{resolved.kind.module}.link_opens")


def link_figures(module: str) -> tuple[StatFigure, ...]:
    """Lists the figures a module announces for its short links.

    :param module: Key of the module.
    :return: Opened short links per day (counting).
    """
    return (StatFigure(f"{module}.link_opens", N_("Aufrufe über QR-Code"), additive=True),)


def forget_links(connection: Connection, kind: str, object_id: uuid.UUID) -> None:
    """Removes the link of a deleted object; its printed code answers 404 from then on.

    :param connection: Connection of the transaction (also usable during a flush).
    :param kind: Kind of the object.
    :param object_id: Its id.
    """
    table = ObjectLink.__table__
    connection.execute(delete(table).where(table.c.kind == kind, table.c.object_id == object_id))
