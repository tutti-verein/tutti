# SPDX-License-Identifier: AGPL-3.0-or-later
"""Deterministic test users of the load test, the same for Dex and for the seed.

User ``n`` is member ``n % members`` of group ``n // members``. Dex names a user by the subject
it puts into the token; for its built-in password database that is the protobuf message
``{1: user id, 2: connector id}`` in URL-safe base64 without padding. The seed stores exactly
this subject in ``users.oidc_subject``, so the first login maps onto the seeded user and its
memberships.
"""

import base64
import uuid
from dataclasses import dataclass

# Password of every test user; the stack is local and thrown away after the run
PASSWORD = "tutti-loadtest"
# bcrypt hash of PASSWORD (cost 10) for the Dex configuration; one hash for all users keeps
# generating the configuration fast. bcrypt is no dependency of Tutti, check a new hash with
#   uvx --with bcrypt python -c 'import bcrypt; print(bcrypt.checkpw(b"<password>", b"<hash>"))'
PASSWORD_HASH = "$2b$10$vtBTpMOAKBznXQtAVCQlaOgsu1S8edxtLCWAZcN2udX2Wb7NQOQ2a"
# Id of Dex's built-in password connector, part of every subject
DEX_CONNECTOR = "local"
# Fixed namespace, so the ids are the same on every run and in every process
NAMESPACE = uuid.UUID("5f1d3c3e-8a51-4c8b-9a5e-1a0ad7e5c189")
# Member 0 of each group is its Notenwart (editor), member 1 its Inventarwart, member 2 sits in the
# committee (#590, only in groups of three or more members), the others are plain members
EDITOR_INDEX = 0
INVENTORY_INDEX = 1
COMMITTEE_INDEX = 2
# Groups that keep the books of a second legal entity, no test user belongs to them alone (#1390)
FRIENDS_PREFIX = "lastfoerderverein-"


@dataclass(frozen=True)
class Identity:
    """One test user as Dex and Tutti see it.

    :ivar index: Running number over all groups.
    :ivar user_id: Id of the user in Dex's password database.
    :ivar email: Login name at Dex.
    :ivar name: Display name.
    :ivar subject: ``sub`` claim Dex puts into the tokens.
    :ivar group: Number of the group the user belongs to.
    :ivar editor: Whether the user is the group's Notenwart.
    :ivar inventory: Whether the user is the group's Inventarwart.
    :ivar committee: Whether the user holds the standard role "committee" (#590).
    """

    index: int
    user_id: str
    email: str
    name: str
    subject: str
    group: int
    editor: bool
    inventory: bool
    committee: bool


def dex_subject(user_id: str, connector: str = DEX_CONNECTOR) -> str:
    """Builds the ``sub`` claim Dex issues for a user of a connector.

    :param user_id: Id of the user within the connector.
    :param connector: Id of the connector.
    :return: URL-safe base64 of the protobuf message, without padding.
    :raises ValueError: For ids of 128 bytes or more, which need a longer length prefix.
    """

    def field(number: int, value: str) -> bytes:
        """Encodes one length-delimited protobuf field.

        :param number: Field number.
        :param value: Text of the field.
        :return: Tag, length and bytes.
        """
        raw = value.encode()
        if len(raw) >= 128:
            raise ValueError("id too long for a one-byte length")
        return bytes([number << 3 | 2, len(raw)]) + raw

    message = field(1, user_id) + field(2, connector)
    return base64.urlsafe_b64encode(message).rstrip(b"=").decode()


def group_slug(group: int) -> str:
    """Builds the slug of a test group.

    :param group: Number of the group, from 0.
    :return: Slug such as ``lastgruppe-007``.
    """
    return f"lastgruppe-{group:03d}"


def friends_slug(group: int) -> str:
    """Builds the slug of the group that keeps the books of the friends' association (#1390).

    :param group: Number of the test group whose account it shares, from 0.
    :return: Slug such as ``lastfoerderverein-007``.
    """
    return f"{FRIENDS_PREFIX}{group:03d}"


def identity(index: int, members: int) -> Identity:
    """Describes test user ``index``.

    :param index: Running number over all groups.
    :param members: Members per group.
    :return: The user.
    """
    user_id = str(uuid.uuid5(NAMESPACE, f"user-{index}"))
    return Identity(
        index=index,
        user_id=user_id,
        email=f"musiker-{index:05d}@loadtest.invalid",
        name=f"Musiker {index:05d}",
        subject=dex_subject(user_id),
        group=index // members,
        editor=index % members == EDITOR_INDEX,
        inventory=index % members == INVENTORY_INDEX,
        committee=index % members == COMMITTEE_INDEX,
    )


def identities(groups: int, members: int) -> list[Identity]:
    """Lists all test users of a run.

    :param groups: Number of groups.
    :param members: Members per group.
    :return: ``groups * members`` users, ordered by group.
    """
    return [identity(index, members) for index in range(groups * members)]
