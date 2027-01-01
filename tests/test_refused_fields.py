# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests that a refused entry names its field in ``detail.errors`` (#1260, #1271).

An app shows a message at its input only when the answer names it. Two tests read the source and
find a refusal without a field by themselves, so a new rule cannot forget it: one the services
listed in ``CHECKED`` (a further one joins by its line there), one every API route of the packages
in ``ROUTES`` and of the core. What is about no single field stands with its reason in
``NO_FIELD``. The others send wrong entries to the API of the card index and compare the path of
the field; those of the music and of the loans are in ``test_refused_fields_music.py``, those of
the inventory in ``test_refused_fields_stock.py``, those of the planning of events in
``test_refused_fields_planning.py``, those of the other parts of the card index in
``test_refused_fields_register.py``, those of the committee in ``test_refused_fields_committee.py``,
those of the bookkeeping in ``test_refused_fields_accounting.py`` and those of the core in
``test_refused_fields_core.py``. All people are invented. ``named`` also compares each field
with the description of the request, as the source does not tell what a request calls it.
"""

# ruff: noqa: F811
import ast
import inspect
import pkgutil
from collections.abc import Iterator
from datetime import timedelta
from importlib import import_module
from operator import attrgetter
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest
from sqlalchemy import select

from tests.test_mcp_server import models, operation
from tests.test_register_people_api import PEOPLE, Env, env  # noqa: F401
from tutti import (
    api,
    attachment_files,
    conditions,
    loans,
    overview_prefs,
    parts,
    preferences,
    value_lists,
    web_links,
)
from tutti.admin import reference
from tutti.calendar_feed import service as calendar_feed
from tutti.clock import today
from tutti.error_codes import CONFLICT_CODES
from tutti.groups import account_import, accounts, creation, membership, module_order, role_admin
from tutti.groups import service as groups
from tutti.groups import settings as group_settings
from tutti.loans import many, service, slip, terms
from tutti.models import FieldKind, RegisterContact, RegisterPerson, ValueKind
from tutti.modules import (
    ausschuss,
    buchhaltung,
    importer,
    inventar,
    leading,
    mitglieder,
    noten,
    organisation,
)
from tutti.modules.importer import confirm
from tutti.modules.mitglieder import fields
from tutti.modules.noten.catalog import comments as score_comments
from tutti.modules.noten.catalog import saving as score_saving
from tutti.modules.noten.catalog import service as catalog
from tutti.modules.noten.forscore_sync import service as sync
from tutti.modules.noten.forscore_sync import source as sync_source
from tutti.modules.noten.scores import lineup
from tutti.modules.noten.scores import service as scores
from tutti.modules.noten.setlists import recordings, templates, types
from tutti.modules.noten.setlists import saving as setlist_saving
from tutti.modules.noten.setlists import service as setlists
from tutti.modules.noten.stock_import import service as stock_import
from tutti.quotas import profiles


def error_class(module: ModuleType, error: str) -> type[Exception] | None:
    """Looks up an error a module raises, as ``Error`` or as ``service.Error``.

    :param module: The module.
    :param error: Name of the class.
    :return: The class, ``None`` when the module does not use it.
    """
    if (found := getattr(module, error, None)) is not None:
        return found
    if f".{error}(" not in inspect.getsource(module):
        return None
    imported = [each for each in vars(module).values() if isinstance(each, ModuleType)]
    return next((getattr(each, error) for each in imported if hasattr(each, error)), None)


def modules_with(package: ModuleType, error: str) -> tuple[tuple[ModuleType, str], ...]:
    """Collects the modules of a package that use an error, for ``CHECKED``.

    The pages read forms, whose fields have names of their own, and ``…transfer`` the file of an
    account export: neither has a request of the API whose field could be named.

    :param package: The package of a module of the app.
    :param error: Name of the error class.
    :return: The modules with the name of the class.
    """
    found = [
        import_module(each.name)
        for each in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")
    ]
    return tuple(
        (module, error)
        for module in found
        if error_class(module, error) and not module.__name__.endswith(("routes", "transfer"))
    )


# Service and the error it raises for a wrong entry; the kinds of that error count as well
CHECKED = (
    (service, "LoanError"),
    (many, "LoanError"),
    (slip, "LoanError"),
    (terms, "TermsError"),
    (catalog, "DurationTooLongError"),
    (score_saving, "TitleMissingError"),
    (score_saving, "ArchiveNumberTakenError"),
    (score_comments, "EmptyCommentError"),
    (reference, "ReferencePieceError"),
    (scores, "DuplicateFileError"),
    (lineup, "LineupError"),
    (setlists, "InvalidEntryError"),
    (setlists, "KindChangeError"),
    (setlists, "SetlistDayError"),
    (types, "SetlistTypeError"),
    (templates, "TemplateError"),
    (setlist_saving, "SetlistTypeError"),
    (setlist_saving, "TemplateError"),
    (recordings, "RecordingError"),
    (stock_import, "ImportFileError"),
    (sync_source, "SyncFileError"),
    (sync, "SyncFileError"),
    (confirm, "ConfirmError"),
    *modules_with(inventar, "InventoryError"),
    *modules_with(inventar, "AttachmentFileError"),
    *modules_with(organisation, "PlanningError"),
    *modules_with(organisation, "AttachmentFileError"),
    *modules_with(ausschuss, "CommitteeError"),
    *modules_with(ausschuss, "AttachmentFileError"),
    *modules_with(buchhaltung, "AccountingError"),
    *modules_with(buchhaltung, "AttachmentFileError"),
    *(
        pair
        for error in (
            "RegisterPersonError",
            "RegisterFieldError",
            "RegisterValueError",
            "RegisterHonourError",
            "RegisterQualificationError",
            "RegisterFeeError",
            "RelationError",
            "UserLinkError",
            "ElsewhereError",
            "AttachmentFileError",
            "ImportFileError",
        )
        for pair in modules_with(mitglieder, error)
    ),
    # The core
    (group_settings, "GroupSettingsError"),
    (module_order, "ModuleOrderError"),
    (creation, "GroupCreateError"),
    (groups, "SlugError"),
    (role_admin, "RoleError"),
    (membership, "MemberAddError"),
    (accounts, "AccountError"),
    (account_import, "AccountImportError"),
    (profiles, "InvalidLimitError"),
    (profiles, "QuotaProfileError"),
    (leading, "LeadingGroupError"),
    (preferences, "InvalidPreferenceError"),
    (overview_prefs, "InvalidOverviewPrefs"),
    (calendar_feed, "CalendarKindError"),
    (value_lists, "ValueListError"),
    (web_links, "InvalidUrlError"),
    (attachment_files, "AttachmentFileError"),
    (parts, "PartError"),
    (conditions, "ConditionError"),
)
# Packages whose API routes are read, every module named ``api`` or ``…_api``
ROUTES = (loans, noten, importer, inventar, mitglieder, organisation, ausschuss, buchhaltung)
# Modules of the core with API routes, or what such routes call, besides those of ``tutti.api``
CORE_ROUTES = (
    "tutti.accounting_sources.api",
    "tutti.admin.instruments",
    "tutti.calendar_feed.api",
    "tutti.demo.routes",
    "tutti.history.api",
    "tutti.labels.api",
    "tutti.links.api",
    "tutti.shops_api",
)

# Why the shared checks of a text name no field: several forms and routes call it differently
NAMED_BY_CALLER = "a validator of the request or the service that calls it names the field"

# Module and message of a refusal that is about no single field of the request, and why
NO_FIELD = {
    ("tutti.loans.service", "WRITE_OFF_DENIED"): "answers 403, the right is missing",
    (
        "tutti.loans.service",
        "Nur Bestände lassen sich als verloren ausbuchen.",
    ): "about the loan in the path",
    (
        "tutti.loans.service",
        "Diese Ausleihe wird nicht in der App bestätigt.",
    ): "about the loan in the path",
    (
        "tutti.loans.service",
        "None if gone else 'quantity'",
    ): "about the object of the loan in the path once it is deleted, else about the units",
    (
        "tutti.modules.noten.setlists.recordings",
        "TOO_MANY",
    ): "about the whole list: at_recordings names it, but a body that is the list has no name",
    (
        "tutti.modules.noten.setlists.recordings",
        "NOT_FOR_FOLDERS",
    ): "about the whole list: at_recordings names it, but a body that is the list has no name",
    (
        "tutti.modules.noten.api",
        "str(gone)",
    ): "about a piece of the original that is copied, the request has no entries",
    (
        "tutti.modules.importer.confirm",
        "Die Gruppe gibt es nicht mehr.",
    ): "about the group in the path",
    (
        "tutti.modules.noten.label_api",
        "Höchstens {max} Etiketten auf einmal.",
    ): "all filters together find too many; a list of ids is limited by its model",
    (
        "tutti.modules.inventar.sets",
        "PartsRefused(refused)",
    ): "the route names the lines of the refused parts",
    (
        "tutti.modules.inventar.sets",
        "Der Gegenstand gehört zu keinem Satz.",
    ): "about the item in the path",
    (
        "tutti.modules.inventar.sharing",
        "Diese Gruppe gibt es in diesem Konto nicht.",
    ): "moving an item to another group has no route yet; _partner has the field for set_grant",
    (
        "tutti.modules.inventar.sharing",
        "Die Kategorie gehört zu einem anderen Bereich.",
    ): "moving an item to another group has no route yet",
    (
        "tutti.modules.inventar.items_api",
        "refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)",
    ): "helper of the routes, an InventoryError names its field in the service",
    (
        "tutti.modules.inventar.label_api",
        "Höchstens {limit} Etiketten auf einmal.",
    ): "all filters together find too many; a list of ids is limited by its model",
    (
        "tutti.modules.organisation.blueprint",
        "Eine Vorlage hat höchstens {max} Einträge und Checklistenpunkte zusammen.",
    ): "about all lists of the template together",
    (
        "tutti.modules.organisation.bring_slip_pdf",
        "Für diese Auswahl gibt es keinen Zettel.",
    ): "all filters together find nothing",
    (
        "tutti.modules.organisation.bring_slip_pdf",
        "So viele Zettel passen nicht in ein PDF",
    ): "all filters together find too many",
    (
        "tutti.modules.organisation.info_sheet_pdf",
        "So viele Zettel passen nicht in ein PDF",
    ): "all filters together find too many",
    (
        "tutti.modules.organisation.cash",
        "Nur Mitglieder der Gruppe bestätigen eine Kassenabrechnung.",
    ): "about who asks",
    ("tutti.modules.organisation.cash", "Die Kasse ist offen."): "about the register in the path",
    (
        "tutti.modules.organisation.contacts",
        "Kontakte lassen sich nur innerhalb der Gruppe übernehmen.",
    ): "about the projects in the path",
    (
        "tutti.modules.organisation.feedback",
        "Ein Projekt hat höchstens {limit} Feedback-Einträge.",
    ): "about the project in the path",
    (
        "tutti.modules.organisation.helper_import",
        "Es gibt nichts zu übernehmen.",
    ): "about the rows of the file and their mapping together",
    (
        "tutti.modules.organisation.helpers",
        "Das Projekt hat kein Vorjahresprojekt.",
    ): "about the project in the path",
    (
        "tutti.modules.organisation.helpers",
        "Diese Person gibt es in der Kartei nicht.",
    ): "about the request in the path, whose person was deleted meanwhile",
    (
        "tutti.modules.organisation.plan_templates",
        "Die Vorlage gibt es nicht mehr.",
    ): "about the template in the path",
    (
        "tutti.modules.organisation.api",
        "refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)",
    ): "helper of the routes, a PlanningError names its field in the service",
    (
        "tutti.modules.organisation.template_api",
        "Bitte entweder anchor oder days angeben.",
    ): "about two fields, one is missing or one too many",
    (
        "tutti.modules.ausschuss.assembly",
        "Das Ergebnis wurde übernommen, der Sitz wurde seitdem gelöscht.",
    ): "about the election in the path",
    (
        "tutti.modules.ausschuss.assembly",
        "CommitteeError(problem)",
    ): "about the election in the path, which cannot be taken over yet",
    (
        "tutti.modules.ausschuss.assembly",
        "Dieser Beschluss ist keine Satzungsänderung.",
    ): "about the decision in the path",
    (
        "tutti.modules.ausschuss.assembly",
        "Dieser Entwurf wurde nicht gefunden.",
    ): "about the draft of the decision in the path",
    (
        "tutti.modules.ausschuss.assembly",
        "Eine Satzungsänderung braucht mindestens eine 2/3-Mehrheit.",
    ): "about the decision in the path",
    (
        "tutti.modules.ausschuss.assembly",
        "Die Stimmen erreichen die nötige Mehrheit nicht.",
    ): "about the decision in the path",
    (
        "tutti.modules.ausschuss.meetings",
        "Zu dieser Sitzung gibt es keine Vorlage mehr.",
    ): "about the meeting in the path, only the web takes the rules of the template over",
    (
        "tutti.modules.ausschuss.letter_setup",
        "Mehr als {limit} Einträge gehen nicht.",
    ): "the list of the group is full, nothing is wrong with the new entry",
    ("tutti.modules.ausschuss.documents_api", "MailOff()"): "answers 409, no mail is set up",
    ("tutti.modules.ausschuss.send", "MailOff()"): "answers 409, no mail is set up",
    ("tutti.modules.ausschuss.send", "SendFailed("): "answers 502, no mail went out",
    (
        "tutti.modules.ausschuss.documents_api",
        "Bitte genau eines von Datei und Link angeben.",
    ): "about two fields, one is missing or one too many",
    (
        "tutti.modules.ausschuss.signing",
        "SignatureForbidden(",
    ): "answers 403, somebody else has to sign",
    (
        "tutti.modules.ausschuss.api",
        "refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)",
    ): "helper of the routes, a CommitteeError names its field in the service",
    (
        "tutti.modules.ausschuss.assembly_api",
        "Das gibt es nur bei einer Mitgliederversammlung.",
    ): "about the meeting in the path",
    ("tutti.modules.buchhaltung.bank_csv", "UnknownColumnsError(table)"): "names the file itself",
    (
        "tutti.modules.buchhaltung.cost_centers",
        "Diese Gruppe gehört nicht zum Konto.",
    ): "group and project come from the server, no request holds them",
    (
        "tutti.modules.buchhaltung.documents",
        "Diesen Beleg gibt es nicht.",
    ): "about the receipt of the source in the path",
    (
        "tutti.modules.buchhaltung.proposals",
        "Dieses Sachkonto gibt es nicht.",
    ): "another module proposes the line, no request holds it",
    (
        "tutti.modules.buchhaltung.proposals",
        "Diese Kostenstelle gibt es nicht.",
    ): "another module proposes the line, no request holds it",
    (
        "tutti.modules.buchhaltung.proposals",
        "Die Aufteilung ergibt nicht den Betrag.",
    ): "another module proposes the lines, no request holds them",
    (
        "tutti.modules.buchhaltung.proposals",
        "Diesen Beleg gibt es nicht.",
    ): "another module proposes the receipt, no request holds it",
    (
        "tutti.modules.mitglieder.honours_api",
        "refusal(status.HTTP_422_UNPROCESSABLE_CONTENT, error)",
    ): "about the topic made from the honours, the request has only their year",
    # The core
    ("tutti.groups.role_admin", "(RoleProblem.STANDARD_ROLE)"): "about the role in the path",
    ("tutti.groups.role_admin", "(RoleProblem.ROLE_IN_USE)"): "about the role in the path",
    ("tutti.groups.role_admin", "(RoleProblem.REGISTER_LEAVE)"): "about the own membership",
    ("tutti.groups.role_admin", "(RoleProblem.REGISTER_MEMBER)"): "about the member in the path",
    ("tutti.groups.role_admin", "(RoleProblem.LAST_OWNER)"): "about the member in the path",
    ("tutti.web_links", "InvalidUrlError("): NAMED_BY_CALLER,
    ("tutti.parts", "PartError("): NAMED_BY_CALLER,
    ("tutti.conditions", "ConditionError("): NAMED_BY_CALLER,
    (
        "tutti.api.groups",
        "refusal(404 if unknown else 422, error)",
    ): "passes the field of a RoleError on, or none where the role is in the path",
    (
        "tutti.admin.instruments",
        "HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT)",
    ): "only the page can send a wrong direction, the model of the API takes no other",
}
BOOKS = "/api/v1/g/beispiel/accounting"
# Functions that name the field of an error before it becomes the answer
NAMING = frozenset({"at_purchase", "at_recordings"})


def reason_for(module: ModuleType, call: ast.Call) -> tuple[str, str] | None:
    """Looks up why a refusal names no field.

    :param module: The module it stands in.
    :param call: The call that builds the error.
    :return: The key of ``NO_FIELD``, ``None`` when nothing excuses it.
    """
    text = ast.unparse(call)
    return next(
        (key for key in NO_FIELD if key[0] == module.__name__ and key[1] in text),
        None,
    )


def is_conflict(call: ast.Call, parents: dict[ast.AST, ast.AST]) -> bool:
    """Tells whether an error gets the code of a conflict where it is raised.

    :param call: The call that builds the error.
    :param parents: The node around each node of the module.
    :return: ``True`` inside ``coded(…, "conflict")``, which the API answers with 409.
    """
    around = parents.get(call)
    return (
        isinstance(around, ast.Call)
        and ast.unparse(around.func) == "coded"
        and isinstance(around.args[1], ast.Constant)
        and around.args[1].value in CONFLICT_CODES
    )


def parameters(kind: type[Exception]) -> list[str]:
    """Lists what the constructor of an error takes.

    :param kind: The class.
    :return: The names in their order, empty for a class without a constructor of its own.
    """
    try:
        return list(inspect.signature(kind).parameters)
    except ValueError:
        return []


def names_nothing(value: ast.expr | None) -> bool:
    """Tells whether a value given as the field may be none.

    :param value: The value in the source, ``None`` when nothing is given.
    :return: ``True`` for nothing, ``None`` or an empty text, also as one side of a condition.
    """
    if isinstance(value, ast.IfExp):
        return names_nothing(value.body) or names_nothing(value.orelse)
    return value is None or (isinstance(value, ast.Constant) and not value.value)


def maybe_422(status: ast.expr | None) -> bool:
    """Tells whether a status given to an error may be 422.

    :param status: The status in the source, ``None`` when the error takes none.
    :return: ``True`` for ``422``, ``status.HTTP_422_…`` and a status handed on (``error.status``).
    """
    if status is None:
        return True
    text = ast.unparse(status)
    return "422" in text or text.endswith(".status")


def named_in(module: ModuleType, name: ast.expr) -> object:
    """Resolves a name of the source, ``Error`` or ``service.Error``.

    :param module: The module it stands in.
    :param name: The name.
    :return: What it stands for, ``None`` for anything else than names of the module.
    """
    try:
        return attrgetter(ast.unparse(name))(module)
    except AttributeError:
        return None


def raised(module: ModuleType, error: str) -> Iterator[ast.Call]:
    """Finds the refusals of a module that name no field.

    :param module: The module to read.
    :param error: Name of its error class; the classes derived from it count as well.
    :return: Every call that answers 422 or has no status, without a field.
    """
    base = error_class(module, error)
    assert base is not None
    tree = ast.parse(inspect.getsource(module))
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        kind = named_in(module, node.func)
        if not (isinstance(kind, type) and issubclass(kind, base)):
            continue
        if getattr(kind, "field", None) or getattr(kind, "api_code", None) in CONFLICT_CODES:
            continue
        # The arguments by the names of the constructor, however they are passed
        given = dict(zip(parameters(kind), node.args, strict=False))
        given.update({word.arg: word.value for word in node.keywords if word.arg})
        # A default of the constructor does not count, it would name a wrong field unnoticed
        if not names_nothing(given.get("field")):
            continue
        if maybe_422(given.get("status")) and not is_conflict(node, parents):
            yield node


def names_field(module: ModuleType, handler: ast.ExceptHandler | None, given: ast.expr) -> bool:
    """Tells whether the error a route passes to ``refusal`` has a field.

    :param module: The module of the route.
    :param handler: The ``except`` around it.
    :param given: The error as passed.
    :return: ``True`` when the route names the field itself or every caught class takes one.
    """
    if isinstance(given, ast.Call):
        return ast.unparse(given.func) in NAMING
    if handler is None or handler.type is None:
        return False
    assigned: dict[str, list[ast.expr]] = {}
    for node in ast.walk(handler):
        if isinstance(node, ast.Assign):
            assigned.setdefault(ast.unparse(node.targets[0]), []).append(node.value)
    if ast.unparse(given) != handler.name:
        values = assigned.get(ast.unparse(given), [])
        return bool(values) and all(names_field(module, handler, value) for value in values)
    if fields := assigned.get(f"{handler.name}.field"):
        return not any(names_nothing(value) for value in fields)
    caught = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    # ``Error`` or ``service.Error``
    classes = [attrgetter(ast.unparse(each))(module) for each in caught]
    return all(getattr(each, "field", None) or "field" in parameters(each) for each in classes)


def refused(module: ModuleType) -> Iterator[ast.Call]:
    """Finds the refusals the routes of a module build without a field.

    :param module: The module to read.
    :return: Every ``HTTPException``, ``ApiError`` or ``refusal`` with 422 that names none.
    """
    tree = ast.parse(inspect.getsource(module))
    handlers = {
        node: handler
        for handler in ast.walk(tree)
        if isinstance(handler, ast.ExceptHandler)
        for node in ast.walk(handler)
    }
    for node in ast.walk(tree):
        if not (isinstance(node, ast.Call) and node.args and "422" in ast.unparse(node.args[0])):
            continue
        name = ast.unparse(node.func)
        if name == "refusal":
            unnamed = not names_field(module, handlers.get(node), node.args[1])
        else:
            unnamed = name in ("HTTPException", "ApiError") and not any(
                word.arg == "fields" for word in node.keywords
            )
        if unnamed:
            yield node


def route_modules() -> list[ModuleType]:
    """Collects the modules with API routes of the packages in ``ROUTES`` and of the core.

    :return: The modules, those of the packages and of ``tutti.api`` found by their name.
    """
    names = [
        found.name
        for package in ROUTES
        for found in pkgutil.walk_packages(package.__path__, f"{package.__name__}.")
        if found.name.endswith((".api", "_api"))
    ]
    names += [found.name for found in pkgutil.iter_modules(api.__path__, f"{api.__name__}.")]
    return [import_module(name) for name in (*names, *CORE_ROUTES)]


@pytest.mark.parametrize(
    ("module", "error"), CHECKED, ids=[f"{module.__name__}-{error}" for module, error in CHECKED]
)
def test_every_refused_entry_names_its_field(module: ModuleType, error: str) -> None:
    """A 422 that names no field leaves an app without a place for the message."""
    found = [
        f"{call.lineno}: {ast.unparse(call)}"
        for call in raised(module, error)
        if reason_for(module, call) is None
    ]
    assert found == []


@pytest.mark.parametrize("module", route_modules(), ids=lambda module: module.__name__)
def test_every_refusal_of_a_route_names_its_field(module: ModuleType) -> None:
    """What a route finds out itself needs the field as well, and a caught error one to pass on."""
    found = [
        f"{call.lineno}: {ast.unparse(call)}"
        for call in refused(module)
        if reason_for(module, call) is None
    ]
    assert found == []


# Refusals the two tests above have to find, and one with a field after each
SOURCE = """
class WrongError(ValueError):
    def __init__(self, message, field="source"):
        self.field = field

