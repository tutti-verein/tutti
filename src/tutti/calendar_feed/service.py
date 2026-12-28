# SPDX-License-Identifier: AGPL-3.0-or-later
"""The secret calendar link of a user and the feed behind it (#604).

The token is 32 random bytes (``secrets.token_urlsafe``); only its SHA-256 is stored, so the link
is shown once, right after it was made, and never again. Making it anew replaces the hash: the old
link answers 404 from that moment on. Deleting the feed removes link and choice.

Rights are checked on every fetch, nothing is cached: the feed walks the current memberships of
the user, takes the permissions of their roles in each one, and asks only modules the
group has on, only for kinds the user chose and holds the permission for. Leaving a group, losing
a right or a module switched off therefore empties the feed at the next fetch. A link answers 404
for a user without any membership, for the former service users of the MCP server and after the
instance was reset (``User.sessions_valid_from`` later than the link).
"""

import hashlib
import secrets
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from urllib.parse import urlsplit

from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from tutti.access import GroupContext, permissions_of
from tutti.calendar_feed.ical import IcalEvent, calendar_text
from tutti.calendar_feed.kinds import CalendarEntry, CalendarKind
from tutti.config import Settings
from tutti.input_limits import check_count
from tutti.models import Account, AccountState, CalendarFeed, Group, Membership, User
from tutti.models.base import utc_now
from tutti.models.user import SERVICE_SUBJECT_PREFIX
from tutti.modules import MODULES, enabled_modules
from tutti.shared_state import SharedState

# Path of the feed; the token follows, then ``.ics`` (some calendars want the suffix)
FEED_PREFIX = "/calendar"
# Random bytes of a token; 32 bytes give 43 characters in the link
TOKEN_BYTES = 32
# The time of the last fetch is written at most this often, not on every poll of every device
FETCH_WRITE_INTERVAL = timedelta(minutes=15)


class CalendarKindError(ValueError):
    """A chosen kind of entries is unknown or not offered to the user."""

    def __init__(self, unknown: str, field: str) -> None:
        """Stores the refused keys and the place of the first one.

        :param unknown: The keys that are not offered.
        :param field: Path of the first one in the request.
        """
        super().__init__(unknown)
        self.field = field


@dataclass(frozen=True)
class FeedEntry:
    """One entry of the feed with the group it comes from.

    :param group: The group.
    :param entry: The entry as the module built it.
    """

    group: Group
    entry: CalendarEntry


def hash_token(token: str) -> str:
    """Hashes a token for storing and looking it up.

    :param token: The token from the link.
    :return: SHA-256 in hex (64 characters).
    """
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def feed_url(settings: Settings, token: str) -> str:
    """Builds the address of a feed.

    :param settings: App settings, ``BASE_URL`` gives scheme and host.
    :param token: The token.
    :return: ``<BASE_URL>/calendar/<token>.ics``.
    """
    return f"{settings.base_url.rstrip('/')}{FEED_PREFIX}/{token}.ics"


def webcal_url(url: str) -> str:
    """Turns the address of a feed into a ``webcal://`` link, which opens the calendar app.

    :param url: The ``http(s)`` address.
    :return: The same address with the scheme ``webcal``.
    """
    return "webcal://" + url.split("://", 1)[-1]


def all_kinds() -> list[CalendarKind]:
    """Lists every kind of entries of every module, in registry order.

    :return: The kinds.
    """
    return [kind for module in MODULES for kind in module.calendar_kinds]


def _membership_contexts(db: Session, user: User, shared: SharedState | None) -> list[GroupContext]:
    """Builds the context of every current membership with the permissions of its roles.

    Groups of an account marked for deletion are left out. An app admin counts only by their roles,
    unlike on the pages: the group at the provider that makes them one is read when they sign in,
    and a link works on without that, so it could outlive the right (#1046).

    :param db: Database session.
    :param user: The user.
    :param shared: Shared state for the cache of permissions, ``None`` for none.
    :return: The contexts, ordered by group name.
    """
    rows = db.execute(
        select(Membership, Group)
        .join(Group, Group.id == Membership.group_id)
        .join(Account, Account.id == Group.account_id)
        .where(Membership.user_id == user.id, Account.state != AccountState.DELETION)
        .options(selectinload(Membership.roles))
        .order_by(Group.name)
        # Read fresh: rights_version decides whether cached permissions still hold
        .execution_options(populate_existing=True)
    ).all()
    contexts = []
    for membership, group in rows:
        permissions = permissions_of(db, group, membership, shared)
        contexts.append(GroupContext(group, user, membership, permissions))
    return contexts


