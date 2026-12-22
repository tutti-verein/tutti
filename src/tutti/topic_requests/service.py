# SPDX-License-Identifier: AGPL-3.0-or-later
"""Finds the module that accepts topics for a request (#717).

The one rule for "which module may be asked": the group has the module on, it announces a
``TopicTarget`` and the member holds its permission. A module that is off or a missing permission
gives ``None`` and the caller offers nothing, never an error.
"""

from tutti.access import GroupContext
from tutti.modules import enabled_modules
from tutti.topic_requests.kinds import TopicTarget


def topic_target(ctx: GroupContext) -> TopicTarget | None:
    """Finds the target a member may hand a topic to in the group of the request.

    :param ctx: Group, user and permissions of the request.
    :return: The target of the first enabled module that announces one, ``None`` when there is
        none or the member lacks its permission.
    """
    for module in enabled_modules(ctx.group):
        target = module.topic_target
        if target is not None and ctx.can(target.permission):
            return target
    return None
