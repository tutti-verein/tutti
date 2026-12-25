# SPDX-License-Identifier: AGPL-3.0-or-later
"""Settings of a group: name, print design, modules, logo and heading font (#918).

The web administration (``tutti.admin.group_routes``) and the API (``tutti.api.groups``) both
call the functions here, so the rules are written once. Who may change a group is decided by the
route (``gruppe.verwalten``). The functions only change objects and the file store, the caller
commits. A refused upload raises ``RejectedUploadError`` and a full account
``QuotaExceededError``, as before, the routes turn them into their answer.
"""

import logging
from collections.abc import Collection
from typing import BinaryIO

from tutti.config import Settings
from tutti.db import DbSession
from tutti.filestore import FileStore, file_store
from tutti.groups.design import (
    HEX_COLOR,
    PRINT_FONTS,
    clean_logo_name,
    store_heading_font,
    store_logo,
)
from tutti.i18n import N_, _
from tutti.input_limits import check_text
from tutti.models import Group, QuotaMetric, User
from tutti.models.base import utc_now
from tutti.modules import MODULES, ModuleSpec, switch_modules
from tutti.print_design import ensure_print_logo, print_failed_name, print_logo_name
from tutti.quotas.entitlements import entitlements_for
from tutti.quotas.reconcile import refresh_storage
from tutti.quotas.usage import ensure_room

logger = logging.getLogger(__name__)

CHECK_INPUT = N_("Bitte die Eingaben prüfen.")
NOT_A_MODULE = N_("Unbekanntes Modul.")


class GroupSettingsError(ValueError):
    """A setting of the group was refused; ``str()`` is the message for the user."""

    def __init__(self, message: str, field: str) -> None:
        """Stores the message and the field.

        :param message: Text for the user, translated.
        :param field: Name of the refused setting in the API.
        """
        super().__init__(message)
        self.field = field


def save_group_settings(
    group: Group, name: str, print_primary_color: str, print_accent_color: str, print_font: str
) -> None:
    """Stores name and print design of a group; the caller commits.

    :param group: Group to change.
    :param name: Display name, surrounding blanks are removed.
    :param print_primary_color: Primary color as ``#rrggbb``.
    :param print_accent_color: Accent color as ``#rrggbb``.
    :param print_font: Key of ``PRINT_FONTS``.
    :raises GroupSettingsError: for an empty name, a color that is no ``#rrggbb``, an unknown font.
    :raises InputLimitError: for a new name that is too long.
    """
    check_text("name", _("Name"), name, stored=group.name)
    valid = {
        "name": bool(name.strip()),
        "print_primary_color": HEX_COLOR.fullmatch(print_primary_color) is not None,
        "print_accent_color": HEX_COLOR.fullmatch(print_accent_color) is not None,
        "print_font": print_font in PRINT_FONTS,
    }
    if not valid["name"]:
        raise GroupSettingsError(_("Bitte einen Namen angeben."), "name")
    if refused := next((field for field, is_valid in valid.items() if not is_valid), None):
        raise GroupSettingsError(_(CHECK_INPUT), refused)
    group.name = name.strip()
    group.print_primary_color = print_primary_color
    group.print_accent_color = print_accent_color
    group.print_font = print_font


def save_modules(
    settings: Settings, db: DbSession, group: Group, keys: Collection[str], strict: bool = False
) -> list[str]:
    """Switches the modules of a group on or off; the caller commits.

    Only the visibility changes: the data of a module that is off stays and comes back when the
    module is switched on again. Modules the quota profile of the account does not include
    cannot be switched on, they stay off.

    :param settings: Settings of the app, they decide about the quota profile.
    :param db: Database session.
    :param group: Group to change.
    :param keys: Keys of the modules that are on afterwards, nothing is a valid choice.
    :param strict: Raise for an unknown key instead of ignoring it (a form cannot send one).
    :return: The keys newly asked for that the quota profile does not include, now off. A module
        that is already on and no longer included goes off silently, as the web form does, but only
        once no partner group needs it any more.
    :raises GroupSettingsError: for an unknown key when ``strict``.
    :raises ModuleTakenError: when another group of the account leads a module that runs in one
        group only (``tutti.modules.leading``).
    :raises GroupMovedError: when the group has just moved to another account.
    :raises ModuleNeededError: when a module the profile includes may not go off right now, e.g. the
        inventory while a partner group has issued something of it (#1110).
    """
    chosen = set(keys)
    known = {module.key for module in MODULES}
    if strict and not chosen <= known:
        raise GroupSettingsError(_(NOT_A_MODULE), "modules")
    included = entitlements_for(settings).limits_for(db, group.account_id).modules
    refused = sorted(
        key
        for key in chosen & known - set(group.enabled_modules)
        if included is not None and key not in included
    )
    dropped: set[str] = set()
    if included is not None:
        # Nobody chose to switch off what the profile dropped, so it stays on while a partner group
        # needs it instead of refusing every other change (#1110)
        dropped = set(group.enabled_modules) - included
        chosen &= included
    switch_modules(db, group, chosen, keep_needed=dropped)
    return refused