class StatusError(WrongError):
    def __init__(self, message, status, field=None):
        self.field = field

class errors:
    WrongError = WrongError

def service():
    raise WrongError("default")
    raise errors.WrongError("attribute")
    raise WrongError("none", None)
    raise WrongError("maybe", None if gone else "a")
    raise WrongError("named", "a")

def handed_on(error):
    raise StatusError("handed", error.status)
    raise StatusError("missing", 404)

def route():
    try:
        service()
    except WrongError as error:
        error.field = None
        raise refusal(422, error)
    try:
        service()
    except WrongError as error:
        error.field = "b"
        raise refusal(422, error)
"""


def test_a_default_or_an_emptied_field_names_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Neither the default of a constructor nor ``error.field = None`` passes as a field."""
    (tmp_path / "refused_sample.py").write_text(SOURCE)
    monkeypatch.syspath_prepend(tmp_path)
    sample = import_module("refused_sample")

    found = [ast.unparse(call.args[0]) for call in raised(sample, "WrongError")]

    assert found == ["'default'", "'attribute'", "'none'", "'maybe'", "'handed'"]
    assert [call.lineno for call in refused(sample)] == [29]


def test_every_reason_is_still_needed() -> None:
    """An excuse whose refusal is gone or names its field would hide the next one."""
    calls = [(module, call) for module, error in CHECKED for call in raised(module, error)]
    calls += [(module, call) for module in route_modules() for call in refused(module)]
    used = {reason_for(module, call) for module, call in calls}
    assert set(NO_FIELD) - used == set()


