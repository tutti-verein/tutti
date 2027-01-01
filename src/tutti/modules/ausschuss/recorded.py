# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings, letter templates, birthdays and documents of the committee in the change log.

What has no history of its own page stands only in the change log of the group (#1458). The events
are written while the rows are flushed, see ``history/recorded.py``.
"""

from tutti.history.recorded import Recorded, recorded_kind
from tutti.i18n import _l
from tutti.models import (
    CommitteeBirthday,
    CommitteeDocument,
    CommitteeLetterTemplate,
    CommitteeSettings,
)
from tutti.modules.ausschuss.access import CONFIDENTIAL, READ, TEMPLATES
from tutti.modules.ausschuss.history import MEETING_KIND

SETUP_KIND = "ausschuss.setup"
BIRTHDAY_KIND = "ausschuss.birthday"
DOCUMENT_KIND = "ausschuss.document"

SETUP_TABLES = (
    Recorded(
        CommitteeSettings,
        SETUP_KIND,
        "settings",
        _l("Einstellungen"),
        {
            "next_assembly_on": _l("Nächste Mitgliederversammlung"),
            "hint_many_offices": _l("Hinweise zu Ämtern"),
            "hint_chair_staffing": _l("Hinweise zu Ämtern"),
            "hint_auditor_in_committee": _l("Hinweise zu Ämtern"),
            "sign_without_drawing": _l("Unterschriften"),
            "sign_on_device": _l("Unterschriften"),
            "reminders_enabled": _l("Erinnerungen verschicken"),
            "reminder_days_before": _l("Tage vor der Sitzung"),
            "reminder_hour": _l("Uhrzeit"),
            "letter_sender": _l("Absender"),
            "letter_footer": _l("Fußzeile"),
        },
        path="/committee/offices",
        quiet=frozenset(
            {
                "hint_many_offices",
                "hint_chair_staffing",
                "hint_auditor_in_committee",
                "sign_without_drawing",
                "sign_on_device",
                "letter_sender",
                "letter_footer",
            }
        ),
        only_updates=True,
    ),
    Recorded(
        CommitteeLetterTemplate,
        SETUP_KIND,
        "letter_template",
        _l("Briefvorlage"),
        {
            "name": _l("Name der Vorlage"),
            "subject": _l("Betreff"),
            "salutation": _l("Anrede"),
            "body": _l("Text"),
            "closing": _l("Grußformel"),
        },
        name="name",
        path="/committee/letter-templates",
        quiet=frozenset({"salutation", "body", "closing"}),
    ),
)
BIRTHDAY_TABLE = Recorded(
    CommitteeBirthday,
    BIRTHDAY_KIND,
    "birthday",
    _l("Geburtstag"),
    {
        "name": _l("Name"),
        "day": _l("Tag"),
        "age": _l("Alter"),
        "member_kind": _l("Art der Mitgliedschaft"),
        "gift_amount": _l("Betrag"),
        "serenade": _l("Ständchen"),
        "visitors": _l("Wer geht hin"),
        "done": _l("Erledigt"),
    },
    name="name",
    path="/committee/birthdays",
    personal=True,
)
# Some belong to confidential items; which ones may change, so the log shows none without the right
DOCUMENT_TABLE = Recorded(
    CommitteeDocument,
    DOCUMENT_KIND,
    "document",
    _l("Dokument"),
    {
        "title": _l("Titel"),
        "url": _l("Link"),
        "confidential": _l("Vertraulich"),
        "item_id": _l("Gehört zu"),
    },
    name="title",
    path="/committee/meetings/{meeting_id}",
    keeps={"meeting_id": MEETING_KIND},
)
RECORDED = (*SETUP_TABLES, BIRTHDAY_TABLE, DOCUMENT_TABLE)
RECORDED_KINDS = (
    recorded_kind(DOCUMENT_KIND, _l("Dokument"), CONFIDENTIAL, (DOCUMENT_TABLE,)),
    recorded_kind(BIRTHDAY_KIND, _l("Geburtstag"), READ, (BIRTHDAY_TABLE,)),
    recorded_kind(SETUP_KIND, _l("Einrichtung"), TEMPLATES, SETUP_TABLES),
)
