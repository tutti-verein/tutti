# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for the committee module (#602): meetings, minutes, tasks, decisions.

The questions an assistant gets most ("What did we decide about the new music stands?", "What is
still open from the last meeting?") get tools of their own that answer compactly: ids for the
next call, short field names, no timestamps or versions. Every tool goes through the API of the
group (``call`` of ``tools.py``), so the rights of the member apply: 403 without
``ausschuss.lesen`` (reading) or ``ausschuss.schreiben`` (writing), and a clear message when the
module is off.

Decisions of the issue: ``plan_meeting`` and ``write_minutes`` change many things at once and run
as a dry run unless the assistant passes ``dry_run=false``; ``add_topic`` and
``update_committee_task`` write at once. ``write_minutes`` never changes closed minutes, never
replaces a result that is there without ``overwrite`` and never closes the minutes. Closing and
sending mail are refused by the API for every call through this server (``refuse_assistant``).

Confidential items never reach an assistant, whatever the member may read: the API leaves them
out for calls through this server (``GroupContext.assistant``, see ``gateway.py``), so nothing here
filters. The counts of the tools are those the assistant may see.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date, time, timedelta
from decimal import Decimal
from typing import Annotated, Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field, ValidationError

from tutti.clock import today
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.paging import read_all
from tutti.mcp_server.people import People, fold
from tutti.modules.ausschuss.common import MAX_NAME, MAX_TEXT, CommitteeError, check_times
from tutti.modules.ausschuss.decisions_api import CommitteeDecisionInput, Votes
from tutti.modules.ausschuss.meetings_api import CommitteeMeetingInput
from tutti.modules.ausschuss.tasks_api import CommitteeTaskInput
from tutti.modules.ausschuss.topics_api import CommitteeTopicInput
from tutti.parts import short_number

BASE = "/committee"
# Entries a list tool returns when the assistant names no limit, and the most it may ask for
DEFAULT_LIMIT = 30
MAX_LIMIT = 200
# Longest text of a note in a list; the full text is in the meeting (``get_meeting``)
NOTE_LIMIT = 300
MODULE_OFF = (
    "Tutti antwortet 404: Der Ausschuss ist in dieser Gruppe nicht eingeschaltet, "
    "oder du gehörst der Gruppe nicht an."
)
MEETING_MISSING = (
    "Tutti antwortet 404: Diese Sitzung gibt es in dieser Gruppe nicht "
    "(oder der Ausschuss ist nicht eingeschaltet)."
)
# Statuses of a task somebody still has to look after
ACTIVE_STATUSES = ("open", "in_progress")
# Statuses in which minutes are closed: read only, also for the assistant
LOCKED_STATUSES = ("signing", "final")
# Most entries of one kind a call of ``write_minutes`` takes
MAX_ENTRIES = 100

# Hint of a dry run of ``plan_meeting`` for a day that is over, without ``imported``
PAST_DAY_HINT = "Der Tag liegt in der Vergangenheit – für ein altes Protokoll imported=true setzen."

# Closing sentence of every ``plan_meeting`` answer; the same whether confidential items exist or
# not, so the answer does not tell the assistant (and so the user) anything about them
PLAN_MEETING_NOTE = "Vertrauliche Punkte übernimmt ein Mitglied in Tutti."
CONFLICT = "Tutti antwortet 409"
# Closing sentence of the answers about taken-over minutes (#603): an assistant never closes them
IMPORT_NOTE = (
    "Die Übernahme ist nicht abgeschlossen: Das macht ein Mitglied in Tutti mit „Übernahme "
    "abschließen“ (der Assistent kann es nicht). Das Original als PDF hängt es dort an."
)

LimitArg = Annotated[
    int, Field(ge=1, le=MAX_LIMIT, description="Most entries to return; `total` tells how many")
]
MeetingIdArg = Annotated[uuid.UUID, Field(description="UUID of the meeting (see list_meetings)")]


def clip(text: str | None, limit: int = NOTE_LIMIT) -> str | None:
    """Shortens a text for a list.

    :param text: Text or ``None``.
    :param limit: Longest length.
    :return: The text, cut with an ellipsis when it is longer; ``None`` for no text.
    """
    if not text:
        return None
    if len(text) <= limit:
        return text
    return text[: limit - 1].rstrip() + "…"


def dropped_empty(entry: dict[str, Any]) -> dict[str, Any]:
    """Leaves out the fields that say nothing (``None``, empty text or list), so answers stay short.

    :param entry: A compact answer.
    :return: The entry without empty values; ``False`` and ``0`` stay.
    """
    return {key: value for key, value in entry.items() if value not in (None, "", [])}


def assignee_labels(task: dict[str, Any]) -> list[str]:
    """Names the people of a task as the minutes write them.

    :param task: A task of the API.
    :return: Labels such as ``Anna Beispiel`` or ``Max?``; a person without a label is left out.
    """
    return [
        f"{person['label']}{'?' if person['tentative'] else ''}"
        for person in task["assignees"]
        if person["label"]
    ]


def compact_task(task: dict[str, Any], *, with_meeting: bool = True) -> dict[str, Any]:
    """Shortens a task of the API to what the assistant needs.

    :param task: A task of the API (``CommitteeTaskOut``).
    :param with_meeting: Whether to name the meeting, left out inside a meeting.
    :return: Id, title, status, people, due day, whether it is overdue, the note cut short.
    """
    short: dict[str, Any] = {
        "id": task["id"],
        "title": task["title"],
        "status": task["status"],
        "people": assignee_labels(task),
        "due_on": task["due_on"],
        "overdue": task["overdue"] or None,
        "suggested_due": task["suggested_due"],
        "note": clip(task["note"]),
    }
    if with_meeting:
        short["meeting_id"] = task["meeting_id"]
        short["meeting_day"] = task["meeting_day"]
        short["item_id"] = task["item_id"]
    if task["handover"] is not None:
        short["handed_over_to"] = task["handover"]["label"] or task["handover"]["kind"]
    return dropped_empty(short)


def compact_decision(decision: dict[str, Any], *, with_meeting: bool = True) -> dict[str, Any]:
    """Shortens a decision of the API to what the assistant needs.

    :param decision: A decision of the API (``CommitteeDecisionOut``).
    :param with_meeting: Whether to name the meeting and the item, left out inside a meeting.
    :return: Id, number, text, result, votes, amount, condition and what it replaces.
    """
    votes = [decision["votes_yes"], decision["votes_no"], decision["votes_abstain"]]
    short: dict[str, Any] = {
        "id": decision["id"],
        "number": decision["number"],
        "text": decision["text"],
        "result": decision["result"],
        "votes": (
            {"yes": votes[0], "no": votes[1], "abstain": votes[2]}
            if any(vote is not None for vote in votes)
            else None
        ),
        "amount": decision["amount"],
        "condition": decision["condition"],
        "replaced_by": (decision["replaced_by"] or {}).get("number")
        or (decision["replaced_by"] or {}).get("id"),
        "replaces": [entry["number"] or entry["id"] for entry in decision["replaces"]],
    }
    if with_meeting:
        short["meeting_id"] = decision["meeting_id"]
        short["meeting_day"] = decision["meeting_day"]
        short["item_title"] = decision["item_title"]
        short["rubric"] = decision["rubric_name"]
    return dropped_empty(short)


def compact_hit(hit: dict[str, Any]) -> dict[str, Any]:
    """Shortens a hit of the search to what the assistant needs.

    :param hit: A hit of the API (``CommitteeSearchHitOut``).
    :return: Kind, id, title, the excerpt as one text with the found words in ``**``, the meeting.
    """
    excerpt = "".join(
        f"**{part['text']}**" if part["marked"] else part["text"] for part in hit["excerpt"]
    )
    return dropped_empty(
        {
            "kind": hit["kind"],
            "id": hit["id"],
            "title": hit["title"],
            "excerpt": excerpt,
            "meeting_id": hit["meeting_id"],
            "meeting_title": hit["meeting_title"],
            "meeting_day": hit["meeting_day"],
            "item_id": hit["item_id"],
            "rubric": hit["rubric_name"],
        }
    )


def person_name(person: dict[str, Any] | None) -> str | None:
    """Reads the name of a person of a meeting (chair, minute taker).

    :param person: ``CommitteePersonOut`` or ``None``.
    :return: The display name, ``None`` for nobody.
    """
    return person["display_name"] if person else None


def meeting_view(
    meeting: dict[str, Any], decisions: list[dict[str, Any]], tasks: list[dict[str, Any]]
) -> dict[str, Any]:
    """Builds the compact reading of a meeting: agenda by section with results, decisions, tasks.

    :param meeting: A meeting of the API (``CommitteeMeetingOut``).
    :param decisions: The decisions of the meeting.
    :param tasks: The tasks of the meeting, all statuses.
    :return: Data of the meeting, attendance, the sections with their items, decisions and tasks
        at each item, and those without an item.
    """
    decisions_of: dict[str | None, list[dict[str, Any]]] = {}
    for decision in decisions:
        decisions_of.setdefault(decision["item_id"], []).append(
            compact_decision(decision, with_meeting=False)
        )
    tasks_of: dict[str | None, list[dict[str, Any]]] = {}
    for task in tasks:
        tasks_of.setdefault(task["item_id"], []).append(compact_task(task, with_meeting=False))
    agenda = [
        dropped_empty(
            {
                "section": section["name"],
                "items": [
                    dropped_empty(
                        {
                            "id": item["id"],
                            "number": item["number"],
                            "title": item["title"],
                            "outcome": item["outcome"],
                            "preparation": item["preparation"],
                            "result": item["result"],
                            "decisions": decisions_of.get(item["id"], []),
                            "tasks": tasks_of.get(item["id"], []),
                        }
                    )
                    for item in section["items"]
                ],
            }
        )
        for section in meeting["sections"]
    ]
    return dropped_empty(
        {
            "id": meeting["id"],
            "title": meeting["title"],
            "day": meeting["day"],
            "start_time": meeting["start_time"],
            "end_time": meeting["end_time"],
            "location": meeting["location"],
            "status": meeting["status"],
            "imported": meeting.get("imported") or None,
            "chair": person_name(meeting["chair"]),
            "minutes_by": person_name(meeting["minutes_by"]),
            "attendance": [
                {"name": entry["display_name"], "status": entry["status"]}
                for entry in meeting["attendance"]
            ],
            "agenda": agenda,
            "decisions_without_item": decisions_of.get(None, []),
            "tasks_without_item": tasks_of.get(None, []),
        }
    )


def seat_candidates(seats: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Turns the line-up into the candidates a name is matched against.

    A seat is a candidate under the name of its holder; the nickname ("Toni") and the function
    ("Kassier") count as whole names too (``people.match_members``).

    :param seats: Answer of ``GET /committee/seats?current=true``.
    :return: Candidates with ``membership_id``, ``name``, ``aliases`` and ``seat_id``; seats
        without a holder are left out.
    """
    return [
        {
            "membership_id": seat["membership_id"],
            "name": seat["display_name"],
            "aliases": [alias for alias in (seat["short_name"], seat["function"]) if alias],
            "seat_id": seat["id"],
        }
        for seat in seats
        if seat["display_name"]
    ]


def unclear_name(people: People) -> dict[str, Any] | None:
    """Builds the question for a name that fits several people, for a tool that only reads.

    :param people: Resolver after ``resolve``.
    :return: The question with the candidates, ``None`` when every name was clear.
    """
    question = people.question()
    if question is None:
        return None
    return {key: value for key, value in question.items() if key != "written"}


def by_due_day(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Orders tasks by due day (those without one last), then meeting day.

    :param entries: Tasks of the API.
    :return: The tasks in that order.
    """
    return sorted(
        entries,
        key=lambda task: (task["due_on"] is None, task["due_on"] or "", task["meeting_day"]),
    )


PLAN_MEETING_STEPS = """\
Prepare the next meeting of the committee; write nothing before the user agreed.

1. Read the last meeting with list_meetings and get_meeting, and what is open with \
list_committee_tasks (meeting_id), so you know what the committee still owes.
2. Call plan_meeting with the day (and, if the user named them, template, place, times, chair, \
minute taker) and dry_run=true. It shows the template, the topics that were submitted (by the \
members, wanted for this month or waiting) and the open items of the last meeting that would be \
taken over, and the tasks of the last meeting that are still open.
3. Show the user a short plan: day and place, then the agenda by section with the topics and \
carried-over items, then the open tasks. Ask which topics to take (pass topic_ids) and whether to \
carry over the open items (carry_over).
4. Only after the user agreed, call plan_meeting again with the same arguments and \
dry_run=false. Tutti plans the meeting; sending the agenda to the committee is done by a member \
in Tutti, you cannot send mail.
"""

WRITE_MINUTES_STEPS = """\
Turn notes into minutes; write nothing before the user agreed, and never close the minutes.

1. Find the meeting with list_meetings and read its agenda with get_meeting (item numbers, \
results already there, tasks, decisions). Closed minutes cannot be changed.
2. From the notes make: one result per agenda item (short, factual, as it belongs in the \
minutes), one decision per vote with its result and votes, one task per assignment with the \
person as the notes name them and the due day if the notes give one. Refer to items by their \
number. Do not invent people, votes or dates.
3. Call write_minutes with results, decisions and tasks and dry_run=true. Show the user what \
would be written, what is skipped (a result that is there stays unless overwrite) and every error.
4. If the tool returns a question (a name fits several people), ask the user who is meant and \
pass membership_ids.
5. Only after the user agreed, call write_minutes again with dry_run=false. Tell the user what \
was written and that closing the minutes is up to a member in Tutti: you cannot close or send them.
"""

IMPORT_MINUTES_STEPS = """\
Take over old minutes (a Word file from before Tutti); write nothing before the user agreed, and \
never close the minutes.

1. Read the file completely. Only what is written there counts: invent nothing, keep the wording.
2. Look for confidential content: personnel matters, details about children, health. If there is \
any, or you are not sure, stop, tell the user and recommend the simple way without an assistant \
(in Tutti: take over minutes, attach the PDF as a confidential document). Ask before going on.
3. Call plan_meeting with imported=true, day, title and dry_run=true. Show the sections of the \
template. Only after the user agreed, call it again with dry_run=false.
4. Call write_minutes with dry_run=true: new_items (one agenda item per point of the minutes, in \
the section it stands under), results, decisions and tasks. Keep the wording of the minutes. Put \
what is unclear into the result of the item instead of guessing tasks or decisions. Name a person \
only when it is clear; a date without a year is not guessed (leave the due day out and note it). \
Show the user the dry run.
5. Only after the user agreed, call write_minutes with dry_run=false. Tasks of taken-over minutes \
are done, they never show up as open.
6. You do not upload files: ask the user to attach the original PDF to the meeting in Tutti and to \
press "Übernahme abschließen". You cannot close the minutes.
"""

PLAN_MEETING_DESCRIPTION = f"""\
Plan a meeting of the committee from a template, with the topics that were submitted and the \
open items of the last meeting. Runs as a dry run by default and writes nothing: it names the \
template and its sections, the topics that would go on the agenda (by default every topic that \
is wanted for the month of the meeting or waits: `deferred` and `requested`; pass topic_ids to \
choose), the open items of the last meeting that would be taken over and its tasks that are \
still open. With imported=true (old minutes from before Tutti, the day in the past) it plans \
a meeting with the sections of the template and nothing else: no topics, no carried-over items, \
no invitation; a member closes it in Tutti. With dry_run=false it creates the meeting, puts \
the topics on the agenda and takes the open items over; when a later step fails, the meeting \
stays and the answer lists the failed steps. A second meeting on the same day is refused \
unless same_day_ok.

{PLAN_MEETING_STEPS}"""

WRITE_MINUTES_DESCRIPTION = f"""\
Enter many results, decisions and tasks into the minutes of one meeting at once. Runs as a dry \
run by default and writes nothing: it shows what would be written per agenda item, what is \
skipped and each error. Items are named by their number (as in get_meeting) or their UUID, \
people by name, nickname or function of the line-up: exactly one match becomes that member, no \
match stays free text, several matches return a question instead of a guess. A result that is \
there is never replaced unless overwrite is set (per entry or for all); a decision or task with \
the same text at the same item is skipped. Closed minutes (signing, final) are refused. With an \
error or an open question nothing is written. With dry_run=false the entries are written one \
by one and the answer lists those that failed (`conflict` when somebody changed the item \
meanwhile). It never closes the minutes. In taken-over minutes (`imported`) tasks are \
created as done, and new_items creates the agenda items first (section = name of a section of \
the meeting); the entries name such an item by its exact title.

{WRITE_MINUTES_STEPS}"""


class ResultDraft(BaseModel):
    """The result of one agenda item, as it belongs in the minutes."""

    item: str = Field(description="Number of the agenda item (as in get_meeting) or its UUID")
    result: str = Field(
        min_length=1, max_length=MAX_TEXT, description="Markdown text of the result"
    )
    outcome: Literal["open", "done", "deferred"] | None = Field(
        None,
        description="What became of the item; `deferred` puts it into the topic store. "
        "Left out, it stays as it is",
    )
    overwrite: bool = Field(
        False, description="Replace the result that is there; without it the item is skipped"
    )


class DecisionDraft(BaseModel):
    """A decision taken at one agenda item."""

    item: str = Field(description="Number of the agenda item (as in get_meeting) or its UUID")
    text: str = Field(min_length=1, max_length=MAX_TEXT, description="The decision, short")
    result: Literal["accepted", "rejected"] = "accepted"
    votes_yes: Votes | None = Field(None, ge=0)
    votes_no: Votes | None = Field(None, ge=0)
    votes_abstain: Votes | None = Field(None, ge=0)
    amount: Decimal | None = Field(None, description="Euros, if the decision is about money")
    condition: str | None = Field(None, max_length=MAX_TEXT)


class MinutesTaskDraft(BaseModel):
    """A task that came out of one agenda item."""

    item: str = Field(description="Number of the agenda item (as in get_meeting) or its UUID")
    title: str = Field(min_length=1, max_length=MAX_NAME)
    note: str | None = Field(None, max_length=MAX_TEXT, description="Markdown")
    due_on: date | None = Field(None, description="Without a day the next meeting is suggested")
    people: list[str] = Field(
        default_factory=list,
        description='Names, nicknames or functions as the notes write them ("Anna", "Toni", '
        '"Kassier"); a name followed by `?` is not settled yet. No match stays free text',
    )
    membership_ids: list[uuid.UUID] = Field(
        default_factory=list, description="Memberships, after a question about a name"
    )


class NewItemDraft(BaseModel):
    """An agenda item of taken-over minutes (#603), created in a section of the meeting."""

    section: str = Field(description="Name of the section (rubric) of the meeting")
    title: str = Field(min_length=1, max_length=MAX_NAME)
    preparation: str | None = Field(
        None, max_length=MAX_TEXT, description="Markdown, what was written before the meeting"
    )


def flat_items(meeting: dict[str, Any]) -> list[dict[str, Any]]:
    """Lists the items of a meeting in agenda order, each with the name of its section.

    :param meeting: A meeting of the API (``CommitteeMeetingOut``).
    :return: The items with an added ``section``.
    """
    return [
        {**item, "section": section["name"]}
        for section in meeting["sections"]
        for item in section["items"]
    ]


def find_item(items: list[dict[str, Any]], reference: str) -> dict[str, Any] | None:
    """Finds an agenda item by its number or UUID.

    :param items: Items of ``flat_items``.
    :param reference: ``3``, ``#3``, ``3.``, the UUID of the item or its exact title (when
        only one item has it; for the items a dry run would create, #603).
    :return: The item, ``None`` when none fits.
    """
    text = reference.strip().lstrip("#").rstrip(".").strip().lower()
    number = short_number(text)
    if number is not None:
        return next((item for item in items if item["number"] == number), None)
    found = next((item for item in items if item["id"] == text), None)
    if found is not None:
        return found
    same_title = [item for item in items if fold(item["title"]) == fold(reference)]
    return same_title[0] if len(same_title) == 1 else None


def agenda_hint(items: list[dict[str, Any]]) -> str:
    """Names the items of a meeting for an error message.

    :param items: Items of ``flat_items``.
    :return: ``1 Begrüßung, 2 Neue Notenpulte``.
    """
    return ", ".join(f"{item['number'] or 'neu'} {item['title']}" for item in items) or (
        "keine Punkte"
    )


def assignee_bodies(
    people: People, names: list[str], membership_ids: list[uuid.UUID]
) -> tuple[list[dict[str, Any]], list[str]]:
    """Turns the people of a task into the assignees of the API.

    A name that fits one person of the line-up becomes that member, one that fits none stays free
    text, one that fits several is noted in ``people`` for the question; a trailing ``?`` marks the
    person as not settled yet.

    :param people: Resolver over the line-up.
    :param names: Names as the notes write them.
    :param membership_ids: Memberships given after a question.
    :return: Assignees (``membership_id`` or ``name``, and ``tentative``) and their names for a
        preview; a name that is unclear is left out.
    :raises ToolError: For a membership that is not one of the group.
    """
    bodies: list[dict[str, Any]] = []
    labels: list[str] = []
    for raw in names:
        tentative = raw.strip().endswith("?")
        person = people.resolve(raw.strip().rstrip("?").strip(), None)
        if person is None or person["match"] == "none":
            continue
        body = (
            {"membership_id": person["membership_id"]}
            if person["membership_id"]
            else {"name": person["name"]}
        )
        bodies.append({**body, "tentative": tentative})
        labels.append(f"{person['name']}{'?' if tentative else ''}")
    for membership_id in membership_ids:
        person = people.resolve(None, membership_id)
        if person is not None:
            bodies.append({"membership_id": person["membership_id"], "tentative": False})
            labels.append(person["name"] or "")
    return bodies, labels


def without(entry: dict[str, Any], *keys: str) -> dict[str, Any]:
    """Leaves keys out of an entry of a preview, the ids and versions the assistant need not see.

    :param entry: An entry.
    :param keys: Keys to drop.
    :return: The entry without them.
    """
    return {key: value for key, value in entry.items() if key not in keys}


def month_start(day: date) -> date:
    """Gives the first day of a month.

    :param day: Any day.
    :return: The first of its month.
    """
    return day.replace(day=1)


def next_month_start(day: date) -> date:
    """Gives the first day of the month after a day.

    :param day: Any day.
    :return: The first of the next month.
    """
    return (month_start(day) + timedelta(days=32)).replace(day=1)


def suggested_topics(topics: list[dict[str, Any]], day: date) -> list[dict[str, Any]]:
    """Picks and orders the topics worth putting on the agenda of a meeting day.

    The rule of ``GET /meetings/{id}/topic-suggestions``, for a meeting that does not exist yet:
    topics wanted for the day or month of the meeting first (by day), then those without a wish
    or wanted earlier, ``deferred`` before ``requested``, the longest waiting first; a topic
    wanted for a later month is not suggested yet.

    :param topics: Topics of the API with the status ``requested`` or ``deferred``.
    :param day: Day of the meeting.
    :return: The topics in the order to show them, each with a ``reason``.
    """
    first, after = month_start(day), next_month_start(day)
    wanted = []
    waiting = []
    for topic in topics:
        wish = date.fromisoformat(topic["wanted_for"]) if topic["wanted_for"] else None
        if wish is None or wish < first:
            waiting.append(topic)
        elif wish < after:
            wanted.append((wish, topic))
    wanted.sort(key=lambda entry: (entry[0] != day, entry[0], entry[1]["created_at"]))
    waiting.sort(key=lambda topic: (topic["status"] != "deferred", topic["updated_at"]))
    return [{**topic, "reason": "wanted"} for _, topic in wanted] + [
        {**topic, "reason": "deferred" if topic["status"] == "deferred" else "open"}
        for topic in waiting
    ]


def compact_topic(topic: dict[str, Any]) -> dict[str, Any]:
    """Shortens a topic of the API to what the assistant needs.

    :param topic: A topic of the API (``CommitteeTopicOut``) with an optional ``reason``.
    :return: Id, title, short description, status, who submitted it, the wish and the reason.
    """
    requested_by = topic["requested_by"]
    return dropped_empty(
        {
            "id": topic["id"],
            "title": topic["title"],
            "description": clip(topic["description"]),
            "status": topic["status"],
            "requested_by": requested_by["display_name"] if requested_by else None,
            "wanted_for": topic["wanted_for"],
            "reason": topic.get("reason"),
        }
    )


def register_committee_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of the committee module (reading and writing) on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    async def read(
        ctx: Context,
        group: str | None,
        tail: str,
        params: dict[str, Any] | None = None,
        *,
        missing: str = MODULE_OFF,
    ) -> Any:
        """Reads a route of the committee and names a 404 in words.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param tail: Path below ``/committee``.
        :param params: Query parameters; ``None`` values are left out.
        :param missing: Message for a 404, which means the module is off or the object is missing.
        :return: The JSON of the API.
        :raises ToolError: With ``missing`` for a 404, else as ``call``.
        """
        try:
            return await call(ctx, group, "GET", f"{BASE}{tail}", params)
        except ToolError as error:
            if str(error).startswith("Tutti antwortet 404"):
                raise ToolError(missing) from error
            raise

    async def rubric_id_for(ctx: Context, group: str | None, name: str) -> str:
        """Finds a rubric of the committee by its name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param name: Name as the assistant gives it; the whole name wins over a part of one.
        :return: The id of the rubric.
        :raises ToolError: When the name fits none or several rubrics, with the names there are.
        """
        rubrics = await read(ctx, group, "/rubrics")
        wanted = fold(name)
        found = [entry for entry in rubrics if fold(entry["name"]) == wanted] or [
            entry for entry in rubrics if wanted in fold(entry["name"])
        ]
        if len(found) != 1:
            names = ", ".join(entry["name"] for entry in rubrics)
            raise ToolError(
                f'Rubrik "{name}" ist nicht eindeutig oder unbekannt. Rubriken: {names}'
            )
        return str(found[0]["id"])

    async def line_up(ctx: Context, group: str | None) -> People:
        """Reads the line-up of the committee to turn names into people.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :return: The resolver over the current seats.
        """
        return People(seat_candidates(await read(ctx, group, "/seats", {"current": True})))

    async def send(
        ctx: Context,
        group: str | None,
        method: str,
        tail: str,
        body: Any = None,
        *,
        missing: str = MODULE_OFF,
    ) -> Any:
        """Writes to a route of the committee and names a 404 in words.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param method: ``POST``, ``PATCH`` or ``PUT``.
        :param tail: Path below ``/committee``.
        :param body: JSON body.
        :param missing: Message for a 404.
        :return: The JSON of the API.
        :raises ToolError: With ``missing`` for a 404, else as ``call``.
        """
        try:
            return await call(ctx, group, method, f"{BASE}{tail}", None, body)
        except ToolError as error:
            if str(error).startswith("Tutti antwortet 404"):
                raise ToolError(missing) from error
            raise

    async def writable_meeting(ctx: Context, group: str | None, meeting_id: uuid.UUID) -> Any:
        """Reads a meeting and checks that minutes may still be written to it.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param meeting_id: The meeting.
        :return: The meeting of the API.
        :raises ToolError: For a meeting that is closed (signing, final) or cancelled.
        """
        meeting = await read(ctx, group, f"/meetings/{meeting_id}", missing=MEETING_MISSING)
        if meeting["status"] in LOCKED_STATUSES:
            raise ToolError(
                f"Das Protokoll „{meeting['title']}“ ist abgeschlossen (Status "
                f"{meeting['status']}) und wird nicht geändert. Zum Ändern muss es ein Mitglied "
                "in Tutti selbst wieder öffnen."
            )
        if meeting["status"] == "cancelled":
            raise ToolError(f"Die Sitzung „{meeting['title']}“ ist abgesagt.")
        return meeting

    async def open_tasks(
        ctx: Context, group: str | None, params: dict[str, Any]
    ) -> list[dict[str, Any]]:
        """Reads the tasks somebody still has to look after: open and in progress together.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None`` for the only group.
        :param params: Filters of ``GET /committee/tasks`` without ``status``.
        :return: The tasks by due day.
        """
        found: list[dict[str, Any]] = []
        for status in ACTIVE_STATUSES:
            found.extend(
                await read_all(
                    lambda page: read(ctx, group, "/tasks", page), {**params, "status": status}
                )
            )
        return by_due_day(found)

    @server.tool(annotations=READ)
    async def list_meetings(
        ctx: Context,
        group: GroupArg = None,
        year: Annotated[int | None, Field(ge=1900, le=2200, description="Only this year")] = None,
        status: Annotated[
            Literal["planned", "running", "review", "signing", "final", "cancelled"] | None,
            Field(description="Only meetings in this status; `final` are the closed minutes"),
        ] = None,
        limit: LimitArg = 20,
    ) -> dict[str, Any]:
        """List the meetings of the committee: upcoming ones first (the soonest first), then past
        ones (the latest first), each with day, place, status, number of agenda items and number of
        open tasks (taken-over minutes are marked `imported` and have none). Use the id with
        get_meeting. Confidential items are never delivered to assistants and are not counted."""
        meetings = await read_all(
            lambda page: read(ctx, group, "/meetings", page), {"year": year, "status": status}
        )
        counts: dict[str, int] = {}
        for task in await open_tasks(ctx, group, {}):
            counts[task["meeting_id"]] = counts.get(task["meeting_id"], 0) + 1
        listed = [
            dropped_empty(
                {
                    "id": meeting["id"],
                    "title": meeting["title"],
                    "day": meeting["day"],
                    "start_time": meeting["start_time"],
                    "location": meeting["location"],
                    "status": meeting["status"],
                    "imported": meeting.get("imported") or None,
                    "items": meeting["items"],
                    "open_tasks": counts.get(meeting["id"], 0),
                }
            )
            for meeting in meetings[:limit]
        ]
        return {"total": len(meetings), "count": len(listed), "meetings": listed}

    @server.tool(annotations=READ)
    async def get_meeting(
        ctx: Context, meeting_id: MeetingIdArg, group: GroupArg = None
    ) -> dict[str, Any]:
        """Get one meeting of the committee: day, place, chair, minute taker, attendance and the
        agenda by section. Each item has its number, outcome, preparation and result (as written
        in the minutes), the decisions made on it and the tasks that came out of it; decisions and
        tasks without an item follow. Confidential items are never delivered to assistants."""
        base = f"/meetings/{meeting_id}"
        meeting = await read(ctx, group, base, missing=MEETING_MISSING)
        decisions = await read_all(
            lambda page: read(ctx, group, "/decisions", page), {"meeting_id": str(meeting_id)}
        )
        tasks = await read_all(
            lambda page: read(ctx, group, "/tasks", page), {"meeting_id": str(meeting_id)}
        )
        return meeting_view(meeting, decisions, tasks)

    @server.tool(annotations=READ)
    async def search_minutes(
        ctx: Context,
        query: Annotated[
            str,
            Field(
                min_length=1,
                max_length=200,
                description="Words to find in agenda items, results, decisions, tasks and "
                'topics; all words must occur, `or`, `-word` and `"exact phrase"` work, a typo '
                "still finds the word",
            ),
        ],
        group: GroupArg = None,
        year: Annotated[
            int | None, Field(ge=1900, le=2200, description="Only meetings of this year")
        ] = None,
        page: Annotated[int, Field(ge=1)] = 1,
        per_page: Annotated[int, Field(ge=1, le=50, description="Hits to return")] = 10,
    ) -> dict[str, Any]:
        """Search everything the committee discussed: agenda items with preparation and result,
        decisions, tasks and topics, the best hits first. Each hit names kind, id, meeting and an
        excerpt with the found words in **. Answers "What did we decide about the new music
        stands?" together with list_decisions. Confidential items are never delivered to
        assistants and are not found."""
        params = {"q": query, "year": year, "page": page, "per_page": per_page}
        found = await read(ctx, group, "/search", params)
        hits = [compact_hit(hit) for hit in found["items"]]
        return {"total": found["total"], "page": page, "count": len(hits), "hits": hits}

    @server.tool(annotations=READ)
    async def list_committee_tasks(
        ctx: Context,
        group: GroupArg = None,
        person: Annotated[
            str | None,
            Field(
                description="Name, nickname or function of a person of the line-up, e.g. "
                '"Anna", "Toni" or "Kassier". One match filters by that member (and the seats '
                "they hold), no match by the free text, several matches return a question"
            ),
        ] = None,
        meeting_id: Annotated[
            uuid.UUID | None, Field(description="Only tasks of this meeting (see list_meetings)")
        ] = None,
        overdue: Annotated[bool, Field(description="Only tasks past their due day")] = False,
        status: Annotated[
            Literal["active", "open", "in_progress", "done", "dropped", "all"],
            Field(description="`active`: open and in progress; `all`: every status"),
        ] = "active",
        limit: LimitArg = 50,
    ) -> dict[str, Any]:
        """List the tasks that came out of committee meetings, by due day, each with people, due
        day, status, whether it is overdue and the meeting. By default only tasks still to do.
        Answers "What is still open from the last meeting?" (with meeting_id) and "What does Anna
        still have to do?" (with person). Confidential items are never delivered to assistants."""
        params: dict[str, Any] = {"meeting_id": str(meeting_id) if meeting_id else None}
        resolved = None
        if person is not None and person.strip():
            people = People(seat_candidates(await read(ctx, group, "/seats", {"current": True})))
            resolved = people.resolve(person, None)
            if resolved is None:
                return unclear_name(people) or {}
            if resolved["membership_id"]:
                params["membership_id"] = resolved["membership_id"]
            else:
                params["name"] = resolved["name"]
        if status == "active" and not overdue:
            tasks = await open_tasks(ctx, group, params)
        else:
            tasks = await read_all(
                lambda page: read(ctx, group, "/tasks", page),
                {
                    **params,
                    "overdue": overdue or None,
                    "status": None if status in ("active", "all") else status,
                },
            )
        listed = [compact_task(task) for task in tasks[:limit]]
        answer: dict[str, Any] = {"total": len(tasks), "count": len(listed), "tasks": listed}
        if resolved is not None:
            answer["person"] = resolved
        return answer

    @server.tool(annotations=READ)
    async def list_decisions(
        ctx: Context,
        group: GroupArg = None,
        text: Annotated[
            str | None, Field(description="Words in the decision or its condition")
        ] = None,
        year: Annotated[
            int | None, Field(ge=1900, le=9999, description="Year of the meeting")
        ] = None,
        rubric: Annotated[
            str | None, Field(description="Name of the rubric of the item, e.g. `Finanzen`")
        ] = None,
        amount_min: Annotated[Decimal | None, Field(description="Smallest amount in euros")] = None,
        amount_max: Annotated[Decimal | None, Field(description="Largest amount in euros")] = None,
        meeting_id: Annotated[uuid.UUID | None, Field(description="Only this meeting")] = None,
        numbered: Annotated[
            bool, Field(description="Only decisions of closed minutes, which have a number")
        ] = False,
        limit: LimitArg = DEFAULT_LIMIT,
    ) -> dict[str, Any]:
        """List the decision book of the committee, the newest first: number (`2026-007`), text,
        result, votes, amount, condition, meeting, item and which decision replaces or revokes
        which. Decisions of open minutes have no number yet. Confidential items are never
        delivered to assistants, nor their decisions."""
        params: dict[str, Any] = {
            "q": text,
            "year": year,
            "amount_min": amount_min,
            "amount_max": amount_max,
            "meeting_id": str(meeting_id) if meeting_id else None,
            "numbered": numbered or None,
        }
        if rubric:
            params["rubric_id"] = await rubric_id_for(ctx, group, rubric)
        decisions = await read_all(lambda page: read(ctx, group, "/decisions", page), params)
        listed = [compact_decision(decision) for decision in decisions[:limit]]
        return {"total": len(decisions), "count": len(listed), "decisions": listed}

    @server.tool(annotations=WRITE, description=PLAN_MEETING_DESCRIPTION)
    async def plan_meeting(
        ctx: Context,
        day: Annotated[date, Field(description="Day of the meeting, `YYYY-MM-DD`")],
        group: GroupArg = None,
        template: Annotated[
            str | None,
            Field(
                description="Name or UUID of the template (see the answer of a dry run); left "
                "out, the default template of the group"
            ),
        ] = None,
        title: Annotated[
            str | None, Field(max_length=MAX_NAME, description="Default: title of the template")
        ] = None,
        start_time: Annotated[
            time | None, Field(description="`HH:MM`, on a quarter of an hour; default: template")
        ] = None,
        end_time: Annotated[
            time | None, Field(description="`HH:MM`, on a quarter of an hour; default: template")
        ] = None,
        location: Annotated[
            str | None, Field(max_length=MAX_NAME, description="Default: place of the template")
        ] = None,
        chair: Annotated[
            str | None,
            Field(description="Name, nickname or function of the line-up who chairs; as for tasks"),
        ] = None,
        chair_membership_id: Annotated[
            uuid.UUID | None,
            Field(description="Membership of the chair, after the question for an unclear `chair`"),
        ] = None,
        minutes_by: Annotated[
            str | None, Field(description="Who keeps the minutes; as `chair`")
        ] = None,
        minutes_by_membership_id: Annotated[
            uuid.UUID | None,
            Field(description="Membership of who keeps the minutes, after the question"),
        ] = None,
        topic_ids: Annotated[
            list[uuid.UUID] | None,
            Field(
                max_length=200,
                description="Topics to put on the agenda (ids from the dry run). Left out: every "
                "suggested topic; an empty list: none",
            ),
        ] = None,
        carry_over: Annotated[
            bool, Field(description="Take the open items of the last meeting over")
        ] = True,
        same_day_ok: Annotated[
            bool, Field(description="Plan although a meeting is on that day already")
        ] = False,
        imported: Annotated[
            bool,
            Field(
                description="Taken-over minutes from before Tutti: the day lies in the past, "
                "the sections come from the template, topics and open items of the last "
                "meeting are not taken, nobody is invited. A member closes it in Tutti"
            ),
        ] = False,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Plan a meeting from a template (description: PLAN_MEETING_DESCRIPTION)."""
        errors: list[str] = []
        if imported and day > today():
            errors.append("Eine übernommene Sitzung muss heute oder früher stattgefunden haben.")
        if imported:
            topic_ids, carry_over = [], False
        templates = await read(ctx, group, "/templates")
        chosen = None
        if template:
            wanted = fold(template)
            matches = [
                entry
                for entry in templates
                if entry["id"] == template.strip().lower() or fold(entry["name"]) == wanted
            ] or [entry for entry in templates if wanted in fold(entry["name"])]
            if len(matches) != 1:
                names = ", ".join(entry["name"] for entry in templates) or "keine Vorlagen"
                raise ToolError(
                    f'Vorlage "{template}" ist nicht eindeutig oder unbekannt. Vorlagen: {names}'
                )
            chosen = matches[0]
        else:
            chosen = next((entry for entry in templates if entry["is_default"]), None)
        people = await line_up(ctx, group)
        # One resolver per field, so the question names the argument that fits it
        chair_people = People(people.members)
        minutes_people = People(people.members)
        chair_person = chair_people.resolve(chair or None, chair_membership_id)
        minutes_person = minutes_people.resolve(minutes_by or None, minutes_by_membership_id)
        question = chair_people.question("chair_membership_id") or minutes_people.question(
            "minutes_by_membership_id"
        )
        if question:
            return question
        body: dict[str, Any] = {
            "day": day,
            "title": title,
            "template_id": chosen["id"] if chosen else None,
            "start_time": start_time,
            "end_time": end_time,
            "location": location,
            "chair_membership_id": chair_person["membership_id"] if chair_person else None,
            "chair_name": (chair_person["name"] or None)
            if chair_person and not chair_person["membership_id"]
            else None,
            "minutes_by_membership_id": minutes_person["membership_id"] if minutes_person else None,
            "minutes_by_name": (minutes_person["name"] or None)
            if minutes_person and not minutes_person["membership_id"]
            else None,
            "imported": imported,
        }
        try:
            checked = CommitteeMeetingInput.model_validate(body)
            check_times(checked.starts_at, checked.ends_at)
        except ValidationError as error:
            errors.append(f"Ungültige Angaben: {error}")
        except CommitteeError as error:
            errors.append(str(error))
        if imported and not title:
            errors.append("Bei imported den Titel aus dem Protokoll angeben (title).")
        if chosen is None and not title:
            errors.append("Es gibt keine Standardvorlage: bitte template oder title angeben.")
        meetings = await read_all(lambda page: read(ctx, group, "/meetings", page))
        same_day = [
            entry
            for entry in meetings
            if entry["day"] == day.isoformat() and entry["status"] != "cancelled"
        ]
        if same_day and not same_day_ok:
            errors.append(
                f"Am {day.isoformat()} gibt es schon die Sitzung „{same_day[0]['title']}“. "
                "Mit same_day_ok=true trotzdem planen."
            )
        if errors:
            return {"dry_run": dry_run, "written": False, "errors": errors}
        earlier = sorted(
            (
                entry
                for entry in meetings
                if entry["day"] < day.isoformat() and entry["status"] != "cancelled"
            ),
            key=lambda entry: entry["day"],
        )
        last = earlier[-1] if earlier else None
        candidates = []
        for status in () if imported else ("requested", "deferred"):
            candidates.extend(
                await read_all(lambda page: read(ctx, group, "/topics", page), {"status": status})
            )
        suggested = suggested_topics(candidates, day)
        if topic_ids is None:
            topics = suggested
        else:
            by_id = {topic["id"]: topic for topic in suggested}
            others = {topic["id"]: {**topic, "reason": "chosen"} for topic in candidates}
            unknown = [str(each) for each in topic_ids if str(each) not in others]
            if unknown:
                raise ToolError(
                    "Diese Themen sind nicht eingereicht oder schon verplant: " + ", ".join(unknown)
                )
            topics = [by_id.get(str(each)) or others[str(each)] for each in topic_ids]
        taken_topics = {topic["id"] for topic in topics}
        carried: list[dict[str, Any]] = []
        open_tasks_before: list[dict[str, Any]] = []
        if last is not None and not imported:
            before = await read(ctx, group, f"/meetings/{last['id']}")
            if carry_over:
                carried = [
                    item
                    for item in flat_items(before)
                    if item["outcome"] == "open" and item["topic_id"] not in taken_topics
                ]
            open_tasks_before = await open_tasks(ctx, group, {"meeting_id": last["id"]})
        plan = {
            "template": chosen["name"] if chosen else None,
            "sections": [entry["rubric_name"] for entry in chosen["sections"]] if chosen else [],
            "day": day.isoformat(),
            "title": title or (chosen["title"] if chosen else None),
            "start_time": f"{start_time:%H:%M}" if start_time else (chosen or {}).get("start_time"),
            "location": location or (chosen or {}).get("location"),
            "chair": chair_person["name"] if chair_person else None,
            "minutes_by": minutes_person["name"] if minutes_person else None,
            "imported": imported or None,
            "hint": PAST_DAY_HINT if not imported and day < today() else None,
            "last_meeting": (
                {"id": last["id"], "title": last["title"], "day": last["day"]}
                if last and not imported
                else None
            ),
            "topics": [compact_topic(topic) for topic in topics],
            "carried_over": [
                dropped_empty(
                    {"title": item["title"], "section": item["section"], "from_item": item["id"]}
                )
                for item in carried
            ],
            "open_tasks_of_last_meeting": [
                compact_task(task, with_meeting=False) for task in open_tasks_before
            ],
        }
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                **dropped_empty(plan),
                "note": "Nichts geschrieben. Zum Anlegen noch einmal mit dry_run=false aufrufen. "
                + (IMPORT_NOTE if imported else PLAN_MEETING_NOTE),
            }
        created = await send(
            ctx, group, "POST", "/meetings", checked.model_dump(mode="json", by_alias=True)
        )
        meeting_id = created["id"]
        failed: list[dict[str, str]] = []
        if topics:
            try:
                await send(
                    ctx,
                    group,
                    "POST",
                    f"/meetings/{meeting_id}/topics",
                    {"topic_ids": [topic["id"] for topic in topics]},
                )
            except ToolError as error:
                failed.append({"step": "topics", "error": str(error)})
        if carry_over and last is not None and not imported:
            try:
                open_items = await read(ctx, group, f"/meetings/{meeting_id}/carry-over")
                if open_items:
                    await send(
                        ctx,
                        group,
                        "POST",
                        f"/meetings/{meeting_id}/carry-over",
                        {"item_ids": [item["id"] for item in open_items]},
                    )
            except ToolError as error:
                failed.append({"step": "carry_over", "error": str(error)})
        planned = await read(ctx, group, f"/meetings/{meeting_id}")
        return {
            "dry_run": False,
            "written": True,
            "meeting": meeting_view(planned, [], []),
            "open_tasks_of_last_meeting": plan["open_tasks_of_last_meeting"],
            "failed": failed,
            "note": IMPORT_NOTE
            if imported
            else "Die Sitzung ist geplant. Die Einladung an den Ausschuss sendet ein Mitglied "
            "in Tutti, das geht nicht über den Assistenten. " + PLAN_MEETING_NOTE,
        }

    @server.tool(annotations=WRITE, description=WRITE_MINUTES_DESCRIPTION)
    async def write_minutes(
        ctx: Context,
        meeting_id: MeetingIdArg,
        results: Annotated[
            list[ResultDraft] | None,
            Field(max_length=MAX_ENTRIES, description="Results of agenda items"),
        ] = None,
        decisions: Annotated[
            list[DecisionDraft] | None,
            Field(max_length=MAX_ENTRIES, description="Decisions at agenda items"),
        ] = None,
        tasks: Annotated[
            list[MinutesTaskDraft] | None,
            Field(max_length=MAX_ENTRIES, description="Tasks out of agenda items"),
        ] = None,
        group: GroupArg = None,
        overwrite: Annotated[
            bool, Field(description="Replace every result that is there (else per entry)")
        ] = False,
        new_items: Annotated[
            list[NewItemDraft] | None,
            Field(
                max_length=MAX_ENTRIES,
                description="Agenda items to create first, only in taken-over minutes "
                "(`imported`); results, decisions and tasks then name them by their exact title",
            ),
        ] = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Enter results, decisions and tasks (description: WRITE_MINUTES_DESCRIPTION)."""
        results, decisions, tasks = results or [], decisions or [], tasks or []
        new_items = new_items or []
        if not (results or decisions or tasks or new_items):
            raise ToolError("Nichts zu schreiben: results, decisions oder tasks angeben.")
        meeting = await writable_meeting(ctx, group, meeting_id)
        is_import = bool(meeting.get("imported"))
        if new_items and not is_import:
            raise ToolError(
                "Neue Punkte legt der Assistent nur in übernommenen Sitzungen an (imported). "
                "In einer geplanten Sitzung kommen sie über Themen oder ein Mitglied in Tutti."
            )
        items = flat_items(meeting)
        items_plan: list[dict[str, Any]] = []
        item_errors: list[dict[str, Any]] = []
        skipped: list[dict[str, Any]] = []
        for draft in new_items:
            section = next(
                (
                    entry
                    for entry in meeting["sections"]
                    if fold(entry["name"]) == fold(draft.section)
                ),
                None,
            )
            if section is None:
                names = ", ".join(entry["name"] for entry in meeting["sections"]) or "keine"
                item_errors.append(
                    {
                        "kind": "item",
                        "entry": draft.title,
                        "error": f'Rubrik "{draft.section}" gibt es in dieser Sitzung nicht. '
                        f"Rubriken: {names}",
                    }
                )
                continue
            if any(
                fold(each["title"]) == fold(draft.title) and each["section"] == section["name"]
                for each in items
            ):
                skipped.append(
                    {
                        "kind": "item",
                        "entry": draft.title,
                        "reason": "Diesen Punkt gibt es in der Rubrik schon.",
                    }
                )
                continue
            virtual = {
                "id": str(uuid.uuid4()),  # placeholder until the item is created
                "number": None,
                "title": draft.title,
                "section": section["name"],
                "section_id": section["id"],
                "preparation": draft.preparation,
                "result": None,
                "outcome": "open",
                "version": None,
                "new": True,
            }
            items.append(virtual)
            items_plan.append(virtual)
        known_decisions = await read_all(
            lambda page: read(ctx, group, "/decisions", page), {"meeting_id": str(meeting_id)}
        )
        known_tasks = await read_all(
            lambda page: read(ctx, group, "/tasks", page), {"meeting_id": str(meeting_id)}
        )
        people = await line_up(ctx, group)
        errors: list[dict[str, Any]] = list(item_errors)
        results_plan: list[dict[str, Any]] = []
        decisions_plan: list[dict[str, Any]] = []
        tasks_plan: list[dict[str, Any]] = []

        def locate(kind: str, reference: str, label: str) -> dict[str, Any] | None:
            """Finds the item of an entry or notes the error.

            :param kind: ``result``, ``decision`` or ``task``.
            :param reference: Number or UUID as given.
            :param label: Text of the entry for the message.
            :return: The item, ``None`` when there is none (the error is noted).
            """
            item = find_item(items, reference)
            if item is None:
                errors.append(
                    {
                        "kind": kind,
                        "entry": label,
                        "error": f'Punkt "{reference}" gibt es in dieser Sitzung nicht. '
                        f"Punkte: {agenda_hint(items)}",
                    }
                )
            return item

        seen_results: set[str] = set()
        for draft in results:
            item = locate("result", draft.item, clip(draft.result, 60) or "")
            if item is None:
                continue
            if item["id"] in seen_results:
                errors.append(
                    {
                        "kind": "result",
                        "entry": f"Punkt {item['number']}",
                        "error": "Der Punkt kommt mehrfach in results vor.",
                    }
                )
                continue
            seen_results.add(item["id"])
            entry = {
                "item": item["number"] or item["title"],
                "item_id": item["id"],
                "title": item["title"],
                "result": draft.result,
                "outcome": draft.outcome,
            }
            current = (item["result"] or "").strip()
            replaces_result = not current or draft.overwrite or overwrite
            same_result = bool(current) and fold(current) == fold(draft.result)
            # The outcome is a state of its own (open, done, deferred), apart from the text of
            # the result. A result that is protected (or identical) does not hold back an outcome
            # that moves an open item on; one that was set already is not changed without overwrite.
            outcome_moves = draft.outcome not in (None, item["outcome"])
            outcome_only = (
                outcome_moves and item["outcome"] == "open" and (same_result or not replaces_result)
            )
            if outcome_only:
                results_plan.append({**entry, "result": None, "outcome_only": True})
                results_plan[-1]["version"] = item["version"]
            elif same_result and not outcome_moves:
                skipped.append(
                    {**entry, "kind": "result", "reason": "Genau dieses Ergebnis steht schon da."}
                )
            elif not replaces_result:
                reason = "Der Punkt hat schon ein Ergebnis. Mit overwrite=true ersetzen."
                if outcome_moves:
                    reason = (
                        f"Der Punkt hat schon ein Ergebnis und den Stand {item['outcome']}, "
                        "beides bleibt: auch das angegebene outcome wurde nicht gesetzt. "
                        "Mit overwrite=true ersetzen."
                    )
                skipped.append(
                    {**entry, "kind": "result", "reason": reason, "current": clip(current)}
                )
            else:
                results_plan.append(
                    {**entry, "replaces": clip(current)} if current else dict(entry)
                )
                results_plan[-1]["version"] = item["version"]
        taken_decisions = {(entry["item_id"], fold(entry["text"])) for entry in known_decisions}
        for draft in decisions:
            item = locate("decision", draft.item, clip(draft.text, 60) or "")
            if item is None:
                continue
            body = draft.model_dump(mode="json", by_alias=True, exclude={"item"})
            try:
                CommitteeDecisionInput.model_validate(body)
            except ValidationError as error:
                errors.append({"kind": "decision", "entry": draft.text, "error": str(error)})
                continue
            key = (item["id"], fold(draft.text))
            entry = {"item": item["number"] or item["title"], "item_id": item["id"], **body}
            if key in taken_decisions:
                skipped.append(
                    {**entry, "kind": "decision", "reason": "Dieser Beschluss steht schon da."}
                )
                continue
            taken_decisions.add(key)
            decisions_plan.append(entry)
        taken_tasks = {(entry["item_id"], fold(entry["title"])) for entry in known_tasks}
        for draft in tasks:
            item = locate("task", draft.item, draft.title)
            if item is None:
                continue
            try:
                assignees, labels = assignee_bodies(people, draft.people, draft.membership_ids)
                body = {
                    "item_id": item["id"],
                    "title": draft.title,
                    "note": draft.note,
                    "due_on": draft.due_on.isoformat() if draft.due_on else None,
                    "assignees": assignees,
                }
                CommitteeTaskInput.model_validate(body)
            except (ToolError, ValidationError) as error:
                errors.append({"kind": "task", "entry": draft.title, "error": str(error)})
                continue
            key = (item["id"], fold(draft.title))
            entry = {"item": item["number"] or item["title"], **body}
            if key in taken_tasks:
                skipped.append({**entry, "kind": "task", "reason": "Diese Aufgabe steht schon da."})
                continue
            taken_tasks.add(key)
            tasks_plan.append({**entry, "people": labels})
        question = people.question("membership_ids")
        if question:
            return question
        header = {
            "meeting": {
                "id": meeting["id"],
                "title": meeting["title"],
                "day": meeting["day"],
                "status": meeting["status"],
            }
        }
        if errors:
            return {
                "dry_run": dry_run,
                "written": False,
                **header,
                "errors": errors,
                "note": "Nichts geschrieben. Bitte die genannten Einträge korrigieren.",
            }
        summary = {
            **({"items": len(items_plan)} if new_items else {}),
            "results": len(results_plan),
            "results_replaced": sum(1 for entry in results_plan if "replaces" in entry),
            "decisions": len(decisions_plan),
            "tasks": len(tasks_plan),
            "skipped": len(skipped),
        }
        if dry_run:
            return {
                "dry_run": True,
                "written": False,
                **header,
                "summary": summary,
                "items": [
                    {"section": entry["section"], "title": entry["title"]} for entry in items_plan
                ],
                "results": [
                    dropped_empty(without(entry, "item_id", "version")) for entry in results_plan
                ],
                "decisions": [without(entry, "item_id") for entry in decisions_plan],
                "tasks": [without(entry, "item_id") for entry in tasks_plan],
                "skipped": [without(entry, "item_id", "version") for entry in skipped],
                "note": "Nichts geschrieben. Zum Eintragen noch einmal mit dry_run=false "
                "aufrufen. "
                + (IMPORT_NOTE if is_import else "Abschließen kann nur ein Mitglied in Tutti."),
            }
        failed: list[dict[str, Any]] = []
        written: dict[str, list[Any]] = {"items": [], "results": [], "decisions": [], "tasks": []}

        async def attempt(kind: str, label: str, method: str, tail: str, body: Any) -> Any:
            """Writes one entry; a refusal is noted instead of stopping the others.

            :param kind: ``result``, ``decision`` or ``task``.
            :param label: Text of the entry for the message.
            :param method: HTTP method.
            :param tail: Path below ``/committee``.
            :param body: JSON body.
            :return: The answer of the API, ``None`` when it refused.
            """
            try:
                return await send(ctx, group, method, tail, body)
            except ToolError as error:
                failed.append(
                    {
                        "kind": kind,
                        "entry": label,
                        "error": str(error),
                        "conflict": str(error).startswith(CONFLICT) or None,
                    }
                )
                return None

        created_items: dict[str, dict[str, Any]] = {}
        virtual_ids = {virtual["id"] for virtual in items_plan}
        for virtual in items_plan:
            made = await attempt(
                "item",
                virtual["title"],
                "POST",
                f"/meetings/{meeting_id}/items",
                {
                    "section_id": virtual["section_id"],
                    "title": virtual["title"],
                    "preparation": virtual["preparation"],
                },
            )
            if made is not None:
                created_items[virtual["id"]] = made
                written["items"].append({"section": virtual["section"], "title": made["title"]})
        # Entries at an item that could not be created are not written
        for plan in (results_plan, decisions_plan, tasks_plan):
            for entry in list(plan):
                reference = entry["item_id"]
                if reference not in virtual_ids:
                    continue
                made = created_items.get(reference)
                if made is None:
                    plan.remove(entry)
                    continue
                entry["item_id"], entry["item"] = made["id"], made["number"]
                entry["version"] = made["version"]
        for entry in results_plan:
            patch = {"version": entry["version"]}
            if not entry.get("outcome_only"):
                patch["result"] = entry["result"]
            if entry["outcome"]:
                patch["outcome"] = entry["outcome"]
            done = await attempt(
                "result", f"Punkt {entry['item']}", "PATCH", f"/items/{entry['item_id']}", patch
            )
            if done is not None:
                written["results"].append({"item": entry["item"], "title": entry["title"]})
        for entry in decisions_plan:
            body = without(entry, "item", "item_id", "version")
            done = await attempt(
                "decision",
                clip(entry["text"], 60) or "",
                "POST",
                f"/items/{entry['item_id']}/decisions",
                body,
            )
            if done is not None:
                written["decisions"].append(compact_decision(done, with_meeting=False))
        for entry in tasks_plan:
            body = without(entry, "item", "people", "version")
            done = await attempt("task", entry["title"], "POST", "/tasks", body)
            if done is not None:
                written["tasks"].append(compact_task(done))
        return {
            "dry_run": False,
            "written": any(written.values()),
            **header,
            **written,
            "skipped": [without(entry, "item_id", "version") for entry in skipped],
            "failed": [dropped_empty(entry) for entry in failed],
            "note": IMPORT_NOTE
            if is_import
            else "Das Protokoll ist nicht abgeschlossen. Abschließen und Senden an den "
            "Ausschuss macht ein Mitglied in Tutti.",
        }

    @server.tool(annotations=WRITE)
    async def add_topic(
        ctx: Context,
        title: Annotated[str, Field(min_length=1, max_length=MAX_NAME, description="The topic")],
        group: GroupArg = None,
        description: Annotated[
            str | None, Field(max_length=MAX_TEXT, description="Markdown, what it is about")
        ] = None,
        rubric: Annotated[
            str | None, Field(description="Name of the rubric, e.g. `Finanzen`")
        ] = None,
        wanted_for: Annotated[
            date | None, Field(description="Day or month (any day of it) it should be discussed")
        ] = None,
        confidential: Annotated[
            bool,
            Field(description="Not possible through an assistant: Tutti answers 403"),
        ] = False,
    ) -> dict[str, Any]:
        """Submit a topic for a future meeting of the committee; it is written at once and waits
        in the topic store until somebody puts it on an agenda (plan_meeting does). The member
        who signed in is noted as the submitter. A confidential topic cannot be submitted through
        an assistant; the member does that in Tutti."""
        body = CommitteeTopicInput.model_validate(
            {
                "title": title,
                "description": description,
                "rubric_id": await rubric_id_for(ctx, group, rubric) if rubric else None,
                "wanted_for": wanted_for,
                "confidential": confidential,
            }
        ).model_dump(mode="json", by_alias=True)
        try:
            topic = await send(ctx, group, "POST", "/topics", body)
        except ToolError as error:
            if confidential and str(error).startswith("Tutti antwortet 403"):
                raise ToolError(
                    "Tutti antwortet 403: Vertrauliche Themen kann ein Assistent nicht "
                    "einreichen. Bitte direkt in Tutti eintragen."
                ) from error
            raise
        return {"written": True, "topic": compact_topic(topic)}

    @server.tool(annotations=WRITE)
    async def update_committee_task(
        ctx: Context,
        task_id: Annotated[
            uuid.UUID, Field(description="UUID of the task (see list_committee_tasks)")
        ],
        group: GroupArg = None,
        status: Annotated[
            Literal["open", "in_progress", "done", "dropped"] | None,
            Field(description="New status; `done` ticks the task off"),
        ] = None,
        people: Annotated[
            list[str] | None,
            Field(
                description="Replaces the people: names, nicknames or functions of the line-up, "
                "a trailing `?` for not settled; an empty list removes everyone. Several "
                "matches return a question"
            ),
        ] = None,
        membership_ids: Annotated[
            list[uuid.UUID] | None,
            Field(description="Replaces the people by memberships (after a question)"),
        ] = None,
        due_on: Annotated[date | None, Field(description="New due day")] = None,
        clear_due_on: Annotated[bool, Field(description="Remove the due day")] = False,
    ) -> dict[str, Any]:
        """Change a task of the committee: status, people or due day. Written at once, also for
        tasks of closed minutes; the minutes themselves stay as they are. Fields left out stay
        as they are."""
        body: dict[str, Any] = {}
        if status is not None:
            body["status"] = status
        if due_on is not None and clear_due_on:
            raise ToolError("due_on und clear_due_on schließen sich aus.")
        if due_on is not None:
            body["due_on"] = due_on.isoformat()
        if clear_due_on:
            body["due_on"] = None
        if people is not None or membership_ids is not None:
            resolver = await line_up(ctx, group)
            assignees, _labels = assignee_bodies(resolver, people or [], membership_ids or [])
            question = resolver.question("membership_ids")
            if question:
                return question
            body["assignees"] = assignees
        if not body:
            raise ToolError("Keine Änderung angegeben: status, people, due_on oder clear_due_on.")
        task = await send(
            ctx,
            group,
            "PATCH",
            f"/tasks/{task_id}",
            body,
            missing="Tutti antwortet 404: Diese Aufgabe gibt es in dieser Gruppe nicht "
            "(oder der Ausschuss ist nicht eingeschaltet).",
        )
        return {"written": True, "task": compact_task(task)}
