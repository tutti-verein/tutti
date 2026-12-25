# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of the filter for incomplete people and of the association's name of a function (#722).

Both belong to the clean-up after an import. All people are invented.
"""

# ruff: noqa: F811
import io
from datetime import date

import pytest
from pypdf import PdfReader

from tests.test_register_honours_pages import sign_in
from tests.test_register_people_api import PEOPLE, Env, env, ids  # noqa: F401
from tutti.config import Settings
from tutti.models import ContactKind, PaymentMethod, RegisterBankAccount, RegisterContact, ValueKind
from tutti.modules.mitglieder.table_export import register_tables

VALUES = "/api/v1/g/beispiel/register/values"
PAGE = "/g/beispiel/register/people"


@pytest.fixture
def people(env: Env) -> Env:
    """Fills the card index: complete, without a contact, and with a direct debit without mandate.

    :param env: The test world.
    :return: The same world.
    """
    complete = env.person("1", "Anna", "Fertig")
    env.person("2", "Bernd", "Kontaktlos")
    debit = env.person("3", "Clara", "Mandatlos")
    for person in (complete, debit):
        env.db.add(RegisterContact(person_id=person.id, kind=ContactKind.PHONE, value="0123 4"))
    account = env.group.account_id
    env.db.add_all(
        [
            RegisterBankAccount(
                person_id=complete.id,
                account_id=account,
                payment_method=PaymentMethod.DIRECT_DEBIT,
                mandate_reference="M1",
                mandate_date=date(2024, 5, 1),
            ),
            RegisterBankAccount(
                person_id=debit.id, account_id=account, payment_method=PaymentMethod.DIRECT_DEBIT
            ),
        ]
    )
    env.db.commit()
    return env


@pytest.mark.parametrize(
    ("role", "wanted", "found"),
    [
        ("kassier", "contacts", ["2"]),
        ("kassier", "mandate", ["3"]),
        ("kassier", "any", ["2", "3"]),
        # Who may not see the fees learns nothing about them
        ("mitglieder", "contacts", ["2"]),
        ("mitglieder", "any", ["2"]),
        ("mitglieder", "mandate", None),
    ],
)
def test_the_list_finds_incomplete_people(
    people: Env, role: str, wanted: str, found: list[str] | None
) -> None:
    """Contacts are open to every reader, the mandate needs the right to the fees."""
    people.give(role)
    answer = people.client.get(PEOPLE, params={"incomplete": wanted}, headers=people.headers)
    if found is None:
        assert answer.status_code == 403
    else:
        assert ids(answer.json()) == found


def test_the_page_and_its_pdf_use_the_filter(people: Env, settings: Settings) -> None:
    """The page lists the same people, the PDF prints no others."""
    sign_in(people, settings)
    page = people.client.get(PAGE, params={"incomplete": "contacts"}).text
    assert "Kontaktlos" in page and "Mandatlos" not in page
    assert "Lastschrift ohne Mandat" not in page
    assert "incomplete=contacts" in page
    # Asking for the mandate by hand is no filter for this member, as with any unknown value
    assert "Mandatlos" in people.client.get(PAGE, params={"incomplete": "mandate"}).text

    pdf = people.client.get(f"{PAGE}/sheets.pdf", params={"incomplete": "contacts"})
    assert len(PdfReader(io.BytesIO(pdf.content)).pages) == 1

    people.give("kassier")
    page = people.client.get(PAGE, params={"incomplete": "mandate"}).text
    assert "Mandatlos" in page and "Kontaktlos" not in page
    assert "Lastschrift ohne Mandat" in page


def test_the_pdf_leaves_out_adults_when_the_list_does(env: Env, settings: Settings) -> None:
    """The filter for minors without a guardian counts for the PDF of the list too."""
    env.person("1", "Lena", "Jung", birth_date=date(date.today().year - 9, 1, 1))
    env.person("2", "Anna", "Alt", birth_date=date(1980, 1, 1))
    sign_in(env, settings)
    pdf = env.client.get(f"{PAGE}/sheets.pdf", params={"unguarded": "1"})
    assert len(PdfReader(io.BytesIO(pdf.content)).pages) == 1


def test_a_function_carries_the_name_of_the_association(env: Env, settings: Settings) -> None:
    """The name is set, read, shown, exported and taken back; other lists refuse it."""

    def send(method: str, url: str, **body: object):  # noqa: ANN202
        return env.client.request(method, url, json=body, headers=env.headers)

    made = send(
        "POST", VALUES, kind="function", name="Beisitzer", association_name=" Vorstandsmitglied "
    )
    assert made.status_code == 201, made.text
    assert made.json()["association_name"] == "Vorstandsmitglied"
    url = f"{VALUES}/{made.json()['id']}"
    assert send("PATCH", url, name="Beisitzerin").json()["association_name"] == "Vorstandsmitglied"

    sign_in(env, settings)
    assert (
        "Beim Verband: Vorstandsmitglied"
        in env.client.get("/g/beispiel/register/values?kind=function").text
    )
    tables = register_tables(env.db, env.group).tables
    assert "Vorstandsmitglied" in str(next(t.rows for t in tables if t.name == "register_values"))

    assert send("PATCH", url, association_name=None).json()["association_name"] is None
    assert send("PATCH", url, association_name="x" * 121).status_code == 422
    status = env.value(ValueKind.STATUS, "Aktiv")
    refused = send("PATCH", f"{VALUES}/{status.id}", association_name="Aktive")
    assert refused.status_code == 422
    assert "Nur eine Funktion" in refused.json()["detail"]["message"]
    assert send("POST", VALUES, kind="area", name="Neu", association_name="X").status_code == 422
