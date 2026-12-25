# SPDX-License-Identifier: AGPL-3.0-or-later
"""Slips for the list to bring of a project (#608): templates, numbers and what a print holds.

A club hands everybody who brings a cake a slip: the front thanks them and says where and from
when to hand the cake in, the back is a list of ingredients to tick that comes back with the
cake. Before Tutti that was a word processor file with name and number filled in by hand for each
day. The only place writing slip templates and numbers:

- **Templates** belong to a group (``planning_bring_slip_templates``), several of them ("Kuchen",
  "Salat"): name, heading, a text with placeholders (``PLACEHOLDERS``), a picture and the
  ingredients, each with or without a line "Sorte". ``create_example`` makes the template "Kuchen"
  of the issue with a drawing of Tutti (``slip_drawings``); the ingredients of the old paper slip
  gain the main allergens of the EU list (Annex II of the regulation 1169/2011) that cakes can
  contain (decision of 08.12.2026). Maintaining them needs ``organisation.vorlagen``.
- **Categories** of the list to bring name their template, where and from when things are handed
  in (``bring.CategoryValues``).
- **Numbers** run per category, that is per day and category. A pledge gets one number per piece
  on its first print and keeps it (``assign_numbers``), whatever is added or removed later; two
  cakes of one person are two slips with two numbers. Blank slips for spontaneous gifts draw
  numbers from the same counter (``take_blank_numbers``). The printed list at the counter shows
  the numbers, so each cake finds its slip.
- **A print** (``pick_slips``) is every slip of a day, of a category, a selection of pledges or a
  single one; unsure pledges only on request. Printing needs ``organisation.helfer``, like
  keeping the pledges. Slips never show a phone number.

What people tick on a slip is not stored in Tutti (decision of 08.12.2026): the slip lies with
the cake. Whether and how a club has to label allergens it clarifies with its food authority;
Tutti gives no legal advice.
"""

import io
import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date, time
from typing import Any

from PIL import Image, UnidentifiedImageError
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from tutti.change_seq import lock_groups
from tutti.db import lock_row
from tutti.error_codes import coded
from tutti.file_cleanup import delete_after_commit, delete_after_rollback
from tutti.filestore import FileStore
from tutti.i18n import _, _l
from tutti.models import (
    Group,
    PlanningBringCategory,
    PlanningBringPledge,
    PlanningBringSlipTemplate,
    PlanningProject,
    PlanningShiftDay,
)
from tutti.modules.organisation.helpers import split_name
from tutti.modules.organisation.print_templates import clean_text, fill
from tutti.modules.organisation.service import MAX_NAME, PlanningError
from tutti.modules.organisation.slip_drawings import cake_png
from tutti.print_design import LOGO_MAX_PIXELS, LOGO_PARSERS, picture_png

# Most slip templates of one group, ingredients of one template and characters of an ingredient
MAX_TEMPLATES = 50
MAX_INGREDIENTS = 40
MAX_INGREDIENT = 60
# Most blank slips of one category in one print
MAX_BLANK = 100
# An uploaded picture: at most 2 MB, stored as PNG of at most this edge
MAX_IMAGE_BYTES = 2 * 1024 * 1024
IMAGE_EDGE = 1200
# Placeholders the text of a slip may hold, with what they stand for
PLACEHOLDERS = {
    "vorname": _l("Vorname der Person, leer auf leeren Zetteln"),
    "fest": _l("Name des Projekts"),
    "tag": _l("Tag der Kategorie, z. B. Samstag, 04.07.2027"),
    "ort": _l("Abgabeort der Kategorie"),
    "uhrzeit": _l("Abgabe ab, z. B. 13:30"),
    "verein": _l("Name der Gruppe"),
}
# Written for a place or time the category does not name, to fill in by hand
BLANK_LINE = "________"
# Marker of an ingredient with a line "Sorte" in the text field of the form; the English page
# shows its own word, both are understood
VARIETY_MARK = _l("(Sorte)")
VARIETY_PATTERN = re.compile(r"\s*\((sorte|sort|type|variety)\)\s*$", re.IGNORECASE)


@dataclass(frozen=True)
class Ingredient:
    """An ingredient to tick on the back.

    :param name: E.g. "Mehl".
    :param variety: Whether a line "Sorte" follows, e.g. for the kind of flour.
    """

    name: str
    variety: bool = False


