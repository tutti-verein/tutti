# SPDX-License-Identifier: AGPL-3.0-or-later
"""Data types of a topic handed to the committee (#717).

This file imports nothing of the modules, so the module registry can use it.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy.orm import Session

from tutti.access import GroupContext


class TopicTargetError(Exception):
    """A handed-over topic was refused; the message is German and shown as it is."""


@dataclass(frozen=True)
class TopicRequest:
    """A topic as another module hands it over.

    :param title: Short title.
    :param description: Markdown text with the details, e.g. the list of the honours.
    :param membership_id: The member who asks for it, ``None`` for an app admin without a
        membership.
    :param confidential: Whether only readers with the right for confidential items may see it.
    """

    title: str
    description: str
    membership_id: uuid.UUID | None = None
    confidential: bool = False


@dataclass(frozen=True)
class TopicReference:
    """Where a handed-over topic lives now.

    :param id: Id of the topic.
    :param title: Title as stored.
    :param path: Page below ``/g/{slug}`` that lists the topics.
    """

    id: uuid.UUID
    title: str
    path: str


@dataclass(frozen=True)
class TopicTarget:
    """A module that accepts topics from other modules.

    :param permission: Permission needed to hand a topic over to it.
    :param confidential_permission: Permission needed to hand over a confidential topic.
    :param accept: Creates the topic and returns where it lives; raises ``TopicTargetError`` for a
        value that breaks a rule. The caller commits.
    """

    permission: str
    confidential_permission: str
    accept: Callable[[Session, GroupContext, TopicRequest], TopicReference]
