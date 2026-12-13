# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prompts of the MCP server (#378, #455): ready-made tasks a user picks in the client.

Tutti itself never goes to the internet. Research runs in the client with its own web search;
the prompt tells the assistant where to look and how to write the result back with the tools of
``tools.py``. Clients show prompts as commands, Claude Code e.g. as
``/mcp__<server>__research_score_set``.
"""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import Field

from tutti.mcp_server.committee_tools import (
    IMPORT_MINUTES_STEPS,
    PLAN_MEETING_STEPS,
    WRITE_MINUTES_STEPS,
)
from tutti.mcp_server.organisation_tools import PLAN_STEPS

RESEARCH_STEPS = """\
Research the missing details of the score set {target} and fill them in.

1. Read it with get_score_set{group_hint}; with only a title, find it with \
search_score_sets first. Note title, composer, arranger, publisher and which \
of these are empty: genre, GEMA work number, duration, difficulty, tags.
2. Search the web with title, composer and arranger:
   - the publisher's page of exactly this edition (duration, grade, genre, sometimes the \
GEMA number),
   - the GEMA repertoire search (online.gema.de) for the work number; an arrangement can have \
its own number, take the one whose arranger matches,
   - recordings or concert programmes only as a last hint for the duration.
3. Leave a field out when the sources disagree or do not clearly belong to this edition. Never \
guess a GEMA number.
4. Show me a short table: field, current value, found value, source. Ask before writing \
unless I said to write directly.
5. Write with update_score_set, only the fields that changed. Duration in seconds, the grade as \
the publisher states it.
"""


def research_text(score_set: str, group: str | None = None) -> str:
    """Builds the research task for one score set.

    :param score_set: UUID of the score set, or its title when the assistant has to find it.
    :param group: Slug of the group, ``None`` when the client reaches only one.
    :return: The instructions for the assistant.
    """
    group_hint = f" (group {group})" if group else ""
    target = f'"{score_set}"'
    if group:
        target += f" in the group {group}"
    return RESEARCH_STEPS.format(target=target, group_hint=group_hint)


def plan_text(source: str, group: str | None = None, project: str | None = None) -> str:
    """Builds the planning task for an event or a project (#455).

    :param source: What to plan from: a template, minutes or a description of the event.
    :param group: Slug of the group, ``None`` when the client reaches only one.
    :param project: Project to plan into, ``None`` to find or create it.
    :return: The instructions for the assistant.
    """
    lines = [f"Plan from this: {source}"]
    if group:
        lines.append(f"Group: {group}")
    if project:
        lines.append(f"Project: {project}")
    return "\n".join(lines) + "\n\n" + PLAN_STEPS


def prepare_meeting_text(day: str | None = None, group: str | None = None) -> str:
    """Builds the task to prepare the next meeting of the committee (#602).

    :param day: Day of the meeting, ``None`` when the assistant asks or suggests one.
    :param group: Slug of the group, ``None`` when the client reaches only one.
    :return: The instructions for the assistant.
    """
    lines = [f"Prepare the meeting on {day}." if day else "Prepare the next meeting."]
    if group:
        lines.append(f"Group: {group}")
    return "\n".join(lines) + "\n\n" + PLAN_MEETING_STEPS


def write_minutes_text(notes: str, meeting: str | None = None, group: str | None = None) -> str:
    """Builds the task to turn notes into the minutes of a meeting (#602).

    :param notes: The notes: keywords, a transcript or a draft of the minutes.
    :param meeting: UUID, title or day of the meeting; ``None`` to find it from the notes.
    :param group: Slug of the group, ``None`` when the client reaches only one.
    :return: The instructions for the assistant.
    """
    lines = [f"Notes of the meeting:\n{notes}"]
    if meeting:
        lines.append(f"Meeting: {meeting}")
    if group:
        lines.append(f"Group: {group}")
    return "\n".join(lines) + "\n\n" + WRITE_MINUTES_STEPS


def import_minutes_text(source: str, group: str | None = None) -> str:
    """Builds the task to take over old minutes from a Word file (#603).

    :param source: The old minutes: the text of the file or its name, as the client hands it over.
    :param group: Slug of the group, ``None`` when the client reaches only one.
    :return: The instructions for the assistant.
    """
    lines = [f"Old minutes to take over:\n{source}"]
    if group:
        lines.append(f"Group: {group}")
    return "\n".join(lines) + "\n\n" + IMPORT_MINUTES_STEPS


def register_prompts(server: MCPServer) -> None:
    """Registers the prompts of Tutti on the MCP server.

    :param server: The MCP server.
    """

    @server.prompt(title="Notensatz recherchieren")
    def research_score_set(
        score_set: Annotated[
            str,
            Field(
                description="UUID or title of the score set; with a title the assistant finds "
                "it with search_score_sets first"
            ),
        ],
        group: Annotated[str | None, Field(description="Slug of the group, optional")] = None,
    ) -> str:
        """Research duration, GEMA work number, genre and grade of a score set on the web and
        fill them in."""
        return research_text(score_set, group)

    @server.prompt(title="Veranstaltung planen")
    def plan_event(
        source: Annotated[
            str,
            Field(
                description="What to plan from: name of a template, minutes of a meeting or a "
                "description of the event"
            ),
        ],
        group: Annotated[str | None, Field(description="Slug of the group, optional")] = None,
        project: Annotated[
            str | None, Field(description="Name or UUID of the project, optional")
        ] = None,
    ) -> str:
        """Turn a template, minutes or a description into tasks of a project: show the plan as
        a table first and enter it only after asking."""
        return plan_text(source, group, project)

    @server.prompt(title="Sitzung vorbereiten")
    def prepare_meeting(
        day: Annotated[
            str | None, Field(description="Day of the meeting, `YYYY-MM-DD`, optional")
        ] = None,
        group: Annotated[str | None, Field(description="Slug of the group, optional")] = None,
    ) -> str:
        """Plan the next committee meeting from the template with the submitted topics and the open
        items of the last one: show the plan first and create the meeting only after asking."""
        return prepare_meeting_text(day, group)

    @server.prompt(title="Protokoll schreiben")
    def write_minutes(
        notes: Annotated[
            str, Field(description="Notes of the meeting: keywords, a transcript or a draft")
        ],
        meeting: Annotated[
            str | None, Field(description="UUID, title or day of the meeting, optional")
        ] = None,
        group: Annotated[str | None, Field(description="Slug of the group, optional")] = None,
    ) -> str:
        """Turn notes into results, decisions and tasks of a meeting: check them as a dry run,
        show them and enter them only after asking. Never closes the minutes."""
        return write_minutes_text(notes, meeting, group)

    @server.prompt(title="Altes Protokoll übernehmen")
    def import_minutes(
        source: Annotated[
            str,
            Field(description="The old minutes: the text of the Word file or what the client has"),
        ],
        group: Annotated[str | None, Field(description="Slug of the group, optional")] = None,
    ) -> str:
        """Take over old minutes from a Word file as an imported meeting: dry runs first, nothing
        invented, confidential content stops the import. Never closes the minutes."""
        return import_minutes_text(source, group)