@dataclass(frozen=True)
class SlipTemplateValues:
    """A slip template as entered.

    :param name: Name in the lists; required.
    :param title: Heading on the front.
    :param body: Text of the front with placeholders.
    :param ingredients: Ingredients in their order.
    """

    name: str
    title: str | None = None
    body: str | None = None
    ingredients: tuple[Ingredient, ...] = ()


# --- Small helpers ----------------------------------------------------------------------------


def _line(value: str | None, field_name: str, label: str, limit: int = MAX_NAME) -> str | None:
    """Trims a text to one line and checks its length.

    :param value: Entered text.
    :param field_name: Form field for the message.
    :param label: German name of the field.
    :param limit: Most characters.
    :return: The text, ``None`` when empty.
    :raises PlanningError: when it is too long.
    """
    trimmed = " ".join((value or "").split())
    if len(trimmed) > limit:
        raise PlanningError(
            _("{label} darf höchstens {limit} Zeichen lang sein.").format(label=label, limit=limit),
            field_name,
        )
    return trimmed or None


def parse_ingredients(text: str | None) -> tuple[Ingredient, ...]:
    """Reads the ingredients of the form: one per line, "(Sorte)" behind adds the line "Sorte".

    :param text: The text of the field.
    :return: The ingredients; empty lines are skipped.
    """
    result = []
    for raw in (text or "").splitlines():
        line = " ".join(raw.split())
        if not line:
            continue
        variety = bool(VARIETY_PATTERN.search(line))
        name = VARIETY_PATTERN.sub("", line).strip()
        if name:
            result.append(Ingredient(name, variety))
    return tuple(result)


def ingredients_text(ingredients: Iterable[Ingredient]) -> str:
    """Writes ingredients for the text field of the form, the reverse of ``parse_ingredients``.

    :param ingredients: The ingredients.
    :return: One per line, "(Sorte)" in the language of the page behind those with a sort.
    """
    return "\n".join(
        f"{each.name} {VARIETY_MARK}" if each.variety else each.name for each in ingredients
    )


def ingredients_of(template: PlanningBringSlipTemplate) -> tuple[Ingredient, ...]:
    """Reads the stored ingredients of a template.

    :param template: The template.
    :return: The ingredients; entries that are no objects with a name are skipped.
    """
    result = []
    for entry in template.ingredients or []:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str) and entry["name"]:
            result.append(Ingredient(entry["name"], bool(entry.get("variety"))))
    return tuple(result)


def check_ingredients(ingredients: Iterable[Ingredient]) -> tuple[Ingredient, ...]:
    """Checks a list of ingredients.

    :param ingredients: The ingredients.
    :return: The ingredients, names trimmed.
    :raises PlanningError: for too many, an empty or a too long name, a name with its place
        (``ingredients.2.name``).
    """
    result = []
    for index, each in enumerate(ingredients):
        field = f"ingredients.{index}.name"
        name = " ".join(each.name.split())
        if not name:
            raise PlanningError(_("Jede Zutat braucht einen Namen."), field)
        if len(name) > MAX_INGREDIENT:
            raise PlanningError(
                _("Eine Zutat darf höchstens {limit} Zeichen lang sein.").format(
                    limit=MAX_INGREDIENT
                ),
                field,
            )
        result.append(Ingredient(name, bool(each.variety)))
    if len(result) > MAX_INGREDIENTS:
        raise PlanningError(
            _("Eine Vorlage hat höchstens {limit} Zutaten.").format(limit=MAX_INGREDIENTS),
            "ingredients",
        )
    return tuple(result)


# --- Templates ----------------------------------------------------------------------------------


def slip_template_prefix(group_id: uuid.UUID) -> str:
    """Builds the key prefix of the pictures of the slip templates of a group.

    :param group_id: The group.
    :return: ``<group_id>/organisation/slip-templates``; below the group, so deleting an
        account removes the pictures with the group.
    """
    return f"{group_id}/organisation/slip-templates"


def image_key(template: PlanningBringSlipTemplate) -> str | None:
    """Gives the key of the picture of a template.

    :param template: The template.
    :return: The key, ``None`` without a picture.
    """
    if not template.image_name:
        return None
    return f"{slip_template_prefix(template.group_id)}/{template.image_name}"