def leads_to(schema: dict[str, Any], path: list[str]) -> bool:
    """Follows the path of a field through the schema of a request.

    :param schema: Schema of the value the path starts in.
    :param path: Names of fields, in a list the place.
    :return: Whether the path ends at a value the schema has.
    """
    if "$ref" in schema:
        return leads_to(models()[schema["$ref"].rpartition("/")[2]], path)
    if choices := schema.get("anyOf") or schema.get("oneOf") or schema.get("allOf"):
        return any(leads_to(each, path) for each in choices)
    if not path:
        return True
    head, *rest = path
    if "items" in schema:
        return head.isdecimal() and leads_to(schema["items"], rest)
    if head in schema.get("properties", {}):
        return leads_to(schema["properties"][head], rest)
    # An object with free keys, such as the texts by their kind; ``True`` takes any value
    free = schema.get("additionalProperties", False)
    return leads_to(free, rest) if isinstance(free, dict) else free


def in_request(verb: str, path: str, field: str) -> bool:
    """Tells whether a request can have a field, by the description of the API.

    :param verb: HTTP method in capitals.
    :param path: Path of the request.
    :param field: Path of the field as an answer names it.
    :return: ``True`` for a parameter or a value of the body, whatever its format is.
    """
    route = operation(verb, path)
    head, *rest = field.split(".")
    if any(
        each["name"] == head and leads_to(each["schema"], rest)
        for each in route.get("parameters", [])
    ):
        return True
    # A field of a form may hold JSON, the description only has its name
    return any(
        leads_to(body.get("schema", {}), [head, *rest] if kind == "application/json" else [head])
        for kind, body in route.get("requestBody", {}).get("content", {}).items()
    )