def offered_kinds(db: Session, user: User, shared: SharedState | None = None) -> list[CalendarKind]:
    """Lists the kinds the user can choose: those of a group's module open to them.

    :param db: Database session.
    :param user: The user.
    :param shared: Shared state for the cache of permissions.
    :return: The kinds in registry order, each once.
    """
    keys: set[str] = set()
    for ctx in _membership_contexts(db, user, shared):
        for module in enabled_modules(ctx.group):
            keys.update(kind.key for kind in module.calendar_kinds if kind.open_to(ctx))
    return [kind for kind in all_kinds() if kind.key in keys]


def feed_of(db: Session, user: User) -> CalendarFeed | None:
    """Loads the feed of a user.

    :param db: Database session.
    :param user: The user.
    :return: The feed, ``None`` before the first link.
    """
    return db.scalar(select(CalendarFeed).where(CalendarFeed.user_id == user.id))


@dataclass(frozen=True)
class SubscriptionState:
    """What the profile says about the calendar subscription of a user (#1364), never the link.

    :param feed: The feed, ``None`` before the first link.
    """

    feed: CalendarFeed | None


def subscription_state(
    db: Session, user: User, settings: Settings, shared: SharedState | None = None
) -> SubscriptionState | None:
    """Tells whether the profile offers the calendar subscription and whether a link exists.

    :param db: Database session.
    :param user: The user.
    :param settings: App settings, ``CALENDAR_FEEDS_ENABLED`` switches the feature.
    :param shared: Shared state for the cache of permissions.
    :return: The state; ``None`` with the feature off and for a user without a link whose groups
        have nothing for a calendar. A link that exists can always be deleted.
    """
    if not settings.calendar_feeds_enabled:
        return None
    feed = feed_of(db, user)
    if feed is None and not offered_kinds(db, user, shared):
        return None
    return SubscriptionState(feed)


def check_kinds(keys: Sequence[str], offered: Sequence[CalendarKind]) -> list[str]:
    """Checks a choice of kinds against those offered to the user.

    :param keys: Chosen keys.
    :param offered: Kinds offered to the user (``offered_kinds``).
    :return: The keys in registry order, each once.
    :raises CalendarKindError: for a key that is not offered.
    :raises InputLimitError: for too many keys.
    """
    check_count("kinds", len(keys))
    known = [kind.key for kind in offered]
    unknown = [(place, key) for place, key in enumerate(keys) if key not in known]
    if unknown:
        raise CalendarKindError(
            ", ".join(sorted({key for _place, key in unknown})), f"kinds.{unknown[0][0]}"
        )
    return [key for key in known if key in set(keys)]


def make_feed(
    db: Session, user: User, offered: Sequence[CalendarKind], kinds: Sequence[str] | None = None
) -> tuple[CalendarFeed, str]:
    """Makes the link of a user, or makes it anew; the old link stops working at once.

    :param db: Database session; the caller commits.
    :param user: The user.
    :param offered: Kinds offered to the user.
    :param kinds: Chosen kinds; ``None`` keeps the choice of an existing feed, a new feed starts
        with the default kinds.
    :return: The feed and the token, which is shown once and then forgotten.
    :raises CalendarKindError: for a chosen kind that is not offered.
    """
    token = secrets.token_urlsafe(TOKEN_BYTES)
    feed = feed_of(db, user)
    chosen = check_kinds(kinds, offered) if kinds is not None else None
    if feed is None:
        defaults = [kind.key for kind in offered if kind.default]
        start = chosen if chosen is not None else defaults
        feed = CalendarFeed(user_id=user.id, token_hash=hash_token(token), kinds=start)
        db.add(feed)
    else:
        feed.token_hash = hash_token(token)
        feed.created_at = utc_now()
        feed.last_fetched_at = None
        if chosen is not None:
            feed.kinds = chosen
    db.flush()
    return feed, token


def choose_kinds(
    db: Session, feed: CalendarFeed, offered: Sequence[CalendarKind], kinds: Sequence[str]
) -> None:
    """Changes the kinds a feed shows; the link stays the same.

    Kinds chosen earlier that are not offered at the moment (a right lost for now) are kept, so
    they come back with the right.

    :param db: Database session; the caller commits.
    :param feed: The feed.
    :param offered: Kinds offered to the user.
    :param kinds: The new choice among the offered kinds.
    :raises CalendarKindError: for a chosen kind that is not offered.
    """
    chosen = check_kinds(kinds, offered)
    offered_keys = {kind.key for kind in offered}
    kept = [key for key in feed.kinds if key not in offered_keys]
    feed.kinds = chosen + kept
    db.flush()


