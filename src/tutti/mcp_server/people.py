# SPDX-License-Identifier: AGPL-3.0-or-later
"""Names to people for the tools of the MCP server (#455, #588, #602).

Assistants name people as text ("Anna", "Toni", "der Kassier"). The tools of several modules turn
such a name into a person of the API in one way: exactly one match becomes that person, none stays
free text, several return a question instead of a guess. The candidates come from the module: the
members of the organisation, the line-up of the committee. A candidate is a dict with
``membership_id`` (``None`` for a free-text name of a seat) and ``name``, and may carry ``aliases``
(a nickname or a function, matched as a whole) and ``seat_id``.
"""

import unicodedata
import uuid
from typing import Any

from mcp.server.mcpserver.exceptions import ToolError


def fold(text: str) -> str:
    """Brings a name into the form names are compared in: no accents, no case, single spaces.

    :param text: A name.
    :return: The folded name.
    """
    decomposed = unicodedata.normalize("NFKD", text)
    plain = "".join(char for char in decomposed if not unicodedata.combining(char))
    return " ".join(plain.casefold().split())


def match_members(name: str, members: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Finds the members a name stands for.

    The whole name wins, also a whole alias (nickname, function); otherwise every word of the
    name has to be a word of the member's name, so "Anna" finds "Anna Beispiel" but not
    "Annabell Muster".

    :param name: Name as the user or the text gives it.
    :param members: Candidates with ``name`` and optionally ``aliases``, e.g. the answer of
        ``GET /organisation/members``.
    :return: The members that fit, none, one or several.
    """
    wanted = fold(name)
    exact = [
        member
        for member in members
        if wanted in (fold(member["name"] or ""), *map(fold, member.get("aliases") or ()))
    ]
    if exact:
        return exact
    words = set(wanted.split())
    return [member for member in members if words <= set(fold(member["name"] or "").split())]


def same_person_once(candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Keeps one candidate per person, so a member with two seats is not an ambiguous name.

    :param candidates: Matching candidates.
    :return: The candidates, the first of each member (free-text names count by their name).
    """
    seen: set[tuple[str | None, str | None]] = set()
    unique = []
    for candidate in candidates:
        key = (
            (candidate["membership_id"], None)
            if candidate["membership_id"]
            else (None, candidate["name"])
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(candidate)
    return unique


def member_person(
    membership_id: str | None,
    name: str | None,
    match: str = "member",
    seat_id: str | None = None,
) -> dict[str, Any]:
    """Describes a member as a resolved person.

    :param membership_id: Membership in the group.
    :param name: Name of the member.
    :param match: How it was found: ``member`` or ``suggestion``.
    :param seat_id: Seat of the line-up the name stands for, left out of the result when ``None``.
    :return: ``membership_id``, ``name`` and ``match``, and ``seat_id`` when there is one.
    """
    person = {"membership_id": membership_id, "name": name, "match": match}
    if seat_id is not None:
        person["seat_id"] = seat_id
    return person


class People:
    """Turns names into persons of the API and collects the names that fit several members.

    :param members: Candidates: the answer of ``GET /organisation/members``, or the seats of the
        committee as ``membership_id``, ``name``, ``aliases`` and ``seat_id``.
    """

    def __init__(self, members: list[dict[str, Any]]) -> None:
        """Keeps the candidates of the group.

        :param members: Candidates as for the class.
        """
        self.members = members
        self.ambiguous: list[dict[str, Any]] = []

    def resolve(self, name: str | None, membership_id: uuid.UUID | None) -> dict[str, Any] | None:
        """Turns a name or a membership into the person fields of the API.

        :param name: Name given, empty text for nobody, ``None`` for not given.
        :param membership_id: Membership given, wins over the name.
        :return: ``membership_id``, ``name`` and ``match`` (member, text or none), plus
            ``seat_id`` for a seat; ``None`` when nothing was given or the name fits several
            candidates (then noted in ``ambiguous``). A seat held by a free-text name is a
            ``text`` person.
        :raises ToolError: For a membership that is not one of the group.
        """
        if membership_id is not None:
            found = [m for m in self.members if m["membership_id"] == str(membership_id)]
            if not found:
                raise ToolError(f"{membership_id} ist keine Mitgliedschaft dieser Gruppe.")
            return member_person(
                str(membership_id), found[0]["name"], seat_id=found[0].get("seat_id")
            )
        if name is None:
            return None
        if not name.strip():
            return {"membership_id": None, "name": None, "match": "none"}
        found = same_person_once(match_members(name, self.members))
        if len(found) == 1:
            only = found[0]
            if only["membership_id"] is None:
                return member_person(None, only["name"], "text", only.get("seat_id"))
            return member_person(only["membership_id"], only["name"], seat_id=only.get("seat_id"))
        if not found:
            return {"membership_id": None, "name": name.strip(), "match": "text"}
        if not any(entry["name"] == name for entry in self.ambiguous):
            self.ambiguous.append({"name": name, "candidates": found})
        return None

    def question(self, parameter: str = "assignee_membership_id") -> dict[str, Any] | None:
        """Builds the question for names that fit several members.

        :param parameter: Argument of the tool that takes the membership, named in the question.
        :return: The answer of a tool that wrote nothing, ``None`` when every name was clear.
        """
        if not self.ambiguous:
            return None
        names = ", ".join(f'"{entry["name"]}"' for entry in self.ambiguous)
        return {
            "written": False,
            "question": f"Mehrere Mitglieder passen zu {names}. Welches Mitglied ist gemeint? "
            f"Rufe das Tool noch einmal mit der membership_id auf ({parameter}) "
            "oder mit dem vollen Namen.",
            "ambiguous": self.ambiguous,
        }


def person_fields(person: dict[str, Any] | None, prefix: str) -> dict[str, Any]:
    """Writes a resolved person as the fields of a body.

    :param person: Result of ``People.resolve`` or ``None``.
    :param prefix: ``assignee`` or ``lead``.
    :return: ``<prefix>_membership_id`` and ``<prefix>_name``; empty for ``None``.
    """
    if person is None:
        return {}
    return {
        f"{prefix}_membership_id": person["membership_id"],
        f"{prefix}_name": None if person["membership_id"] else person["name"],
    }
