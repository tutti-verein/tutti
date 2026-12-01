# SPDX-License-Identifier: AGPL-3.0-or-later
"""Offline sync of the native app: change numbers per group and ``GET …/changes``.

Importing the package registers the mapper events, the module does that when it is loaded.
"""

from tutti.modules.noten.sync import events  # noqa: F401  (registers the mapper events)