def dropped_modules(settings: Settings, db: DbSession, group: Group) -> list[ModuleSpec]:
    """Lists the modules that are on although the quota profile no longer includes them (#1110).

    :param settings: Settings of the app, they decide about the quota profile.
    :param db: Database session.
    :param group: The group.
    :return: The modules; right after ``save_modules`` those a partner group still needs.
    """
    included = entitlements_for(settings).limits_for(db, group.account_id).modules
    if included is None:
        return []
    return [
        module
        for module in MODULES
        if module.key in group.enabled_modules and module.key not in included
    ]


def _delete_logo_files(store: FileStore, group: Group, logo_path: str | None) -> None:
    """Deletes a logo file with its print copies.

    :param store: The file store.
    :param group: Group the logo belonged to.
    :param logo_path: Stored file name, ``None`` when there was no logo.
    """
    if logo_path:
        store.delete(f"{group.id}/{logo_path}")
        store.delete(f"{group.id}/{print_logo_name(logo_path)}")
        store.delete(f"{group.id}/{print_failed_name(logo_path)}")


def replace_logo(
    db: DbSession,
    settings: Settings,
    group: Group,
    user: User,
    upload: BinaryIO,
    filename: str | None,
) -> None:
    """Replaces the logo of a group and deletes the previous file; the caller commits.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Group to change.
    :param user: Member who uploads.
    :param upload: Readable binary stream of the image.
    :param filename: Name the client sent, shown on the settings page.
    :raises QuotaExceededError: when the storage of the account is full.
    :raises RejectedUploadError: when the file is too large or no supported image.
    """
    ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE, group.id)
    store = file_store(settings)
    logo_name = store_logo(upload, store, str(group.id))
    previous_logo = group.logo_path
    group.logo_path = logo_name
    group.logo_original_name = clean_logo_name(filename)
    group.logo_uploaded_at = utc_now()
    group.logo_uploaded_by_id = user.id
    _delete_logo_files(store, group, previous_logo)
    # An SVG gets its print PNG now; when that fails (also a failing store) the upload still
    # succeeds, sheets print without logo and the settings page says so (#681). The PNG is not
    # part of ensure_room: it is a few KB and refresh_storage books it below.
    try:
        ensure_print_logo(store, group)
    except Exception:  # never lose the upload over its print copy
        logger.warning("Print logo of group %s not made", group.id, exc_info=True)
    refresh_storage(db, store, group.account_id)


def remove_logo(db: DbSession, settings: Settings, group: Group) -> None:
    """Removes the logo of a group; the caller commits.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Group to change.
    """
    store = file_store(settings)
    previous_logo = group.logo_path
    group.logo_path = None
    group.logo_original_name = None
    group.logo_uploaded_at = None
    group.logo_uploaded_by_id = None
    _delete_logo_files(store, group, previous_logo)
    refresh_storage(db, store, group.account_id)


def replace_heading_font(
    db: DbSession, settings: Settings, group: Group, upload: BinaryIO, filename: str | None
) -> None:
    """Replaces the heading font of the print design and deletes the previous file.

    The caller commits.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Group to change.
    :param upload: Readable binary stream of the font, TTF, OTF, WOFF or WOFF2.
    :param filename: Name the client sent, the display name when the font names itself nowhere.
    :raises QuotaExceededError: when the storage of the account is full.
    :raises RejectedUploadError: when the file is no usable font.
    """
    ensure_room(db, settings, group.account_id, QuotaMetric.STORAGE, group.id)
    store = file_store(settings)
    stored = store_heading_font(upload, store, str(group.id), filename or "")
    previous_font = group.print_heading_font_path
    group.print_heading_font_path = stored.file_name
    group.print_heading_font_name = stored.display_name
    if previous_font:
        store.delete(f"{group.id}/{previous_font}")
    refresh_storage(db, store, group.account_id)


def remove_heading_font(db: DbSession, settings: Settings, group: Group) -> None:
    """Removes the heading font, the headings of printouts use the print font again.

    The caller commits.

    :param db: Database session.
    :param settings: Settings of the app.
    :param group: Group to change.
    """
    store = file_store(settings)
    previous_font = group.print_heading_font_path
    group.print_heading_font_path = None
    group.print_heading_font_name = None
    if previous_font:
        store.delete(f"{group.id}/{previous_font}")
    refresh_storage(db, store, group.account_id)
