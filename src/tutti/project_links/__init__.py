# SPDX-License-Identifier: AGPL-3.0-or-later
"""Projects of the organisation in the minutes of the committee, and the way back (#772).

The committee links an agenda item or a decision to a project of the organisation and takes over
its state into the minutes; the project in turn shows where the committee dealt with it. Neither
module imports the other: the organisation announces a ``ProjectLinkProvider`` in
``ModuleSpec.project_links``, the committee a ``ProjectDiscussionSource`` in
``ModuleSpec.project_discussions``, its letters (#1433) follow the same way with a
``ProjectLetterSource`` in ``ModuleSpec.project_letters``. ``kinds`` holds the data types,
``service`` finds the module that answers for a request. The core imports no module logic.
"""
