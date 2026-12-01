# SPDX-License-Identifier: AGPL-3.0-or-later
"""History of objects (score sets, inventory items): what happened, when and who entered it.

The core owns the table ``object_events``, the routes and the partial template; modules announce
their kinds in ``ModuleSpec.history_kinds`` and write through ``service.record_event``.
"""
