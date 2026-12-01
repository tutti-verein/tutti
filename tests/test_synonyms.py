# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests for instrument synonyms per account: recognition, administration and learning."""

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.helpers import log_in
from tutti.config import Settings
from tutti.groups.accounts import create_account
from tutti.models import Account, Instrument, InstrumentSynonym, Role
from tutti.modules.importer.assignment import load_candidates
from tutti.modules.importer.confirm import PartInput, learn_synonyms


def instrument(db: Session, name: str) -> Instrument:
    """Loads an instrument of the base list.

    :param db: Database session of the test.
    :param name: Name of the instrument.
    :return: The instrument.
    """
    return db.scalars(select(Instrument).where(Instrument.name == name)).one()


def account_named(db: Session, name: str) -> Account:
    """Creates an account with a fresh owner.

    :param db: Database session of the test.
    :param name: Name of the account.
    :return: The account.
    """
    account = create_account(db, name, [make_user(db, f"Besitzer {name}")])
    db.commit()
    return account


def aliases(db: Session, account_id, name: str) -> tuple[str, ...]:
    """Lists the normalised spellings recognition uses for an instrument.

    :param db: Database session of the test.
    :param account_id: Account whose synonyms count, ``None`` for the standard ones only.
    :param name: Name of the instrument.
    :return: The spellings including its own name.
    """
    return next(c.aliases for c in load_candidates(db, account_id) if c.name == name)


def add_synonym(db: Session, name: str, text: str, account: Account | None) -> InstrumentSynonym:
    """Stores a synonym for an instrument.

    :param db: Database session of the test.
    :param name: Instrument name.
    :param text: The spelling.
    :param account: Account it counts for, ``None`` for a standard synonym.
    :return: The synonym.
    """
    entry = InstrumentSynonym(
        instrument_id=instrument(db, name).id,
        synonym=text,
        account_id=account.id if account else None,
    )
    db.add(entry)
    db.commit()
    return entry


def test_synonym_of_one_account_does_not_change_the_other(db_session: Session) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    add_synonym(db_session, "Posaune", "Trompete", alpha)

    assert "trompete" in aliases(db_session, alpha.id, "Posaune")
    assert "trompete" not in aliases(db_session, beta.id, "Posaune")
    assert "trompete" not in aliases(db_session, None, "Posaune")


def test_standard_synonyms_count_for_everybody(db_session: Session) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    add_synonym(db_session, "Posaune", "Schiebeding", None)

    assert "schiebeding" in aliases(db_session, alpha.id, "Posaune")
    assert "schiebeding" in aliases(db_session, beta.id, "Posaune")


def test_the_same_spelling_may_mean_different_things_in_two_accounts(db_session: Session) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    add_synonym(db_session, "Posaune", "Grundton", alpha)
    add_synonym(db_session, "Tuba", "Grundton", beta)

    assert "grundton" in aliases(db_session, alpha.id, "Posaune")
    assert "grundton" not in aliases(db_session, alpha.id, "Tuba")
    assert "grundton" in aliases(db_session, beta.id, "Tuba")


def test_a_spelling_exists_once_per_scope(db_session: Session) -> None:
    alpha = account_named(db_session, "Alpha")
    add_synonym(db_session, "Posaune", "Grundton", alpha)

    with pytest.raises(IntegrityError):
        add_synonym(db_session, "Tuba", "GRUNDTON", alpha)


def group_editor(client, settings, db, group):
    """Logs in an editor of a group.

    :param client: Test client.
    :param settings: Settings of the app.
    :param db: Database session of the test.
    :param group: Group to join.
    """
    user = make_user(db)
    add_member(db, group, user, Role.EDITOR)
    log_in(client, user, settings)


