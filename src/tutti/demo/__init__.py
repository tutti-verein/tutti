# SPDX-License-Identifier: AGPL-3.0-or-later
"""Demo installation (#256): sign in without the IdP, invented data, reset every day.

Only with ``DEMO_MODE``. The demo is meant for the review of the native apps by Apple and Google
and for trying Tutti out (also by Claude during development). Everything here is off otherwise:
the routes answer 404, no worker starts, no demo token is accepted.

- ``users.py``: the demo users and their roles in the seeded groups.
- ``tokens.py``: access tokens for the app, signed with a key derived from ``SECRET_KEY``.
- ``reset.py``: deletes the whole database and the stored files and seeds them again, once a day.
- ``routes.py``: the page ``/demo`` to choose a user and ``POST /api/v1/demo/token`` for the app.
"""
