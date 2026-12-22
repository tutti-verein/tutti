# SPDX-License-Identifier: AGPL-3.0-or-later
"""Handing a topic to the agenda of the committee from another module (#717).

The card index prepares the honours of a year and offers to note them as a topic for the committee.
Neither module imports the other: the committee announces a ``TopicTarget`` in
``ModuleSpec.topic_target``, ``kinds`` holds the data types, ``service`` finds the module that
accepts topics for a request. The core imports no module logic.
"""