def template_in_group(
    db: Session, group: Group, template_id: uuid.UUID
) -> PlanningBringSlipTemplate:
    """Loads a slip template of the group.

    :param db: Database session.
    :param group: Group of the request.
    :param template_id: Id of the template.
    :return: The template.
    :raises LookupError: when it does not exist in this group.
    """
    row = db.get(PlanningBringSlipTemplate, template_id)
    if row is None or row.group_id != group.id:
        raise LookupError(template_id)
    return row


def slip_templates(db: Session, group: Group) -> list[PlanningBringSlipTemplate]:
    """Lists the slip templates of a group.

    :param db: Database session.
    :param group: The group.
    :return: The templates by name.
    """
    return list(
        db.scalars(
            select(PlanningBringSlipTemplate)
            .where(PlanningBringSlipTemplate.group_id == group.id)
            .order_by(func.lower(PlanningBringSlipTemplate.name), PlanningBringSlipTemplate.id)
        )
    )


def _apply_template(
    db: Session, group: Group, template: PlanningBringSlipTemplate, values: SlipTemplateValues
) -> None:
    """Checks the values of a template and writes them into it.

    :param db: Database session.
    :param group: Group of the request.
    :param template: The template to fill.
    :param values: Entered values.
    :raises PlanningError: without a name, for a name the group has, or a value too long.
    """
    name = _line(values.name, "name", _("Der Name"))
    if name is None:
        raise PlanningError(_("Bitte einen Namen eingeben, z. B. Kuchen."), "name")
    taken = db.scalar(
        select(PlanningBringSlipTemplate.id).where(
            PlanningBringSlipTemplate.group_id == group.id,
            func.lower(PlanningBringSlipTemplate.name) == name.lower(),
            PlanningBringSlipTemplate.id != template.id,
        )
    )
    if taken is not None:
        raise coded(
            PlanningError(_("Eine Zettelvorlage mit diesem Namen gibt es schon."), "name"),
            "already_exists",
        )
    template.name = name
    template.title = _line(values.title, "title", _("Die Überschrift"))
    template.body = clean_text(values.body, "body")
    template.ingredients = [
        {"name": each.name, "variety": each.variety}
        for each in check_ingredients(values.ingredients)
    ]


def create_slip_template(
    db: Session, group: Group, values: SlipTemplateValues
) -> PlanningBringSlipTemplate:
    """Adds a slip template to a group.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param values: Entered values.
    :return: The new template, flushed.
    :raises PlanningError: when a value breaks a rule or the group has ``MAX_TEMPLATES``.
    """
    # Before counting, so two planners at the same moment do not pass the limit
    lock_groups(db, [group.id])
    count = db.scalar(select(func.count()).where(PlanningBringSlipTemplate.group_id == group.id))
    if (count or 0) >= MAX_TEMPLATES:
        raise coded(
            PlanningError(
                _("Eine Gruppe hat höchstens {limit} Zettelvorlagen.").format(limit=MAX_TEMPLATES),
                "name",
            ),
            "limit_reached",
        )
    template = PlanningBringSlipTemplate(id=uuid.uuid4(), group_id=group.id)
    _apply_template(db, group, template, values)
    db.add(template)
    db.flush()
    return template


def update_slip_template(
    db: Session, group: Group, template: PlanningBringSlipTemplate, values: SlipTemplateValues
) -> PlanningBringSlipTemplate:
    """Changes a slip template; categories using it print the new texts from now on.

    :param db: Database session, the caller commits.
    :param group: The group.
    :param template: The template, loaded with ``template_in_group``.
    :param values: Entered values.
    :return: The template, flushed.
    :raises PlanningError: when a value breaks a rule.
    """
    _apply_template(db, group, template, values)
    db.flush()
    return template


def delete_slip_template(
    db: Session, store: FileStore, template: PlanningBringSlipTemplate
) -> None:
    """Deletes a slip template with its picture; categories keep their numbers, not the template.

    :param db: Database session, the caller commits.
    :param store: Storage of the instance.
    :param template: The template, loaded with ``template_in_group``.
    """
    key = image_key(template)
    db.delete(template)
    db.flush()
    if key is not None:
        delete_after_commit(db, store, [key])


