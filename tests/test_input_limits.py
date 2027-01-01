# SPDX-License-Identifier: AGPL-3.0-or-later
"""The API schema names what each input takes, and the server refuses the rest (#1233).

``test_every_input_names_its_values_or_its_limit`` reads the schema, so a new field without a
limit is found without touching this file. ``test_every_limit_of_the_api_holds`` sends each field
more than its limit: the schema must not promise what the server does not check, and a value that
is too large must never end in a server error.
"""

import json
import math
import re
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from tests.api_helpers import FakeIdp, bearer
from tests.factories import add_member, make_group, make_score_set, make_user
from tests.helpers import log_in
from tests.test_date_limits import NEEDS, filled, idp, samples  # noqa: F401  (fixtures)
from tutti import data_crypto
from tutti.api.models import Shown
from tutti.api.schema import build_schema
from tutti.config import Settings
from tutti.date_limits import any_day
from tutti.filestore import file_store
from tutti.input_limits import InputLimitError, check_count, check_text, check_texts
from tutti.models import Group, Role, User
from tutti.models.accounting import AccountingBooks
from tutti.models.catalog import Piece
from tutti.models.import_job import ImportJob, ImportJobStatus
from tutti.models.inventory import InventoryCategory, InventoryItem
from tutti.models.loan import Loan, RecipientKind
from tutti.models.planning import FeedbackStatus, PlanningFeedback
from tutti.models.register import FieldKind, RegisterField
from tutti.modules.importer.service import import_key

