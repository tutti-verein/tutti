# SPDX-License-Identifier: AGPL-3.0-or-later
"""The address book of a group, shared by the modules that write to others (#1435).

``service`` checks and stores the entries, ``access`` says who may read and write them, ``routes``
and ``api`` are the page and the JSON routes, ``transfer`` the part of the account export. A module
takes part through ``ModuleSpec.address_book`` (``kinds.AddressBookUse``); the core imports none.
"""