def normalised_picture(content: bytes) -> bytes:
    """Reads an uploaded picture and converts it to a PNG of at most ``IMAGE_EDGE`` pixels.

    Only the parsers of PNG, JPEG and WebP read it (no SVG, as for logos, #606), and the pixel
    count is checked before decoding.

    :param content: The upload.
    :return: The PNG to store.
    :raises PlanningError: for a file too large, of another type or not readable.
    """
    if len(content) > MAX_IMAGE_BYTES:
        raise PlanningError(_("Das Bild ist zu groß, erlaubt sind 2 MB."), "image")
    try:
        with Image.open(io.BytesIO(content), formats=LOGO_PARSERS) as opened:
            if opened.width * opened.height > LOGO_MAX_PIXELS:
                raise PlanningError(_("Das Bild hat zu viele Pixel."), "image")
            opened.thumbnail((IMAGE_EDGE, IMAGE_EDGE))
            image = opened.convert("RGBA")
    except (OSError, SyntaxError, UnidentifiedImageError, Image.DecompressionBombError):
        raise PlanningError(
            _("Bitte ein Bild als PNG, JPEG oder WebP hochladen."), "image"
        ) from None
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=True)
    return buffer.getvalue()


def lock_template(db: Session, template: PlanningBringSlipTemplate) -> None:
    """Locks a template for a new picture, the group first (``change_seq.py``).

    :param db: Database session, the locks hold until the commit.
    :param template: The template, read again.
    :raises ObjectDeletedError: when somebody deleted it meanwhile; answers a request with 404.
    """
    lock_groups(db, [template.group_id])
    lock_row(db, template)


def set_image(
    db: Session, store: FileStore, template: PlanningBringSlipTemplate, content: bytes
) -> None:
    """Replaces the picture of a template; the previous file goes once the change is saved.

    :param db: Database session, the caller commits.
    :param store: Storage of the instance.
    :param template: The template.
    :param content: The picture as uploaded, or a PNG drawn by Tutti.
    :raises PlanningError: for a picture that cannot be used.
    """
    png = normalised_picture(content)
    previous = image_key(template)
    template.image_name = f"{uuid.uuid4().hex}.png"
    key = image_key(template)
    assert key is not None
    delete_after_rollback(db, store, [key])
    store.write_bytes(key, png)
    db.flush()
    if previous is not None:
        delete_after_commit(db, store, [previous])


def remove_image(db: Session, store: FileStore, template: PlanningBringSlipTemplate) -> None:
    """Removes the picture of a template.

    :param db: Database session, the caller commits.
    :param store: Storage of the instance.
    :param template: The template.
    """
    previous = image_key(template)
    template.image_name = None
    db.flush()
    if previous is not None:
        delete_after_commit(db, store, [previous])


def template_picture(store: FileStore, template: PlanningBringSlipTemplate | None) -> bytes | None:
    """Reads the picture of a template for a slip, as a small PNG.

    :param store: Storage of the instance.
    :param template: The template, ``None`` for none.
    :return: The PNG, ``None`` without picture or when it cannot be read.
    """
    key = image_key(template) if template is not None else None
    return picture_png(store, key) if key is not None else None


