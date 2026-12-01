# SPDX-License-Identifier: AGPL-3.0-or-later
"""Prompts of the MCP server (#378): ready-made tasks a user picks in the client.

Tutti itself never goes to the internet. Research runs in the client with its own web search;
the prompt tells the assistant where to look and how to write the result back with the tools of
``tools.py``. Clients show prompts as commands, Claude Code e.g. as
``/mcp__<server>__research_score_set``.
"""

from typing import Annotated

from mcp.server.mcpserver import MCPServer
from pydantic import Field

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
