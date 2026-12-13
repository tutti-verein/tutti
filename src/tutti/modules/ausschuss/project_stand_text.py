# SPDX-License-Identifier: AGPL-3.0-or-later
"""Writes the state of a linked project as Markdown for the result of an agenda item (#772).

The text is what "Stand übernehmen" appends to the result: a heading line with the project and the
day, then one bullet per part (checklists with their progress, tasks, milestones, notes) and
indented lines for what changed since the previous meeting that linked the project. It is written
in the language of the request, like every text of the minutes, and edited by hand afterwards. A
part without entries is left out. Titles of tasks and checklist items are single lines, so a title
with a line break is flattened.
"""

from datetime import date

from tutti.clock import to_local
from tutti.i18n import _, format_day
from tutti.project_links.kinds import MilestoneEntry, ProjectStand, TaskEntry

# Names listed in one line before the rest is summed up
MAX_NAMES = 20


def _flat(text: str) -> str:
    """Puts a title on one line.

    :param text: Title.
    :return: The words joined by single spaces.
    """
    return " ".join(text.split())


def _task(entry: TaskEntry) -> str:
    """Writes a task with its due day.

    :param entry: The task.
    :return: ``Title`` or ``Title (bis 01.06.2027)``.
    """
    if entry.due_on is None:
        return _flat(entry.title)
    return _("{title} (bis {day})").format(title=_flat(entry.title), day=format_day(entry.due_on))


def _milestone(entry: MilestoneEntry) -> str:
    """Writes a milestone with its day.

    :param entry: The milestone.
    :return: ``Name (10.06.2027)``, with the day it was reached for a reached one.
    """
    day = entry.reached_on or entry.due_on
    return f"{_flat(entry.name)} ({format_day(day)})"


def _since_day(stand: ProjectStand) -> date | None:
    """Gives the local day the "since" parts reach back to.

    :param stand: The state.
    :return: The day, ``None`` without a previous meeting.
    """
    return to_local(stand.since).date() if stand.since is not None else None


def stand_text(stand: ProjectStand, day: date) -> str:
    """Writes the state of a project as Markdown.

    :param stand: The state, only the parts to take over (``ProjectStand.only``).
    :param day: Day the state is taken over, shown in the heading.
    :return: The text, a heading line followed by bullets; only the heading for an empty state.
    """
    lines = [
        _("**Stand Projekt „{name}“** ({status}, {day})").format(
            name=_flat(stand.name), status=stand.status_label, day=format_day(day)
        )
    ]
    since = _since_day(stand)
    since_text = format_day(since) if since is not None else ""
    if stand.checklists:
        lines.append(
            "- "
            + _("Checklisten: {lists}").format(
                lists=", ".join(f"{_flat(c.name)} {c.checked}/{c.total}" for c in stand.checklists)
            )
        )
        for checklist in stand.checklists:
            if checklist.newly_checked:
                lines.append(
                    "  - "
                    + _("Seit {day} abgehakt ({name}): {items}").format(
                        day=since_text,
                        name=_flat(checklist.name),
                        items=", ".join(_flat(t) for t in checklist.newly_checked),
                    )
                )
    if stand.tasks_total:
        lines.append(
            "- "
            + _("Aufgaben: {done} von {total} erledigt").format(
                done=stand.tasks_done, total=stand.tasks_total
            )
        )
        if stand.done_tasks:
            lines.append(
                "  - "
                + _("Seit {day} erledigt: {tasks}").format(
                    day=since_text, tasks=", ".join(_flat(t.title) for t in stand.done_tasks)
                )
            )
        if stand.open_tasks:
            rest = stand.open_tasks_total - len(stand.open_tasks)
            text = ", ".join(_task(t) for t in stand.open_tasks)
            if rest > 0:
                text += " " + _("und {count} weitere").format(count=rest)
            lines.append("  - " + _("Offen: {tasks}").format(tasks=text))
    if stand.next_milestones or stand.reached_milestones:
        parts = []
        if stand.next_milestones:
            parts.append(
                _("Nächste: {names}").format(
                    names=", ".join(_milestone(m) for m in stand.next_milestones)
                )
            )
        lines.append("- " + _("Meilensteine: {parts}").format(parts="; ".join(parts) or "–"))
        if stand.reached_milestones:
            lines.append(
                "  - "
                + _("Seit {day} erreicht: {names}").format(
                    day=since_text, names=", ".join(_milestone(m) for m in stand.reached_milestones)
                )
            )
    if stand.notes:
        lines.append("- " + _("Neueste Notizen:"))
        for note in stand.notes:
            entry = f"{_flat(note.title)} ({format_day(note.noted_on)})"
            if note.excerpt:
                entry += f": {note.excerpt}"
            lines.append(f"  - {entry}")
    return "\n".join(lines)