SCHEMA = json.loads((Path(__file__).parent.parent / "docs/api/openapi-v1.json").read_text())
MODELS = SCHEMA["components"]["schemas"]
# What makes a text or a number as good as limited
RULES = {"enum", "const", "format", "pattern", "contentMediaType"}
LIMITS = ("maxLength", "maxItems", "maxProperties", "maximum", "exclusiveMaximum", "minimum")
# A text for each pattern of the schema
PATTERNS = {
    r"^([01]\d|2[0-3]):[0-5]\d$": "10:00",
    r"^-?\d+(\.\d+)?$": "5.00",
    r"^#[0-9a-fA-F]{6}$": "#336699",
    r"^[0-9a-f]{64}$": "0" * 64,
    r"^[a-z0-9][a-z0-9_-]{0,39}$": "music",
    r"^\d{4}-(0[1-9]|1[0-2])$": "2026-05",
}
# Keys of objects with free keys, by the field that holds them; an id of the samples in braces
KEYS = {
    "details": "colour",
    "items": "{section_id}",
    "pieces": "500",
    "texts": "intro",
    "tiles": "music",
    "value_options": "colour",
    "values": "{field_id}",
}
# What a model needs besides its required fields for a request that is right
ALSO_NEEDS: dict[str, dict[str, Any]] = NEEDS | {
    "PartRequestsIn": {"person_name": "Erna Beispiel"},
    "PartRequestItemIn": {"title": "Abendmarsch"},
    "AccountBooksIn": {"group": "{slug}"},
    "AccountCreateIn": {"owner_email": "{email}"},
    "ApplyToTemplateInput": {"template_id": "{template_id}", "title": "Halle fragen"},
    "CategoryInput": {"area": "clothing", "name": "Westen"},
    "ElectionCandidateInput": {"name": "Erna Beispiel"},
    "EntryInput": {"kind": "heading", "text": "Pause"},
    "FieldIn": {"name": "Schuhgröße", "kind": "choice", "choices": ["42"]},
    "ItemInput": {"area": "clothing", "name": "Weste"},
    "ConfirmBody": {"title": "Alte Kameraden"},
    "PartBody": {"instrument_id": "{instrument_id}"},
    "ShiftCreateInput": {
        "area_id": "{shift_area_id}",
        "day_id": "{shift_day_id}",
        "end_time": "12:00",
    },
    "ShiftRoleInput": {"area_id": "{shift_area_id}", "day_id": "{shift_day_id}"},
}
# Samples a value needs instead of the usual ones
INSTEAD = {
    "BatchLineInput.quantity": {"item_id": "stock_id"},
    "CategoryPatch.size_options[]": {"category_id": "clothing_category_id"},
    "ItemPatch.details{}": {"item_id": "stock_id"},
    "ValueListIn.area": {"kind": "maker_kind"},
    "WriteOffInput.quantity": {"loan_id": "stock_loan_id"},
}
# Texts whose description names other fields or states, not the values they take
NO_FIXED_VALUES = {
    # Texts of a person, and a state in which they are needed
    "CommitteeStatusInput.reason",
    "MyExpensePatch.answer",
    # Each club keeps its own list, in ``value_options`` and ``check_kinds`` of the category
    "ItemInput.unit",
    "ItemPatch.unit",
    "MaintenanceInput.check_kind",
    "MaintenancePatch.check_kind",
    "CategoryInput.value_options{}[]",
    "CategoryPatch.value_options{}[]",
    # The kind of the field decides
    "FieldValuesIn.values{}",
    # JSON inside a form
    "inventar_analyze_import_form.plan",
    "inventar_apply_workbook_form.plan",
    # Opaque text of the server
    "CommitteeBylawVersionPatch.version",
    "LineupInputBody.version",
    "PUT /api/v1/g/{slug}/setlists/{setlist_id}/recordings?version",
    "ScoreSetUpdate.version",
    "SetlistUpdate.version",
    "SyncRequest.seen{}{}",
    "TemplateReplaceInput.version",
}
# Values the schema limits although the server takes more: it does no harm, so an app need not fail
LENIENT = {
    # Behind the last place is the last place
    "ChecklistItemPatch.position",
    "ChecklistPatch.position",
    "PackagePatch.position",
    "SetlistTypeInput.position",
    "TaskPatch.position",
    # Without a proposal nothing is compared
    "AccountingEntryIn.proposal_version",
    # A key named twice counts once, an unknown one is left out
    "OverviewPreferencesIn.tiles{}",
    "QuotaProfileIn.modules",
    "QuotaProfileIn.modules[]",
    "RoleInput.permissions",
    "ScoreColumnsIn.columns",
    "ScoreColumnsIn.columns[]",
    # What an iPad sends about a file is data of another app: a value out of range is left out
    "ForscoreFile.difficulty",
    "ForscoreFile.duration_seconds",
    "ForscoreFile.labels",
    "ForscoreFile.libraries",
    "ForscoreFile.tags",
    "ForscoreFile.tempo_bpm",
    "WorkDecision.take",
    "WorkDecision.take[]",
    # Refused with 400 before the route sees the files
    "import_upload_imports_form.files",
}
# Compared with what is stored, which may be older and longer than an input today: not refused
FILTERS = {
    "GET /api/v1/g/{slug}/pieces/suggest?title",
    "GET /api/v1/g/{slug}/scores?composer",
    "GET /api/v1/g/{slug}/scores?genre",
}
# Values that are only looked up: one beyond the limit is answered like any other unknown one
LOOKED_UP = {
    "AccountBooksIn.group",
    "AccountCreateIn.owner_email",
    "AccountOwnerIn.email",
    "BooksGroupIn.group",
    "CalendarKindsInput.kinds[]",
    "CalendarLinkInput.kinds[]",
    "CommitteeDecisionInput.replaces_ids",
    "CommitteeDecisionPatch.replaces_ids",
    "CommitteeMeetingOrderInput.item_ids{}",
    "CountRetireInput.entry_ids",
    "DemoTokenRequest.user",
    "InstrumentCreateIn.after",
    "InstrumentOrderIn.ids",
    "LeadingGroupIn.group",
    # A state that does not match keeps the value of today
    "SyncRequest.seen",
    "SyncRequest.seen{}",
    "SyncRequest.seen{}{}",
    "admin_import_account_form.owner_email",
}