# The example "Kuchen" (#608): the ingredients of the old paper slip, those with a line for the
# sort marked, then the main allergens of Annex II of the EU regulation 1169/2011 that cakes can
# contain and the paper slip did not ask for. Eggs, milk (butter, cream, quark) and nuts are
# there already, gluten follows from the sort of flour. Fish, crustaceans and molluscs are left
# out, they do not belong in a cake; celery and mustard as well, they belong to a salad template.
EXAMPLE_INGREDIENTS = (
    (_l("Eier"), False),
    (_l("Butter"), False),
    (_l("Margarine"), False),
    (_l("Öl"), True),
    (_l("Vanillezucker"), False),
    (_l("Zucker"), False),
    (_l("Hefe"), False),
    (_l("Backpulver"), False),
    (_l("Mehl"), True),
    (_l("Puddingpulver"), False),
    (_l("Nüsse"), True),
    (_l("Obst"), True),
    (_l("Gewürze"), True),
    (_l("Milch"), False),
    (_l("Sahne"), False),
    (_l("Quark"), False),
    (_l("Gelatine"), False),
    (_l("Kakao"), False),
    (_l("Kokosraspeln"), False),
    (_l("Alkohol"), True),
    (_l("Erdnüsse"), False),
    (_l("Soja"), False),
    (_l("Sesam"), False),
    (_l("Lupinen"), False),
    (_l("Sulfite (z. B. Trockenobst, Wein)"), False),
)
EXAMPLE_NAME = _l("Kuchen")
EXAMPLE_TITLE = _l("Danke für deinen Kuchen!")
EXAMPLE_BODY = _l(
    "Liebe Kuchenspenderin, lieber Kuchenspender,\n"
    "wir freuen uns sehr, dass du unser {fest} am {tag} mit einem Kuchen unterstützt.\n\n"
    "Bitte gib deinen Kuchen ohne Deckel und Zubehör ab: ab {uhrzeit} am {ort}.\n\n"
    "Füll bitte die Rückseite aus und gib diesen Zettel zusammen mit dem Kuchen ab. "
    "So können wir unseren Gästen sagen, was drin ist.\n\n"
    "Vielen Dank!\n{verein}"
)


def example_values(name: str | None = None) -> SlipTemplateValues:
    """Gives the example "Kuchen" in the language of the request.

    :param name: Name of the template, the translated "Kuchen" without one.
    :return: Name, heading, text and ingredients.
    """
    return SlipTemplateValues(
        name=name or str(EXAMPLE_NAME),
        title=str(EXAMPLE_TITLE),
        body=str(EXAMPLE_BODY),
        ingredients=tuple(
            Ingredient(str(label), variety) for label, variety in EXAMPLE_INGREDIENTS
        ),
    )


def _free_name(db: Session, group: Group, wanted: str) -> str:
    """Finds a name for a new template that the group does not have yet.

    :param db: Database session.
    :param group: The group.
    :param wanted: The name to start from, e.g. "Kuchen".
    :return: The name, with a number behind it when taken ("Kuchen 2").
    """
    taken = {row.name.casefold() for row in slip_templates(db, group)}
    name, number = wanted, 2
    while name.casefold() in taken:
        name = f"{wanted} {number}"
        number += 1
    return name


def create_example(db: Session, store: FileStore, group: Group) -> PlanningBringSlipTemplate:
    """Creates the template "Kuchen" with texts, ingredients and the drawing of a cake.

    :param db: Database session, the caller commits.
    :param store: Storage of the instance.
    :param group: The group.
    :return: The new template, flushed.
    :raises PlanningError: when the group has ``MAX_TEMPLATES`` already.
    """
    template = create_slip_template(
        db, group, example_values(_free_name(db, group, str(EXAMPLE_NAME)))
    )
    set_image(db, store, template, cake_png())
    return template


def templates_in_use(db: Session, group: Group) -> dict[uuid.UUID, int]:
    """Counts the categories that use each template of a group.

    :param db: Database session.
    :param group: The group.
    :return: Number of categories by template.
    """
    rows = db.execute(
        select(PlanningBringCategory.slip_template_id, func.count())
        .where(
            PlanningBringCategory.group_id == group.id,
            PlanningBringCategory.slip_template_id.is_not(None),
        )
        .group_by(PlanningBringCategory.slip_template_id)
    )
    return {template_id: count for template_id, count in rows}


# --- Numbers ------------------------------------------------------------------------------------


def numbers_of(pledge: PlanningBringPledge) -> list[int]:
    """Gives the numbers of the slips of a pledge, one per piece.

    :param pledge: The pledge.
    :return: The numbers given so far, at most as many as pieces.
    """
    return list(pledge.slip_numbers or [])[: pledge.quantity]


def _locked(db: Session, category: PlanningBringCategory) -> PlanningBringCategory:
    """Locks a category while numbers are drawn, so two prints never give a number twice.

    :param db: Database session.
    :param category: The category; its group is locked first, as every change of it does.
    :return: The category, read again under the lock.
    :raises ObjectDeletedError: when it was deleted meanwhile (404).
    """
    lock_groups(db, [category.group_id])
    lock_row(db, category)
    return category


