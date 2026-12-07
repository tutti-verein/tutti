# SPDX-License-Identifier: AGPL-3.0-or-later
"""Kinds of objects the planning records in the history (#442): projects, tasks and the
requests of helpers (#542).

The events are written by ``service.py`` with every change; this file only names them for the
history pages and the API. Reading and correcting both need the permission to write the
planning (#443): the history names free-text helpers and is a tool of the organisers.
"""

from tutti.history.kinds import HistoryKind
from tutti.i18n import _l
from tutti.modules.organisation.access import HELPERS, WRITE
from tutti.modules.organisation.helpers import REQUEST_EVENTS, REQUEST_FIELDS, REQUEST_KIND
from tutti.modules.organisation.service import (
    PROJECT_EVENTS,
    PROJECT_FIELDS,
    PROJECT_KIND,
    TASK_EVENTS,
    TASK_FIELDS,
    TASK_KIND,
)

PROJECT_HISTORY_KIND = HistoryKind(
    PROJECT_KIND,
    _l("Projekt"),
    read_permission=WRITE,
    write_permission=WRITE,
    events=PROJECT_EVENTS,
    fields=PROJECT_FIELDS,
)
TASK_HISTORY_KIND = HistoryKind(
    TASK_KIND,
    _l("Aufgabe"),
    read_permission=WRITE,
    write_permission=WRITE,
    events=TASK_EVENTS,
    fields=TASK_FIELDS,
)
# Requests of helpers (#542): who changed an answer when. Reading and correcting need the right
# for the card index, the history holds no names but belongs to it
REQUEST_HISTORY_KIND = HistoryKind(
    REQUEST_KIND,
    _l("Helfer-Anfrage"),
    read_permission=HELPERS,
    write_permission=HELPERS,
    events=REQUEST_EVENTS,
    fields=REQUEST_FIELDS,
)