@dataclass(frozen=True)
class Input:
    """One value a request carries.

    :param method: Method of the route.
    :param path: Path of the route.
    :param media: Media type of the body, ``query`` for a query parameter.
    :param body: Schema of the body or of the query parameter.
    :param at: Names from the body down to the value; ``[]`` for an entry of a list, ``{}`` for
        one of an object with free keys.
    :param name: Model and field, ``Model.field[]`` for an entry of a list; the route instead of
        the model for a query parameter.
    :param part: Schema of the value.
    :param text: Description of its field.
    """

    method: str
    path: str
    media: str
    body: dict[str, Any]
    at: tuple[str, ...]
    name: str
    part: dict[str, Any]
    text: str


def choices(
    part: dict[str, Any], models: dict[str, Any] = MODELS
) -> Iterator[tuple[str, dict[str, Any]]]:
    """Follows the references of a field to what it may hold.

    :param part: Schema of the field.
    :param models: The models of the document.
    :return: Each type but ``null``, with the name of its model or an empty text.
    """
    if "$ref" in part:
        name = part["$ref"].rsplit("/", 1)[-1]
        yield from ((name, each) for _, each in choices(models[name], models))
    elif "anyOf" in part:
        for each in part["anyOf"]:
            yield from choices(each, models)
    elif part.get("type") != "null":
        yield "", part


def inputs(schema: dict[str, Any] = SCHEMA) -> list[Input]:
    """Finds every value of a request body, a form and a query.

    :param schema: The OpenAPI document.
    :return: The values, those of a model again for each route that takes it.
    """
    found = []

    def walk(base: tuple, at: tuple[str, ...], name: str, part: dict[str, Any], text: str) -> None:
        text = part.get("description", text)
        for model, each in choices(part, schema["components"]["schemas"]):
            found.append(Input(*base, at, name, each, each.get("description", text)))
            for field, inner in each.get("properties", {}).items():
                walk(base, (*at, field), f"{model}.{field}", inner, "")
            for key, sign in (("items", "[]"), ("additionalProperties", "{}")):
                if isinstance(each.get(key), dict):
                    walk(base, (*at, sign), name + sign, each[key], text)

    for path, item in schema["paths"].items():
        for method, operation in item.items():
            route = f"{method.upper()} {path}"
            for one in operation.get("parameters", []):
                if one["in"] == "query":
                    name, part = one["name"], one["schema"]
                    base = (method.upper(), path, "query", part)
                    walk(base, (name,), f"{route}?{name}", part, one.get("description", ""))
            for media, content in operation.get("requestBody", {}).get("content", {}).items():
                base = (method.upper(), path, media, content["schema"])
                walk(base, (), route, content["schema"], "")
    return found


def beyond(part: dict[str, Any], ids: dict[str, str]) -> Any:
    """Builds the smallest value the schema of a field does not take.

    :param part: Schema of the value.
    :param ids: Ids by name.
    :return: The value, ``None`` when the schema names no limit and no fixed values.
    """
    if "enum" in part:
        return "gibt-es-nicht"
    if "maxLength" in part and not RULES & part.keys():
        return "x" * (part["maxLength"] + 1)
    if "maxItems" in part:
        entries = [example(part["items"], "", ids) for _ in range(part["maxItems"] + 1)]
        # Different ones, as a list may drop what it has already
        return [f"{each} {n}" if each == "Test" else each for n, each in enumerate(entries)]
    if "exclusiveMaximum" in part:
        return int(part["exclusiveMaximum"])
    if "maximum" in part:
        return math.floor(part["maximum"]) + 1
    return None


def example(part: dict[str, Any], name: str, ids: dict[str, str]) -> Any:
    """Builds a value the schema of a field takes.

    :param part: Schema of the value.
    :param name: Name of the field; an id is the sample of this name.
    :param ids: Ids by name.
    :return: The value, an object with the fields it needs only.
    """
    model, first = next(choices(part))
    if "const" in first or "enum" in first:
        return first.get("const") or next(filter(None, first["enum"]))
    if first.get("type") == "array":
        return [example(first["items"], name.removesuffix("s"), ids)]
    if first.get("type") in ("integer", "number"):
        return max(int(first.get("minimum", 1)), 1)
    if first.get("type") == "boolean":
        return False
    if first.get("type") == "string":
        if first.get("format") == "uuid":
            return ids.get(name) or str(uuid.uuid4())
        by_format = {"date": "2026-05-10", "date-time": "2026-05-10T10:00:00+01:00"}
        if "format" in first:
            return by_format.get(first["format"], "x")
        return PATTERNS.get(first.get("pattern", ""), "Test")
    required = {
        field: example(first["properties"][field], field, ids)
        for field in first.get("required", [])
    }
    return required | filled(ALSO_NEEDS.get(model, {}), ids)