def assign_numbers(
    db: Session, category: PlanningBringCategory, rows: Iterable[PlanningBringPledge]
) -> None:
    """Gives every piece of the pledges a number, keeping those given before.

    A pledge of two cakes gets two numbers; one that grew gets more, one that shrank keeps its
    first numbers. Numbers are never given twice or taken back.

    :param db: Database session, the caller commits.
    :param category: The category of the pledges.
    :param rows: Pledges of the category, in the order of the print.
    :raises ObjectDeletedError: when the category or a pledge was deleted meanwhile (404).
    """
    rows = list(rows)
    if not any(len(row.slip_numbers or []) < row.quantity for row in rows):
        return
    _locked(db, category)
    # Read again under the lock: a print that ran meanwhile may have numbered them already
    for row in rows:
        lock_row(db, row)
    pending = [row for row in rows if len(row.slip_numbers or []) < row.quantity]
    for row in pending:
        numbers = list(row.slip_numbers or [])
        while len(numbers) < row.quantity:
            numbers.append(category.next_slip_number)
            category.next_slip_number += 1
        row.slip_numbers = numbers
    db.flush()


def take_blank_numbers(db: Session, category: PlanningBringCategory, count: int) -> list[int]:
    """Draws numbers for blank slips; the next pledge continues after them.

    :param db: Database session, the caller commits.
    :param category: The category.
    :param count: Number of blank slips.
    :return: Their numbers.
    """
    if count <= 0:
        return []
    _locked(db, category)
    first = category.next_slip_number
    category.next_slip_number = first + count
    db.flush()
    return list(range(first, first + count))


def trim_numbers(pledge: PlanningBringPledge) -> None:
    """Drops the numbers of pieces a pledge no longer has, after its quantity went down.

    :param pledge: The pledge with its new quantity.
    """
    if pledge.slip_numbers and len(pledge.slip_numbers) > pledge.quantity:
        pledge.slip_numbers = list(pledge.slip_numbers)[: pledge.quantity]


# --- A print ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Slip:
    """One slip as printed: a piece of a pledge or a blank slip.

    :param number: Its number, ``None`` until the print gives it.
    :param name: Name of the person, ``None`` on a blank slip.
    :param first_name: First name for ``{vorname}``, empty on a blank slip.
    :param variety: Sort, e.g. "Käsekuchen".
    :param hint: Hint, e.g. "glutenfrei".
    :param tentative: The pledge is "unsicher".
    :param pledge_id: The pledge, ``None`` on a blank slip.
    :param piece: Which piece of the pledge, from 0.
    """

    number: int | None
    name: str | None
    first_name: str = ""
    variety: str | None = None
    hint: str | None = None
    tentative: bool = False
    pledge_id: uuid.UUID | None = None
    piece: int = 0


@dataclass
class CategorySlips:
    """The slips of one category in a print.

    :param category: The category.
    :param day: Its day.
    :param template: Its slip template.
    :param pledges: The pledges printed, with the names to show.
    :param blank: Number of blank slips.
    :param slips: The slips, filled by ``number_slips``.
    """

    category: PlanningBringCategory
    day: PlanningShiftDay
    template: PlanningBringSlipTemplate
    pledges: list[tuple[PlanningBringPledge, str | None]] = field(default_factory=list)
    blank: int = 0
    slips: list[Slip] = field(default_factory=list)


@dataclass(frozen=True)
class SlipChoice:
    """What to print.

    :param day: A day of the shift plan, ``None`` for every day.
    :param category_id: One category, ``None`` for every category (of the day).
    :param pledge_ids: Only these pledges; empty for all of the categories.
    :param tentative: Whether unsure pledges are printed too; chosen pledges always are.
    :param blank: Blank slips per category, 0 to ``MAX_BLANK``.
    :param blank_only: Only blank slips, no pledges.
    """

    day: date | None = None
    category_id: uuid.UUID | None = None
    pledge_ids: tuple[uuid.UUID, ...] = ()
    tentative: bool = False
    blank: int = 0
    blank_only: bool = False