def named(answer: Any, status: int = 422) -> list[str]:
    """Reads the fields a refusal names; the request has to have each of them.

    :param answer: The answer.
    :param status: Expected status.
    :return: Their paths.
    """
    assert answer.status_code == status, answer.text
    detail = answer.json()["detail"]
    assert all(error["message"] for error in detail["errors"])
    fields = [error["field"] for error in detail["errors"]]
    sent = answer.request
    assert [name for name in fields if not in_request(sent.method, sent.url.path, name)] == []
    return fields


def test_a_field_the_request_does_not_have_is_noticed() -> None:
    """The check in ``named`` reads names inside lists and objects, too."""
    entries, book = f"{BOOKS}/entries", f"{BOOKS}/entries/7/book"
    assert in_request("POST", entries, "lines.2.amount")
    assert not in_request("POST", entries, "lines.2.price")
    assert not in_request("POST", entries, "lines.amount")
    assert not in_request("POST", book, "lines")
    assert in_request("DELETE", f"{PEOPLE}/7", "remove.1")
    assert not in_request("DELETE", f"{PEOPLE}/7", "remove.one")


GOOD = {"kind": "phone", "value": "0555 1234"}


@pytest.mark.parametrize(
    ("changes", "field"),
    [
        ({"birth_date": "tomorrow"}, "birth_date"),
        ({"member_number": " "}, "member_number"),
        ({"member_number": "7"}, "member_number"),
        ({"first_name": "", "last_name": " "}, "first_name"),
        ({"contacts": [GOOD, {"kind": "email", "value": "kein-mail"}]}, "contacts.1.value"),
        ({"contacts": [{"kind": "phone", "value": "  "}]}, "contacts.0.value"),
    ],
    ids=["future-birth", "blank-number", "taken-number", "no-name", "bad-mail", "empty-contact"],
)
def test_a_wrong_entry_of_a_person_names_its_field(
    env: Env, changes: dict[str, Any], field: str
) -> None:
    """Creating and changing a person name the same field for the same mistake."""
    env.person("7", "Bernd", "Beispiel")
    anna = env.person("1", "Anna", "Beispiel")
    if changes.get("birth_date"):
        changes = {"birth_date": (today() + timedelta(days=2)).isoformat()}
    taken = changes.get("member_number") == "7"

    changed = env.client.patch(f"{PEOPLE}/{anna.id}", json=changes, headers=env.headers)
    assert named(changed, 409 if taken else 422) == [field]
    if changes.get("member_number") != " ":  # A new person without a number gets the next one
        body = {"first_name": "Clara", "last_name": "Muster", **changes}
        created = env.client.post(PEOPLE, json=body, headers=env.headers)
        assert named(created, 409 if taken else 422) == [field]
    assert len(env.db.scalars(select(RegisterPerson)).all()) == 2


