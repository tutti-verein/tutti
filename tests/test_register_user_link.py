# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tests of linking records to logins and of the personal access link (#713).

Covers the candidates for linking, linking and unlinking by hand, and the access link: only the
hash of the token is stored, a link works once, expires, can be revoked, and a login that belongs to
another record is refused without naming anybody. A person who confirms a link lands in the group
whose area was assigned beforehand. All people are invented.
"""

from datetime import date, timedelta

import pytest
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from tests.factories import add_member, make_group, make_user
from tests.register_link_helpers import (
    give_area,
    keeper_context,
    make_club,
    make_person,
    membership_of,
)
from tutti.clock import now, today
from tutti.models import (
    Membership,
    MembershipSource,
    ObjectEvent,
    RegisterAccessLink,
    RegisterPerson,
    Role,
    RoleAuditEntry,
    User,
)
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.modules.mitglieder.access_links import (
    LINK_VALID_DAYS,
    claim_link,
    create_link,
    hash_token,
    open_link,
    person_of,
    resolve_link,
    revoke_link,
)
from tutti.modules.mitglieder.user_link import (
    UserLinkError,
    candidate_users,
    link_user,
    unlink_user,
)


def day() -> date:
    """Returns the local day at call time, never at import (#807)."""
    return today()


# --- candidates ---------------------------------------------------------------------------------


def test_candidates_are_signed_in_users_without_a_record_of_the_club(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    waiting = make_user(db_session, "Berta Wartend")
    member = make_user(db_session, "Anton Mitglied")
    add_member(db_session, kapelle, member)
    linked = make_user(db_session, "Clara Verknuepft")
    make_person(db_session, kapelle.account, "1", user=linked)
    service = make_user(db_session, "Dienst")
    service.oidc_subject = f"{SERVICE_SUBJECT_PREFIX}client"
    db_session.commit()

    created = {"Anton Mitglied", "Berta Wartend", "Clara Verknuepft", "Dienst", "Chef"}
    created.add("Dora Fremd")

    def candidates(query: str = "") -> list[str]:
        """Names of the candidates made here: users of other tests that wait without a group may
        share the database (xdist worker), so they are left out."""
        found = candidate_users(db_session, ctx, query)
        return [user.display_name for user in found if user.display_name in created]

    names = candidates()

    assert names == ["Anton Mitglied", "Berta Wartend"]
    assert waiting.display_name in names
    # A name fragment narrows the list, a wildcard character is just a character
    assert candidates("wart") == ["Berta Wartend"]
    assert candidate_users(db_session, ctx, "%") == []
    # The e-mail address is never searched, a search must not confirm one
    address = db_session.scalar(select(User.email).where(User.display_name == "Berta Wartend"))
    assert candidate_users(db_session, ctx, address) == []
    assert candidate_users(db_session, ctx, "example.org") == []
    assert len(candidate_users(db_session, ctx, limit=1)) == 1

    # A member of another club stays hidden
    stranger_group = make_group(db_session, "fremd", account=None)
    from tutti.groups.accounts import create_account

    chef = make_user(db_session, "Chef")
    other_account = create_account(db_session, "Anderer Verein", [chef])
    stranger_group.account_id = other_account.id
    stranger = make_user(db_session, "Dora Fremd")
    add_member(db_session, stranger_group, stranger)
    add_member(db_session, stranger_group, chef)
    db_session.commit()

    # With a second club nobody knows which one a user without a group waits for (#1125)
    assert candidates() == ["Anton Mitglied"]
    with pytest.raises(UserLinkError) as error:
        link_user(db_session, ctx, make_person(db_session, kapelle.account, "2"), waiting.id)
    assert error.value.status == 404
    # The login a record already has is known, whether it belongs to a group or not
    own = db_session.scalars(select(RegisterPerson).where(RegisterPerson.user_id == linked.id))
    assert not link_user(db_session, ctx, own.one(), linked.id).changed
    ctx.user.is_admin = True
    assert candidates() == ["Anton Mitglied", "Berta Wartend"]


# --- linking by hand ----------------------------------------------------------------------------


def test_linking_by_hand_joins_the_groups_of_the_areas(db_session: Session) -> None:
    kapelle, jugend = make_club(db_session, "kapelle", "jugend")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1")
    give_area(db_session, person, jugend, day() - timedelta(days=1))

    result = link_user(db_session, ctx, person, user.id)

    assert person.user_id == user.id
    assert result.added == 1
    assert membership_of(db_session, kapelle, user) is None
    assert membership_of(db_session, jugend, user).source == MembershipSource.REGISTER
    event = db_session.scalars(
        select(ObjectEvent).where(
            ObjectEvent.object_id == person.id, ObjectEvent.event == "updated"
        )
    ).one()
    # The history says that a login exists, never whose
    assert event.data == {"login": [False, True]}
    assert str(user.id) not in str(event.data)
    entry = db_session.scalars(
        select(RoleAuditEntry).where(RoleAuditEntry.action == "register.link")
    ).one()
    assert (entry.actor_id, entry.subject) == (ctx.user.id, user.display_name)


def test_linking_is_refused_without_naming_anybody(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    erika, hans = make_user(db_session, "Erika Muster"), make_user(db_session, "Hans Bauer")
    first = make_person(db_session, kapelle.account, "1", user=erika)
    second = make_person(db_session, kapelle.account, "2", "Bauer")

    # The record has a login already
    with pytest.raises(UserLinkError) as has_login:
        link_user(db_session, ctx, first, hans.id)
    # The login belongs to another record
    with pytest.raises(UserLinkError) as taken:
        link_user(db_session, ctx, second, erika.id)

    assert (has_login.value.status, taken.value.status) == (409, 409)
    for error in (has_login.value, taken.value):
        for name in ("Erika", "Muster", "Hans", "Bauer"):
            assert name not in error.message
    assert second.user_id is None
    assert first.user_id == erika.id


def test_linking_refuses_other_clubs_unknown_users_and_service_users(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    from tutti.groups.accounts import create_account

    other_account = create_account(db_session, "Anderer Verein", [make_user(db_session, "Chef")])
    other_group = make_group(db_session, "fremd", account=other_account)
    stranger = make_user(db_session, "Dora Fremd")
    add_member(db_session, other_group, stranger)
    service = make_user(db_session, "Dienst")
    service.oidc_subject = f"{SERVICE_SUBJECT_PREFIX}client"
    add_member(db_session, kapelle, service)
    db_session.commit()

    import uuid

    for user_id in (stranger.id, uuid.uuid4()):
        with pytest.raises(UserLinkError) as refused:
            link_user(db_session, ctx, person, user_id)
        assert refused.value.status == 404
    with pytest.raises(UserLinkError) as refused:
        link_user(db_session, ctx, person, service.id)
    assert refused.value.status == 422
    # A record of another club is not found either
    foreign = make_person(db_session, other_account, "1")
    with pytest.raises(UserLinkError) as refused:
        link_user(db_session, ctx, foreign, make_user(db_session, "Frei").id)
    assert refused.value.status == 404
    assert person.user_id is None


def test_linking_the_same_login_again_changes_nothing(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1")
    link_user(db_session, ctx, person, user.id)

    assert not link_user(db_session, ctx, person, user.id).changed
    assert (
        len(
            db_session.scalars(
                select(RoleAuditEntry).where(RoleAuditEntry.action == "register.link")
            ).all()
        )
        == 1
    )


def test_unlinking_removes_register_memberships_but_leaves_manual_ones(
    db_session: Session,
) -> None:
    kapelle, jugend, chor = make_club(db_session, "kapelle", "jugend", "chor")
    (frei,) = make_club(db_session, "frei", module=False)
    frei.account_id = kapelle.account_id
    db_session.commit()
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1")
    give_area(db_session, person, kapelle, day())
    give_area(db_session, person, jugend, day())
    # The board took her into the choir by hand before; and into a group without the module
    by_hand_chor = add_member(db_session, chor, user)
    by_hand_frei = add_member(db_session, frei, user)
    link_user(db_session, ctx, person, user.id)
    assert membership_of(db_session, kapelle, user) is not None
    assert membership_of(db_session, jugend, user) is not None

    result = unlink_user(db_session, ctx, person)

    assert result.ended == 2
    assert person.user_id is None
    assert membership_of(db_session, kapelle, user) is None
    assert membership_of(db_session, jugend, user) is None
    assert membership_of(db_session, chor, user).id == by_hand_chor.id
    assert membership_of(db_session, frei, user).id == by_hand_frei.id
    assert (
        len(
            db_session.scalars(
                select(RoleAuditEntry).where(RoleAuditEntry.action == "register.unlink")
            ).all()
        )
        == 1
    )
    with pytest.raises(UserLinkError) as again:
        unlink_user(db_session, ctx, person)
    assert again.value.status == 409
    # The user can be linked to another record now
    other = make_person(db_session, kapelle.account, "2", "Bauer")
    link_user(db_session, ctx, other, user.id)
    assert other.user_id == user.id


# --- the access link ------------------------------------------------------------------------------


def test_the_database_holds_the_hash_and_not_the_token(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")

    link, token = create_link(db_session, ctx, person)
    db_session.commit()

    assert len(token) >= 43  # 32 random bytes, URL-safe: at least 256 bits
    columns = inspect(RegisterAccessLink).columns.keys()
    stored = db_session.execute(
        select(RegisterAccessLink).where(RegisterAccessLink.id == link.id)
    ).scalar_one()
    assert stored.token_hash == hash_token(token)
    assert len(stored.token_hash) == 64 and stored.token_hash != token
    assert all(token != str(getattr(stored, column)) for column in columns)
    assert link.created_by_id == ctx.user.id
    assert link.expires_at - link.created_at == timedelta(days=LINK_VALID_DAYS)
    assert resolve_link(db_session, token).id == link.id
    assert person_of(db_session, link).id == person.id
    assert open_link(db_session, person).id == link.id
    # Two links never share a token
    assert create_link(db_session, ctx, make_person(db_session, kapelle.account, "2"))[1] != token


def test_a_new_link_revokes_the_old_one(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    old, old_token = create_link(db_session, ctx, person)

    new, new_token = create_link(db_session, ctx, person)

    assert resolve_link(db_session, old_token) is None
    assert resolve_link(db_session, new_token).id == new.id
    assert old.revoked_at is not None
    assert open_link(db_session, person).id == new.id


def test_revoking_a_link(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    _link, token = create_link(db_session, ctx, person)

    assert revoke_link(db_session, ctx, person) == 1
    assert revoke_link(db_session, ctx, person) == 0
    assert resolve_link(db_session, token) is None
    assert open_link(db_session, person) is None


def test_unknown_expired_used_and_revoked_tokens_all_read_as_none(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    user = make_user(db_session, "Erika Muster")
    person = make_person(db_session, kapelle.account, "1")
    _link, token = create_link(db_session, ctx, person)

    assert resolve_link(db_session, "no-such-token") is None
    assert resolve_link(db_session, "") is None
    assert resolve_link(db_session, "x" * 500) is None
    just_before = now() + timedelta(days=LINK_VALID_DAYS, seconds=-5)
    assert resolve_link(db_session, token, just_before) is not None
    assert (
        resolve_link(db_session, token, now() + timedelta(days=LINK_VALID_DAYS, seconds=5)) is None
    )

    link = resolve_link(db_session, token)
    claim_link(db_session, link, user)
    assert resolve_link(db_session, token) is None


def test_claiming_links_the_login_and_the_link_works_once(db_session: Session) -> None:
    kapelle, jugend = make_club(db_session, "kapelle", "jugend")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    # The area is assigned before the person ever signed in
    give_area(db_session, person, jugend, day() - timedelta(days=2))
    _link, token = create_link(db_session, ctx, person)
    newcomer = make_user(db_session, "Erika Muster")
    assert membership_of(db_session, jugend, newcomer) is None

    claimed = claim_link(db_session, resolve_link(db_session, token), newcomer)

    assert claimed.id == person.id and person.user_id == newcomer.id
    membership = membership_of(db_session, jugend, newcomer)
    assert membership.source == MembershipSource.REGISTER
    assert {role.key for role in membership.roles} == {Role.MEMBER}
    used = db_session.scalars(select(RegisterAccessLink)).one()
    assert used.used_at is not None and used.used_by_id == newcomer.id
    entry = db_session.scalars(
        select(RoleAuditEntry).where(RoleAuditEntry.action == "register.link")
    ).one()
    assert entry.actor_id == newcomer.id
    # The second use fails, for the same login and for another
    assert resolve_link(db_session, token) is None
    with pytest.raises(UserLinkError) as second:
        claim_link(db_session, used, make_user(db_session, "Zweiter"))
    assert second.value.status == 404
    assert (
        db_session.scalars(select(Membership).where(Membership.group_id == jugend.id))
        .all()[-1]
        .user_id
        == newcomer.id
    )


def test_a_refused_claim_does_not_use_the_link_up(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    erika, hans = make_user(db_session, "Erika Muster"), make_user(db_session, "Hans Bauer")
    make_person(db_session, kapelle.account, "1", user=erika)
    person = make_person(db_session, kapelle.account, "2", "Bauer")
    _link, token = create_link(db_session, ctx, person)

    # Erika has a record already
    with pytest.raises(UserLinkError) as taken:
        claim_link(db_session, resolve_link(db_session, token), erika)
    assert taken.value.status == 409
    for name in ("Erika", "Muster", "Hans", "Bauer"):
        assert name not in taken.value.message
    assert resolve_link(db_session, token) is not None
    assert person.user_id is None

    # The right login can still use it
    claim_link(db_session, resolve_link(db_session, token), hans)
    assert person.user_id == hans.id


def test_a_claim_is_refused_when_the_person_has_another_login(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    _link, token = create_link(db_session, ctx, person)
    # The record was linked by hand after the link was made
    owner = make_user(db_session, "Erika Muster")
    person.user_id = owner.id
    db_session.flush()

    with pytest.raises(UserLinkError) as refused:
        claim_link(db_session, resolve_link(db_session, token), make_user(db_session, "Hans Bauer"))

    assert refused.value.status == 409
    assert "Erika" not in refused.value.message


def test_a_service_user_cannot_claim_a_link(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    _link, token = create_link(db_session, ctx, person)
    service = make_user(db_session, "Dienst")
    service.oidc_subject = f"{SERVICE_SUBJECT_PREFIX}client"

    with pytest.raises(UserLinkError) as refused:
        claim_link(db_session, resolve_link(db_session, token), service)

    assert refused.value.status == 422


def test_creating_and_revoking_need_a_record_of_the_own_club(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    from tutti.groups.accounts import create_account

    other_account = create_account(db_session, "Anderer Verein", [make_user(db_session, "Chef")])
    foreign = make_person(db_session, other_account, "1")
    linked = make_person(db_session, kapelle.account, "2", user=make_user(db_session, "Erika"))

    for call in (create_link, revoke_link):
        with pytest.raises(UserLinkError) as refused:
            call(db_session, ctx, foreign)
        assert refused.value.status == 404
    with pytest.raises(UserLinkError) as refused:
        create_link(db_session, ctx, linked)
    assert refused.value.status == 409
    assert db_session.scalars(select(RegisterAccessLink)).all() == []


def test_deleting_a_person_deletes_the_links(db_session: Session) -> None:
    (kapelle,) = make_club(db_session, "kapelle")
    ctx = keeper_context(db_session, kapelle)
    person = make_person(db_session, kapelle.account, "1")
    _link, token = create_link(db_session, ctx, person)
    db_session.commit()

    db_session.delete(person)
    db_session.commit()

    assert resolve_link(db_session, token) is None
    assert db_session.scalars(select(RegisterPerson)).all() == []