def placeholders(
    group: Group, project: PlanningProject, part: CategorySlips, slip: Slip
) -> dict[str, str]:
    """Gives the values of the placeholders of one slip.

    :param group: The group.
    :param project: The project.
    :param part: Category, day and template.
    :param slip: The slip.
    :return: Value by placeholder name; a missing place or time is a line to fill in by hand.
    """
    from tutti.modules.organisation.info_sheet_pdf import weekday_day

    category = part.category
    when: time | None = category.drop_off_from
    return {
        "vorname": slip.first_name,
        "fest": project.name,
        "tag": weekday_day(part.day.day),
        "ort": category.drop_off_place or BLANK_LINE,
        "uhrzeit": when.strftime("%H:%M") if when else BLANK_LINE,
        "verein": group.name,
    }


def body_text(group: Group, project: PlanningProject, part: CategorySlips, slip: Slip) -> str:
    """Fills the text of the front for one slip.

    :param group: The group.
    :param project: The project.
    :param part: Category, day and template.
    :param slip: The slip.
    :return: The text with the placeholders filled.
    """
    return fill(part.template.body, placeholders(group, project, part, slip))


def title_text(group: Group, project: PlanningProject, part: CategorySlips, slip: Slip) -> str:
    """Fills the heading of the front for one slip; it takes the same placeholders as the text.

    :param group: The group.
    :param project: The project.
    :param part: Category, day and template.
    :param slip: The slip.
    :return: The heading with the placeholders filled, the name of the template without one.
    """
    if not part.template.title:
        return part.template.name
    return fill(part.template.title, placeholders(group, project, part, slip)).strip()


def first_name_of(name: str) -> str:
    """Gives the first name of a name for ``{vorname}``.

    :param name: The full name.
    :return: Every word but the last, the name itself for a single word.
    """
    first, last = split_name(name)
    return first or last


def pick_slips(
    db: Session, group: Group, project: PlanningProject, choice: SlipChoice
) -> list[CategorySlips]:
    """Gathers what a print holds, without giving numbers yet.

    Categories without a slip template are left out, as are pledges of a person deleted from
    the card index unless chosen.

    :param db: Database session.
    :param group: The group.
    :param project: The project.
    :param choice: What to print.
    :return: Categories by day and order with their pledges (firm before unsure, then by
        number given, then by name) and blank slips.
    :raises PlanningError: for a category or pledge not of the project, or blank slips out of
        range.
    """
    from tutti.modules.organisation.bring import categories, entries_of, pledges

    if not 0 <= choice.blank <= MAX_BLANK:
        raise PlanningError(
            _("Leere Zettel: eine Zahl von 0 bis {max}.").format(max=MAX_BLANK), "blank"
        )
    rows = categories(db, project)
    days = {
        day.id: day
        for day in db.scalars(
            select(PlanningShiftDay).where(PlanningShiftDay.project_id == project.id)
        )
    }
    if choice.category_id is not None:
        rows = [row for row in rows if row.id == choice.category_id]
        if not rows:
            raise PlanningError(_("Diese Kategorie hat das Projekt nicht."), "category_id")
    if choice.day is not None:
        rows = [row for row in rows if days[row.day_id].day == choice.day]
    chosen = set(choice.pledge_ids)
    found = {row.id: row for row in pledges(db, [row.id for row in rows])} if rows else {}
    if chosen - set(found):
        raise PlanningError(_("Diese Zusage gehört nicht zur Auswahl."), "pledge_id")
    names = {
        entry.pledge.id: (entry.name if entry.kind != "deleted" else None)
        for entry in entries_of(db, group, list(found.values()))
    }
    templates = {
        row.id: row
        for row in db.scalars(
            select(PlanningBringSlipTemplate).where(PlanningBringSlipTemplate.group_id == group.id)
        )
    }
    result = []
    for row in rows:
        template = templates.get(row.slip_template_id) if row.slip_template_id else None
        if template is None:
            continue
        part = CategorySlips(row, days[row.day_id], template, blank=choice.blank)
        if not choice.blank_only:
            for pledge in found.values():
                if pledge.category_id != row.id:
                    continue
                if chosen and pledge.id not in chosen:
                    continue
                if not chosen and pledge.tentative and not choice.tentative:
                    continue
                part.pledges.append((pledge, names.get(pledge.id)))
        part.pledges.sort(
            key=lambda each: (
                each[0].tentative,
                min(numbers_of(each[0]) or [10**6]),
                (each[1] or "").casefold(),
            )
        )
        if part.pledges or part.blank:
            result.append(part)
    return result