def test_group_admin_adds_a_synonym_for_the_own_account_only(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    group = make_group(db_session, "alpha-gruppe", account=alpha)
    group_editor(client, settings, db_session, group)
    posaune = instrument(db_session, "Posaune")

    client.post(
        f"/g/alpha-gruppe/admin/instruments/{posaune.id}/synonyms", data={"synonym": "Schlitzgeige"}
    )
    entry = db_session.scalar(
        select(InstrumentSynonym).where(InstrumentSynonym.synonym == "Schlitzgeige")
    )
    own_page = client.get("/g/alpha-gruppe/admin/instruments").text

    assert entry.account_id == alpha.id
    assert "Schlitzgeige" in own_page
    assert "schlitzgeige" not in aliases(db_session, beta.id, "Posaune")


def test_group_admin_does_not_see_synonyms_of_other_accounts(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    add_synonym(db_session, "Posaune", "Geheimschreibweise", alpha)
    add_synonym(db_session, "Posaune", "Allgemein", None)
    group = make_group(db_session, "beta-gruppe", account=beta)
    group_editor(client, settings, db_session, group)

    page = client.get("/g/beta-gruppe/admin/instruments").text

    assert "Geheimschreibweise" not in page and "Allgemein" in page


@pytest.mark.parametrize("text", ["Posaune", "posaune", "Zugposaune"])
def test_spellings_clashing_with_names_or_standard_synonyms_are_refused(
    client: TestClient, settings: Settings, db_session: Session, text: str
) -> None:
    alpha = account_named(db_session, "Alpha")
    group = make_group(db_session, "alpha-gruppe", account=alpha)
    group_editor(client, settings, db_session, group)
    tuba = instrument(db_session, "Tuba")

    response = client.post(
        f"/g/alpha-gruppe/admin/instruments/{tuba.id}/synonyms", data={"synonym": text}
    )

    assert response.status_code == 400


def test_group_admin_deletes_only_synonyms_of_the_own_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    own = add_synonym(db_session, "Posaune", "Eigene", alpha)
    foreign = add_synonym(db_session, "Posaune", "Fremde", beta)
    standard = add_synonym(db_session, "Posaune", "Standard", None)
    group = make_group(db_session, "alpha-gruppe", account=alpha)
    group_editor(client, settings, db_session, group)
    posaune = instrument(db_session, "Posaune")
    base = f"/g/alpha-gruppe/admin/instruments/{posaune.id}/synonyms"

    assert client.post(f"{base}/{foreign.id}/delete").status_code == 404
    assert client.post(f"{base}/{standard.id}/delete").status_code == 404
    assert client.post(f"{base}/{own.id}/delete", follow_redirects=False).status_code == 303
    assert db_session.get(InstrumentSynonym, own.id) is None
    assert db_session.get(InstrumentSynonym, foreign.id) is not None


def test_app_admin_manages_standard_synonyms_only(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    alpha = account_named(db_session, "Alpha")
    private = add_synonym(db_session, "Posaune", "Privat", alpha)
    log_in(client, make_user(db_session, is_admin=True), settings)
    posaune = instrument(db_session, "Posaune")

    client.post(f"/admin/instruments/{posaune.id}/synonyms", data={"synonym": "Allgemein"})
    page = client.get("/admin/instruments").text
    refused = client.post(f"/admin/instruments/{posaune.id}/synonyms/{private.id}/delete")

    standard = db_session.scalar(
        select(InstrumentSynonym).where(InstrumentSynonym.synonym == "Allgemein")
    )
    assert standard.account_id is None and "Privat" not in page and "Allgemein" in page
    assert refused.status_code == 404 and db_session.get(InstrumentSynonym, private.id) is not None


def test_learned_synonyms_belong_to_the_account_of_the_group(db_session: Session) -> None:
    alpha, beta = account_named(db_session, "Alpha"), account_named(db_session, "Beta")
    posaune = instrument(db_session, "Posaune")

    added = learn_synonyms(
        db_session,
        [PartInput(instrument_id=posaune.id, part=None, pages=[1], learn_synonym="Zugding")],
        alpha.id,
    )
    db_session.commit()

    assert added == 1
    assert "zugding" in aliases(db_session, alpha.id, "Posaune")
    assert "zugding" not in aliases(db_session, beta.id, "Posaune")


def test_instruments_are_added_by_group_admins_only_with_a_single_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    group = make_group(db_session, "eins")
    group_editor(client, settings, db_session, group)

    allowed = client.post(
        "/g/eins/admin/instruments", data={"name": "Alphorn"}, follow_redirects=False
    )
    page_single = client.get("/g/eins/admin/instruments").text
    account_named(db_session, "Zweites Konto")
    refused = client.post("/g/eins/admin/instruments", data={"name": "Fujara"})
    page_many = client.get("/g/eins/admin/instruments").text

    assert allowed.status_code == 303 and 'name="name"' in page_single
    assert refused.status_code == 403
    assert "Neues Instrument" not in page_many and "pflegt der App-Admin" in page_many


# --- review findings


def test_standard_synonym_must_not_equal_a_spelling_of_any_account(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    # Not "Alpha": every page shows the release stage of that name next to the version
    alpha = account_named(db_session, "Kapelle Ost")
    add_synonym(db_session, "Tuba", "Grundton", alpha)
    log_in(client, make_user(db_session, is_admin=True), settings)
    posaune = instrument(db_session, "Posaune")

    response = client.post(
        f"/admin/instruments/{posaune.id}/synonyms", data={"synonym": "grundton"}
    )

    assert response.status_code == 400 and "Kapelle Ost" not in response.text
    assert aliases(db_session, alpha.id, "Posaune").count("grundton") == 0


def test_instrument_names_must_not_equal_a_synonym(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    alpha = account_named(db_session, "Alpha")
    add_synonym(db_session, "Tuba", "Grundton", alpha)
    log_in(client, make_user(db_session, is_admin=True), settings)
    tuba = instrument(db_session, "Tuba")

    added = client.post("/admin/instruments", data={"name": "grundton"})
    renamed = client.post(f"/admin/instruments/{tuba.id}/rename", data={"name": "Grundton"})

    assert added.status_code == renamed.status_code == 400


def test_learning_survives_a_spelling_added_in_parallel(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    alpha = account_named(db_session, "Alpha")
    add_synonym(db_session, "Posaune", "Parallel", alpha)
    part = PartInput(
        instrument_id=instrument(db_session, "Tuba").id,
        part=None,
        pages=[1],
        learn_synonym="parallel",
    )
    # A parallel review added the spelling after our checks: both checks come back empty
    answers = iter([None, None])
    monkeypatch.setattr(db_session, "scalar", lambda *args, **kwargs: next(answers, None))

    added = learn_synonyms(db_session, [part], alpha.id)

    assert added == 0
    monkeypatch.undo()
    assert "parallel" in aliases(db_session, alpha.id, "Posaune")
    assert "parallel" not in aliases(db_session, alpha.id, "Tuba")


# --- tuning per part (#282) -----------------------------------------------------------------


def test_instrument_names_with_a_tuning_are_refused(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """ "Klarinette in B" is no instrument: the tuning belongs to the part, answer 400."""
    group = make_group(db_session, "eins")
    group_editor(client, settings, db_session, group)

    added = client.post("/g/eins/admin/instruments", data={"name": "Fagott in C"})

    assert added.status_code == 400
    assert "Stimmung" in added.text and "Fagott" in added.text
    assert db_session.scalar(select(Instrument).where(Instrument.name == "Fagott in C")) is None


def test_app_admin_cannot_add_or_rename_to_a_tuned_name(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """The app administration refuses tuned names for new and renamed instruments too."""
    admin = make_user(db_session, "Admin", is_admin=True)
    log_in(client, admin, settings)
    tuba = instrument(db_session, "Tuba")

    added = client.post("/admin/instruments", data={"name": "Klarinette in Es"})
    renamed = client.post(f"/admin/instruments/{tuba.id}/rename", data={"name": "Tuba in B"})

    assert added.status_code == renamed.status_code == 400
    assert (
        db_session.scalar(select(Instrument).where(Instrument.name == "Klarinette in Es")) is None
    )


def test_synonym_with_a_tuning_remembers_it(
    client: TestClient, settings: Settings, db_session: Session
) -> None:
    """A synonym like "Klarinette in B" is stored with the tuning B, a plain one without."""
    alpha = account_named(db_session, "Alpha")
    group = make_group(db_session, "alpha-gruppe", account=alpha)
    group_editor(client, settings, db_session, group)
    clarinet = instrument(db_session, "Klarinette")
    url = f"/g/alpha-gruppe/admin/instruments/{clarinet.id}/synonyms"

    client.post(url, data={"synonym": "Klarinette in Bb"})
    client.post(url, data={"synonym": "Klarinettchen"})

    tunings = {
        s.synonym: s.tuning
        for s in db_session.scalars(
            select(InstrumentSynonym).where(InstrumentSynonym.account_id == alpha.id)
        )
    }
    assert tunings == {"Klarinette in Bb": "B", "Klarinettchen": None}