def send(
    client: TestClient, headers: dict[str, str], ids: dict[str, str], one: Input, value: Any
) -> Any:
    """Sends a request that carries a value in one place and is right everywhere else.

    :param client: Client of the test.
    :param headers: Headers of the acting user.
    :param ids: Ids by name.
    :param one: Where the value goes.
    :param value: The value.
    :return: The answer.
    """
    path = one.path.format(**ids)
    if one.media == "query":
        return client.request(one.method, path, params={one.at[0]: value}, headers=headers)
    _, schema = next(choices(one.body))
    body = example(one.body, "", ids)
    if "version" in schema.get("properties", {}) and one.at[0] != "version":
        # The object itself, or the one the path is a part of
        for address in (path, path.rsplit("/", 1)[0]):
            seen = client.get(address, headers=headers)
            found = seen.json() if seen.status_code == 200 else None
            if isinstance(found, dict) and "version" in found:
                body["version"] = found["version"]
                break
    holder: Any = body
    part = one.body
    for index, step in enumerate(one.at[:-1]):
        _, part = next(each for each in choices(part) if _holds(each[1], step))
        inner = part["items"] if step == "[]" else part.get("properties", {}).get(step)
        inner = inner or part["additionalProperties"]
        if step == "[]":
            if not holder:
                holder.append(example(inner, one.at[index - 1].removesuffix("s"), ids))
            holder, part = holder[0], inner
            continue
        key = _key(part, one.at[index - 1], ids) if step == "{}" else step
        wanted = [] if one.at[index + 1] == "[]" else {}
        if not isinstance(holder.get(key), type(wanted)):
            _, model = next(each for each in choices(inner) if _holds(each[1], one.at[index + 1]))
            holder[key] = example(model, step, ids) if model.get("required") else wanted
        holder, part = holder[key], inner
    last = one.at[-1]
    if last == "[]":
        holder[:] = [value]
    else:
        parent = next(each for _, each in choices(part) if _holds(each, last))
        holder[_key(parent, one.at[-2], ids) if last == "{}" else last] = value
    if one.media == "application/json":
        return client.request(one.method, path, json=body, headers=headers)
    files = {"file": ("beleg.pdf", b"%PDF-1.4", "application/pdf")}
    return client.request(one.method, path, data=body, files=files, headers=headers)


def _holds(part: dict[str, Any], step: str) -> bool:
    """Tells whether a type has a place for a step of a path.

    :param part: Schema of the type.
    :param step: Name of a field, ``[]`` or ``{}``.
    :return: Whether the next value goes inside it.
    """
    keys = {"[]": "items", "{}": "additionalProperties"}
    return keys[step] in part if step in keys else step in part.get("properties", {})


def _key(part: dict[str, Any], field: str, ids: dict[str, str]) -> str:
    """Chooses a key for an object with free keys.

    :param part: Schema of the object.
    :param field: Name of the field that holds it.
    :param ids: Ids by name.
    :return: The first fixed key, else one that fits the field.
    """
    if "propertyNames" in part and (fixed := next(choices(part["propertyNames"]))[1].get("enum")):
        return fixed[0]
    return KEYS.get(field, str(uuid.uuid4())).format(**ids)


def limits_of(part: dict[str, Any]) -> tuple[Any, ...]:
    """Lists what the schema of a value limits.

    :param part: Schema of the value.
    :return: Its limits, ``None`` for one that is not set.
    """
    return tuple(str(part.get(key)) for key in ("enum", *LIMITS))


