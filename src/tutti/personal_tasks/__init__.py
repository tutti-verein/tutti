# SPDX-License-Identifier: AGPL-3.0-or-later
"""The list "Alle meine Aufgaben" across modules and the handover of tasks between them (#597).

Modules announce what they have to offer in ``ModuleSpec.personal_tasks`` (the member's own open
tasks) and ``ModuleSpec.task_target`` (a place that accepts a task handed over from another
module); ``kinds`` holds the data types, ``service`` collects and hands over, ``routes`` is the
page and the API. The core imports no module logic: a module never imports another one for this.
"""