def test_an_archived_first_status_names_its_field(env: Env) -> None:
    """The code stays ``archived``; the field is the one of the request."""
    status = env.value(ValueKind.STATUS, "Aktiv")
    status.archived = True
    env.db.commit()

    answer = env.client.post(
        PEOPLE,
        json={"last_name": "Muster", "initial_status_id": str(status.id)},
        headers=env.headers,
    )

    assert named(answer, 409) == ["initial_status_id"]
    assert answer.json()["detail"]["code"] == "archived"


def test_a_wrong_value_of_the_filter_names_its_parameter(env: Env) -> None:
    """The parameters of a list are fields as well."""
    size = fields.create_field(
        env.db, env.group.account_id, name="Schuhgröße", kind=FieldKind.NUMBER
    )
    env.db.commit()

    answer = env.client.get(
        PEOPLE, params={"field_id": str(size.id), "field_value": "groß"}, headers=env.headers
    )

    assert named(answer) == ["field_value"]


def test_the_own_contact_names_its_field(env: Env) -> None:
    """The own sheet takes one contact, so the path has no list in it."""
    env.give("member")
    anna = env.person("1", "Anna", "Beispiel", user_id=env.membership.user_id)
    contact = RegisterContact(person_id=anna.id, kind="email", value="a@b.example", position=0)
    env.db.add(contact)
    env.db.commit()
    path = "/api/v1/g/beispiel/register/me/contacts"
    wrong = {"kind": "email", "value": "kein-mail"}

    assert named(env.client.post(path, json=wrong, headers=env.headers)) == ["value"]
    change = {"value": "kein-mail"}
    answer = env.client.patch(f"{path}/{contact.id}", json=change, headers=env.headers)
    assert named(answer) == ["value"]


@pytest.mark.parametrize(
    ("person", "field"),
    [
        ({"first_name": " "}, "new_person.first_name"),
        (
            {"last_name": "Fremd", "contact_kind": "email", "contact_value": "kein-mail"},
            "new_person.contact_value",
        ),
    ],
    ids=["no-name", "bad-mail"],
)
def test_a_new_person_of_a_relation_names_its_field(
    env: Env, person: dict[str, str], field: str
) -> None:
    """The path leads into ``new_person``, not to the names of the person service."""
    child = env.person("1", "Lena", "Beispiel")
    kind = env.value(ValueKind.RELATION, "Erziehungsberechtigte(r)")

    answer = env.client.post(
        f"{PEOPLE}/{child.id}/relations",
        json={"kind_id": str(kind.id), "new_person": person},
        headers=env.headers,
    )

    assert named(answer) == [field]