def shown_only(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> list[Input]:
    """Finds the values whose limit only the schema names, so that a service has to check it.

    The others the framework refuses before a route runs, which needs no test for each field.

    :param app: The app under test.
    :param monkeypatch: Switches ``Shown`` off for a second schema.
    :return: One of each model and field.
    """
    monkeypatch.setattr(Shown, "rules", lambda self, schema: {})
    bare = {(each.name, *limits_of(each.part)) for each in inputs(build_schema(app))}
    found = [each for each in inputs() if (each.name, *limits_of(each.part)) not in bare]
    return list({(each.name, each.part.get("type")): each for each in found}.values())


def refuses(answer: Any, one: Input) -> bool | None:
    """Tells whether an answer refuses the value.

    :param answer: The answer to a request with a value beyond its limit.
    :param one: The value.
    :return: ``True`` for a 422 that names the field, ``None`` for one that names nothing or only
        the list around it and has to be compared with the answer to a value within the limit.
    """
    if answer.status_code != 422:
        return False
    errors = answer.json()["detail"]["errors"]
    named = {name for error in errors for name in error["field"].split(".")}
    *around, field = [step for step in one.at if step not in ("[]", "{}")]
    if field in named:
        return True
    return None if not errors or named & set(around) else False


def prepare(
    db: Session, settings: Settings, monkeypatch: pytest.MonkeyPatch, ids: dict[str, str]
) -> dict[str, str]:
    """Brings the samples into the state in which their routes take a change.

    :param db: Database session of the test.
    :param settings: Settings of the app under test.
    :param monkeypatch: Switches the mail dispatch on, without sending anything.
    :param ids: Ids by name.
    :return: The ids with those of the account and of what is new.
    """
    group = db.scalars(select(Group).where(Group.slug == ids["slug"])).one()

    def sample(model: Any, name: str) -> Any:
        return db.get_one(model, uuid.UUID(ids[name]))

    piece = Piece(account_id=None, title="Alte Kameraden")
    db.add(piece)
    job = sample(ImportJob, "job_id")
    job.status = ImportJobStatus.DONE
    document = pymupdf.open()
    document.new_page()
    file_store(settings).write_bytes(
        f"{import_key(group.id, job.id)}/{job.stored_name}", document.tobytes()
    )
    sample(PlanningFeedback, "feedback_id").status = FeedbackStatus.ADOPT
    sample(RegisterField, "field_id").kind = FieldKind.CHOICE
    stock = InventoryItem(
        group_id=group.id,
        category=InventoryCategory(
            group_id=group.id, area="clothing", name="Hosen", number_prefix="HO"
        ),
        area="clothing",
        number="HO-0001",
        name="Hose",
        quantity=5,
    )
    db.add(stock)
    db.flush()
    loan = Loan(
        group_id=group.id,
        kind="inventar.item",
        object_id=stock.id,
        quantity=2,
        stock=True,
        recipient_kind=RecipientKind.TEXT,
        recipient_name="Erna Beispiel",
        issued_on=date(2026, 1, 1),
    )
    db.add(loan)
    # A further legal entity, as the club itself carries no name of its own
    books = AccountingBooks(account_id=group.account_id, name="Förderverein")
    db.add(books)
    db.commit()
    monkeypatch.setattr(settings, "smtp_host", "mail.example.org")
    monkeypatch.setattr(settings, "smtp_from_address", "tutti@example.org")
    monkeypatch.setattr(settings, "data_encryption_key", SecretStr(data_crypto.new_key()))
    return ids | {
        "account_id": str(group.account_id),
        "books_id": str(books.id),
        "group_id": str(group.id),
        "clothing_category_id": str(stock.category_id),
        "key": "noten",
        "maker_kind": "manufacturer",
        "piece_id": str(piece.id),
        "stock_id": str(stock.id),
        "stock_loan_id": str(loan.id),
    }


def gap(one: Input) -> str:
    """Tells what the schema leaves open about a value.

    :param one: The value.
    :return: What is missing, empty when nothing is.
    """
    kind, given = one.part.get("type"), one.part.keys()
    if kind == "string":
        if not (RULES | {"maxLength"}) & given:
            return "Text ohne Grenze"
        # A text without a pattern whose description lists values in backticks
        if not RULES & given and len(re.findall(r"`[a-z_]+`", one.text)) > 1:
            return "" if one.name in NO_FIXED_VALUES else "Text, dessen Beschreibung Werte aufzählt"
    if kind in ("integer", "number") and not (RULES | {"maximum", "exclusiveMaximum"}) & given:
        return "Zahl ohne größten Wert"
    if kind == "array" and "maxItems" not in given:
        return "Liste ohne Grenze"
    if kind == "object" and "additionalProperties" in given:
        free = isinstance(one.part["additionalProperties"], dict)
        if free and not {"maxProperties", "propertyNames"} & given:
            return "Objekt mit freien Schlüsseln ohne Grenze"
    return "Eingabe ohne Typ" if kind is None and not RULES & given else ""


def test_every_input_names_its_values_or_its_limit() -> None:
    """The schema says for each input what the server takes, before an app sends it."""
    found = {f"{one.name}: {gap(one)}" for one in inputs() if gap(one) and one.name not in FILTERS}

    assert not found, (
        "Eingaben ohne Aufzählung oder Grenze im Schema (`Shown` in `api/models.py`, geprüft wird "
        "im Dienst mit `input_limits`):\n" + "\n".join(sorted(found))
    )


@pytest.mark.parametrize(
    "schema",
    [
        {"type": "string"},
        {"type": "string", "maxLength": 9, "description": "One of `open`, `closed`"},
        {"type": "integer", "minimum": 0},
        {"type": "array", "items": {"type": "string", "format": "uuid"}},
        {"type": "array", "maxItems": 5, "items": {"type": "string"}},
        {"type": "object", "additionalProperties": {"type": "boolean"}},
        {},
    ],
)
def test_a_field_without_a_limit_is_found(schema: dict[str, Any]) -> None:
    """The search above notices each kind of gap, also inside a list and next to ``null``."""
    body = {"properties": {"field": {"anyOf": [schema, {"type": "null"}]}}, "type": "object"}
    route = {"requestBody": {"content": {"application/json": {"schema": body}}}}
    document = {"paths": {"/x": {"post": route}}, "components": {"schemas": {}}}

    assert [one.name for one in inputs(document) if gap(one)]


def test_every_limit_of_the_api_holds(
    app: FastAPI,
    client: TestClient,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    samples: dict[str, str],  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A service refuses what only the schema limits, with a 422 at the field.

    One test for all, as building the samples takes longer than the requests. ``version`` and
    ``since`` are left out: they are only compared with the state of the server.
    """
    group = db_session.scalars(select(Group).where(Group.slug == samples["slug"])).one()
    editor = make_user(db_session, "Anna")
    add_member(db_session, group, editor, Role.EDITOR)
    owner = db_session.get_one(User, uuid.UUID(samples["user_id"]))
    samples = prepare(db_session, settings, monkeypatch, samples) | {"email": editor.email}
    headers, own = (
        bearer(
            idp.token(
                sub=user.oidc_subject,
                email=user.email,
                name=user.display_name,
                groups=["tutti-admins"],
            )
        )
        for user in (editor, owner)
    )
    client.post("/api/v1/me/calendar", headers=headers)
    # Names the input that ends in a server error instead of stopping there
    quiet = TestClient(app, raise_server_exceptions=False)

    def answer(one: Input, value: Any) -> Any:
        """Sends the value as the user the samples of the route belong to."""
        mine = any(part in one.path for part in ("/my-expenses", "/mine/", "/register/me"))
        instead = {name: samples[other] for name, other in INSTEAD.get(one.name, {}).items()}
        return send(quiet, own if mine else headers, samples | instead, one, value)

    todo = [
        one
        for one in shown_only(app, monkeypatch)
        if one.name not in LENIENT | LOOKED_UP and one.at[-1] not in ("version", "since")
    ]
    problems, unnamed = [], []
    for one in todo:
        found = answer(one, beyond(one.part, samples))
        if (verdict := refuses(found, one)) is None:
            unnamed.append((one, found))
        elif not verdict:
            problems.append(f"{one.name} {one.method} {one.path}: {found.text[:200]}")
    # Afterwards, as a value within the limit is saved
    for one, found in unnamed:
        usual = answer(one, example(one.part, one.at[-1], samples))
        if usual.status_code >= 500 or usual.text == found.text:
            problems.append(f"{one.name} {one.method} {one.path}: {usual.text[:200]}")

    assert len(todo) > 100
    assert not problems, "Der Server prüft die Grenze aus dem Schema nicht:\n" + "\n".join(problems)


def test_the_exceptions_are_fields_of_the_schema() -> None:
    """A field that was renamed or removed also leaves the lists of exceptions."""
    names = {one.name for one in inputs()}

    assert names >= FILTERS | LENIENT | LOOKED_UP | NO_FIXED_VALUES


def test_a_text_is_measured_without_the_spaces_around_it() -> None:
    """The limit itself is fine, one character more is refused with the name of the field."""
    check_text("name", "Name", f"  {'x' * 10}  ", 10)
    check_text("name", "Name", None, 10)

    with pytest.raises(
        InputLimitError, match=r"^Name ist zu lang \(höchstens 10 Zeichen\)\.$"
    ) as error:
        check_text("name", "Name", "x" * 11, 10)

    assert error.value.field == "name"


def test_what_is_stored_already_is_not_refused() -> None:
    """A form sends every field again, so an old long value must not block the others."""
    old = SimpleNamespace(title="x" * 20, genre="Marsch")
    check_texts({"title": "Titel", "genre": "Genre"}, old, old, 10)
    check_count("tags", 12, 10, stored=12)

    with pytest.raises(InputLimitError):
        check_texts({"title": "Titel"}, SimpleNamespace(title="y" * 20), old, 10)
    with pytest.raises(InputLimitError, match=r"^Höchstens 10 Einträge\.$"):
        check_count("tags", 13, 10, stored=9)


def test_an_import_takes_over_what_it_finds() -> None:
    """The limits are for what people enter, not for the data of another program."""
    with any_day():
        check_text("name", "Name", "x" * 11, 10)
        check_count("tags", 11, 10)


@pytest.mark.parametrize("as_page", [False, True])
def test_page_and_api_refuse_a_long_text_alike_and_keep_an_old_one(
    client: TestClient,
    settings: Settings,
    db_session: Session,
    idp: FakeIdp,  # noqa: F811
    as_page: bool,
) -> None:
    """A long genre is refused in both ways, while the longer title of before stays."""
    group = make_group(db_session, "beispiel")
    user = make_user(db_session, "Anna")
    add_member(db_session, group, user, Role.EDITOR)
    old = "Ein langer Titel " * 40
    score_set = make_score_set(db_session, group, old.strip())
    log_in(client, user, settings)
    token = idp.token(sub=user.oidc_subject, email=user.email, name=user.display_name)
    path = f"/api/v1/g/beispiel/scores/{score_set.id}"

    def save(genre: str) -> Any:
        """Saves the score set with this genre and everything else as it was."""
        if as_page:
            data = {"title": old, "genre": genre}
            return client.post(
                f"/g/beispiel/scores/{score_set.id}/edit", data=data, follow_redirects=False
            )
        seen = client.get(path, headers=bearer(token)).json()
        body = {"title": seen["piece"]["title"], "genre": genre, "version": seen["version"]}
        return client.put(path, json=body, headers=bearer(token))

    refused = save("x" * 501)
    assert refused.status_code == (400 if as_page else 422)
    assert "Genre ist zu lang (höchstens 500 Zeichen)." in refused.text

    if not as_page:
        found = client.get(
            "/api/v1/g/beispiel/pieces/suggest", params={"title": old}, headers=bearer(token)
        )
        assert [piece["title"] for piece in found.json()] == [old.strip()]
    assert save("Marsch").status_code in (200, 303)
    db_session.refresh(score_set.piece)
    assert (score_set.piece.title, score_set.piece.genre) == (old.strip(), "Marsch")
