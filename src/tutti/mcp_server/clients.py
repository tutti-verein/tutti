# SPDX-License-Identifier: AGPL-3.0-or-later
"""Clients of the MCP server and their rights, read from the environment (#378).

The MCP server bypasses the identity provider on purpose: the operator decides in the environment
who may use it and with which rights, independent of OIDC. A gateway such as LiteLLM can hand one
token on to many users. Each client is a name in ``MCP_CLIENTS`` with four variables:

- ``MCP_<NAME>_TOKEN``: the Bearer token, a secret (``.env.local``, ``secrets.env`` or a
  Kubernetes secret), at least ``MIN_TOKEN_LENGTH`` characters.
- ``MCP_<NAME>_GROUPS``: slugs of the groups, comma-separated, or ``*`` for every group.
- ``MCP_<NAME>_RIGHTS``: standard roles (``member``, ``editor``, ``inventar``, ``board``) and
  single permissions (``noten.lesen``), comma-separated; they add up like roles of a member.
- ``MCP_<NAME>_DISPLAY_NAME`` (optional): name of the client in the history.

``<NAME>`` is the client name in capitals with ``_`` for ``-``. A mistake stops the start with a
message that names the variable, never the token.
"""

import hmac
import os
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from tutti.models.user import SERVICE_SUBJECT_PREFIX

# Shortest token accepted; ``openssl rand -hex 32`` gives 64 characters
MIN_TOKEN_LENGTH = 32
# Client names: short, lower case, usable in a variable name and in a user subject
NAME_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,31}$")
ALL_GROUPS = "*"


class ClientConfigError(ValueError):
    """A client of the MCP server is configured wrongly; the message names the variable."""


@dataclass(frozen=True)
class McpClient:
    """One client of the MCP server with its token and what it may do.

    :param name: Name from ``MCP_CLIENTS``.
    :param token: The Bearer token; never logged or shown.
    :param groups: Slugs the client may reach, ``None`` for every group.
    :param permissions: Permission keys the client holds in each of its groups.
    :param display_name: Name of the service user, shown as actor in the history.
    """

    name: str
    token: str = field(repr=False)
    groups: frozenset[str] | None
    permissions: frozenset[str]
    display_name: str

    @property
    def subject(self) -> str:
        """Subject of the service user that stands for this client.

        :return: ``mcp:<name>``.
        """
        return f"{SERVICE_SUBJECT_PREFIX}{self.name}"

    def reaches(self, slug: str) -> bool:
        """Tells whether the client may work in a group.

        :param slug: Slug of the group.
        :return: ``True`` for a group of the client or for every group with ``*``.
        """
        return self.groups is None or slug in self.groups


def variable_prefix(name: str) -> str:
    """Builds the prefix of the variables of a client.

    :param name: Client name such as ``kasse-assistent``.
    :return: ``MCP_KASSE_ASSISTENT_``.
    """
    return f"MCP_{name.upper().replace('-', '_')}_"


def _split(value: str) -> list[str]:
    """Splits a comma-separated value and drops empty entries.

    :param value: Raw value of a variable.
    :return: The trimmed entries in order.
    """
    return [entry.strip() for entry in value.split(",") if entry.strip()]


def _rights(
    value: str,
    variable: str,
    roles: Mapping[str, frozenset[str]],
    permissions: frozenset[str],
) -> frozenset[str]:
    """Turns the roles and permissions of a client into permission keys.

    :param value: Raw value of ``MCP_<NAME>_RIGHTS``.
    :param variable: Name of the variable, for the message.
    :param roles: Permission keys by standard role key.
    :param permissions: Every permission key of the catalog.
    :return: The union of the named roles and permissions.
    :raises ClientConfigError: When the value is empty or names an unknown role or permission.
    """
    entries = _split(value)
    if not entries:
        raise ClientConfigError(f"{variable} is empty; name roles such as member or board")
    held: set[str] = set()
    for entry in entries:
        if entry in roles:
            held |= roles[entry]
        elif entry in permissions:
            held.add(entry)
        else:
            known = ", ".join(sorted(roles))
            raise ClientConfigError(
                f"{variable} names {entry!r}, which is neither a standard role ({known}) "
                "nor a permission"
            )
    return frozenset(held)


def load_clients(
    environ: Mapping[str, str],
    roles: Mapping[str, frozenset[str]],
    permissions: frozenset[str],
) -> list[McpClient]:
    """Reads the clients of the MCP server from the environment.

    :param environ: The environment, ``os.environ`` in the container.
    :param roles: Permission keys by standard role key, from ``standard_roles``.
    :param permissions: Every permission key of the catalog.
    :return: The clients in the order of ``MCP_CLIENTS``.
    :raises ClientConfigError: When ``MCP_CLIENTS`` is empty, a name is invalid or repeated, a
        variable is missing, a token is too short or shared by two clients, or a right is unknown.
    """
    names = _split(environ.get("MCP_CLIENTS", ""))
    if not names:
        raise ClientConfigError("MCP_CLIENTS is empty; name at least one client")
    clients: list[McpClient] = []
    for name in names:
        if not NAME_PATTERN.match(name):
            raise ClientConfigError(
                f"MCP_CLIENTS: {name!r} is no valid client name (a-z, 0-9 and -, up to 32)"
            )
        prefix = variable_prefix(name)
        if any(variable_prefix(client.name) == prefix for client in clients):
            raise ClientConfigError(f"MCP_CLIENTS names {name!r} twice")
        token = environ.get(f"{prefix}TOKEN", "").strip()
        if len(token) < MIN_TOKEN_LENGTH:
            raise ClientConfigError(
                f"{prefix}TOKEN is missing or shorter than {MIN_TOKEN_LENGTH} characters"
            )
        # Compared as bytes: compare_digest refuses str with characters outside ASCII
        if any(hmac.compare_digest(token.encode(), client.token.encode()) for client in clients):
            # The token decides the client; two clients with one token could not be told apart
            raise ClientConfigError(f"{prefix}TOKEN is the same as the token of another client")
        group_entries = _split(environ.get(f"{prefix}GROUPS", ""))
        if not group_entries:
            raise ClientConfigError(f"{prefix}GROUPS is empty; name slugs or * for all groups")
        groups = None if ALL_GROUPS in group_entries else frozenset(group_entries)
        rights = _rights(environ.get(f"{prefix}RIGHTS", ""), f"{prefix}RIGHTS", roles, permissions)
        display_name = environ.get(f"{prefix}DISPLAY_NAME", "").strip() or f"KI-Assistent {name}"
        clients.append(McpClient(name, token, groups, rights, display_name[:200]))
    return clients


def load_clients_from_environment() -> list[McpClient]:
    """Reads the clients with the roles and permissions of the module catalog.

    :return: The clients of ``os.environ``.
    :raises ClientConfigError: As ``load_clients``.
    """
    # Imported here: the module registry is heavy and only needed at the start of the server
    from tutti.access import all_permission_keys
    from tutti.groups.roles import standard_roles

    roles = {key: held for key, (_, held) in standard_roles().items()}
    return load_clients(os.environ, roles, all_permission_keys())


def client_for_token(clients: Iterable[McpClient], token: str) -> McpClient | None:
    """Finds the client of a Bearer token in constant time.

    Every token is compared, also after a match, so the time does not tell which one matched.

    :param clients: The configured clients.
    :param token: Token from the ``Authorization`` header.
    :return: The client, ``None`` for an unknown token.
    """
    found = None
    for client in clients:
        if hmac.compare_digest(token.encode(), client.token.encode()):
            found = client
    return found