def delete_feed(db: Session, user: User) -> bool:
    """Deletes the link of a user and their choice.

    :param db: Database session; the caller commits.
    :param user: The user.
    :return: ``True`` when there was a feed.
    """
    feed = feed_of(db, user)
    if feed is None:
        return False
    db.delete(feed)
    db.flush()
    return True


def find_feed(db: Session, token: str) -> tuple[CalendarFeed, User] | None:
    """Looks up the feed of a token and checks that its user may still use it.

    :param db: Database session.
    :param token: Token from the link.
    :return: Feed and user, ``None`` for an unknown token, a service user, a link from before a
        reset of the instance, or a user without any membership.
    """
    if not token or len(token) > 128:
        return None
    feed = db.scalar(select(CalendarFeed).where(CalendarFeed.token_hash == hash_token(token)))
    if feed is None:
        return None
    user = db.get(User, feed.user_id)
    if user is None or user.oidc_subject.startswith(SERVICE_SUBJECT_PREFIX):
        return None
    if user.sessions_valid_from is not None and user.sessions_valid_from > feed.created_at:
        return None
    member = db.scalar(select(Membership.id).where(Membership.user_id == user.id).limit(1))
    if member is None:
        return None
    return feed, user


def feed_entries(
    db: Session, user: User, kinds: Sequence[str], shared: SharedState | None = None
) -> list[FeedEntry]:
    """Collects the entries of a feed, checking the rights of the user in every group anew.

    :param db: Database session.
    :param user: The user of the feed.
    :param kinds: Kinds the user chose.
    :param shared: Shared state for the cache of permissions.
    :return: Entries of all groups, by day and title.
    """
    chosen = set(kinds)
    found: list[FeedEntry] = []
    for ctx in _membership_contexts(db, user, shared):
        for module in enabled_modules(ctx.group):
            if module.calendar_entries is None:
                continue
            allowed = frozenset(
                kind.key
                for kind in module.calendar_kinds
                if kind.key in chosen and kind.open_to(ctx)
            )
            if not allowed:
                continue
            found.extend(
                FeedEntry(ctx.group, entry)
                for entry in module.calendar_entries(db, ctx, allowed)
                if entry.kind in allowed
            )
    return sorted(found, key=lambda each: (each.entry.day, each.entry.title, each.entry.uid))


def _uid_domain(settings: Settings) -> str:
    """Names the part after ``@`` of every UID: the host of the installation.

    :param settings: App settings.
    :return: The host of ``BASE_URL``, ``tutti`` without one.
    """
    return urlsplit(settings.base_url).hostname or "tutti"


def _event(item: FeedEntry, settings: Settings) -> IcalEvent:
    """Turns an entry into an iCal event with full address and group.

    :param item: The entry and its group.
    :param settings: App settings.
    :return: The event; timed values are made aware in the local zone of the installation.
    """
    entry = item.entry
    starts = entry.starts
    ends = entry.ends
    # Naive values are wall-clock time of the club, the zone of the installation (TZ)
    if starts is not None and starts.tzinfo is None:
        starts = starts.astimezone()
    if ends is not None and ends.tzinfo is None:
        ends = ends.astimezone()
    url = None
    if entry.path is not None:
        url = f"{settings.base_url.rstrip('/')}/g/{item.group.slug}{entry.path}"
    return IcalEvent(
        uid=f"{entry.uid}@{_uid_domain(settings)}",
        summary=entry.title,
        day=entry.day,
        last_day=entry.last_day,
        starts=starts,
        ends=ends,
        location=entry.location,
        url=url,
        categories=item.group.name,
        changed=entry.changed,
    )


def render_feed(
    db: Session,
    feed: CalendarFeed,
    user: User,
    settings: Settings,
    shared: SharedState | None = None,
) -> str:
    """Writes the calendar of a feed.

    The text depends only on the entries, not on the moment of the fetch (``DTSTAMP`` is the
    change of the entry or the making of the link), so its hash serves as ``ETag``.

    :param db: Database session.
    :param feed: The feed.
    :param user: Its user.
    :param settings: App settings.
    :param shared: Shared state for the cache of permissions.
    :return: The iCal text.
    """
    events = [_event(item, settings) for item in feed_entries(db, user, feed.kinds, shared)]
    return calendar_text(settings.instance_name, events, feed.created_at)


def note_fetch(db: Session, feed: CalendarFeed) -> None:
    """Remembers when a calendar last fetched the feed, at most every few minutes.

    :param db: Database session; commits when it writes.
    :param feed: The feed.
    """
    now = utc_now()
    if feed.last_fetched_at is None or now - feed.last_fetched_at >= FETCH_WRITE_INTERVAL:
        feed.last_fetched_at = now
        db.commit()