def number_slips(db: Session, parts: list[CategorySlips]) -> int:
    """Gives the numbers of a print and builds its slips; call it right before drawing.

    :param db: Database session, the caller commits once the PDF is drawn.
    :param parts: What ``pick_slips`` gathered.
    :return: Number of slips.
    """
    total = 0
    for part in parts:
        assign_numbers(db, part.category, [pledge for pledge, _name in part.pledges])
        part.slips = []
        for pledge, name in part.pledges:
            for piece, number in enumerate(numbers_of(pledge)):
                part.slips.append(
                    Slip(
                        number=number,
                        name=name,
                        first_name=first_name_of(name) if name else "",
                        variety=pledge.variety,
                        hint=pledge.hint,
                        tentative=pledge.tentative,
                        pledge_id=pledge.id,
                        piece=piece,
                    )
                )
        part.slips.sort(key=lambda slip: slip.number or 0)
        part.slips.extend(
            Slip(number=number, name=None)
            for number in take_blank_numbers(db, part.category, part.blank)
        )
        total += len(part.slips)
    return total


def count_slips(parts: list[CategorySlips]) -> int:
    """Counts the slips of a print before numbers are given.

    :param parts: What ``pick_slips`` gathered.
    :return: Pieces of the pledges plus blank slips.
    """
    return sum(sum(p.quantity for p, _n in part.pledges) + part.blank for part in parts)


# --- Copies and API -----------------------------------------------------------------------------


def copy_fields(category: PlanningBringCategory) -> dict[str, Any]:
    """Describes the slip fields of a category for copies and templates, never its numbers.

    :param category: The category.
    :return: Template id, place and time as JSON values, only those set.
    """
    data: dict[str, Any] = {}
    if category.slip_template_id is not None:
        data["slip_template_id"] = str(category.slip_template_id)
    if category.drop_off_place:
        data["drop_off_place"] = category.drop_off_place
    if category.drop_off_from is not None:
        data["drop_off_from"] = category.drop_off_from.strftime("%H:%M")
    return data


def check_copy_fields(entry: dict[str, Any], path: str) -> dict[str, Any]:
    """Checks the slip fields of a category of a template, an import or the API.

    :param entry: The category as JSON.
    :param path: Path of the entry for the message.
    :return: The fields that are set, cleaned.
    :raises PlanningError: for a value of the wrong kind.
    """
    data: dict[str, Any] = {}
    template_id = entry.get("slip_template_id")
    if template_id is not None:
        try:
            data["slip_template_id"] = str(uuid.UUID(str(template_id)))
        except ValueError:
            raise PlanningError(_("Die Zettelvorlage ist keine gültige Id."), path) from None
    place = entry.get("drop_off_place")
    if place is not None:
        if not isinstance(place, str):
            raise PlanningError(_("Der Abgabeort muss ein Text sein."), path)
        cleaned = _line(place, path, _("Der Abgabeort"))
        if cleaned:
            data["drop_off_place"] = cleaned
    when = entry.get("drop_off_from")
    if when is not None:
        try:
            parsed = time.fromisoformat(str(when))
        except ValueError:
            raise PlanningError(_("„Abgabe ab“ ist keine Uhrzeit (HH:MM)."), path) from None
        if parsed.minute % 15 or parsed.second:
            raise PlanningError(
                _("Uhrzeiten gehen in Schritten von 15 Minuten (z. B. 14:00, 14:15, 14:30)."), path
            )
        data["drop_off_from"] = parsed.strftime("%H:%M")
    return data


def apply_copy_fields(
    db: Session, group: Group, category: PlanningBringCategory, data: dict[str, Any]
) -> None:
    """Writes the slip fields of a copy into a new category; numbers start at 1.

    :param db: Database session.
    :param group: Group of the new category.
    :param category: The new category.
    :param data: Value of ``copy_fields`` or ``check_copy_fields``; a template of another group
        or one deleted since is left out.
    """
    template_id = data.get("slip_template_id")
    if template_id:
        try:
            template_in_group(db, group, uuid.UUID(template_id))
            category.slip_template_id = uuid.UUID(template_id)
        except (LookupError, ValueError):
            category.slip_template_id = None
    category.drop_off_place = data.get("drop_off_place")
    when = data.get("drop_off_from")
    category.drop_off_from = time.fromisoformat(when) if when else None
