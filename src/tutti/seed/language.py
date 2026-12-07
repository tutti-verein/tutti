# SPDX-License-Identifier: AGPL-3.0-or-later
"""Language of the demo groups (#576): which seeded group shows its content in English.

The interface follows the browser or the user menu (#559), the content of a group is data and
stays in the language it was written in. So the demo has an English group of its own next to the
German ones, for visitors and the reviewers of the app stores. Each seed module picks its English
texts with ``english(group)``; titles, names and files stay invented, as in the German groups.
"""

from tutti.models import Group

# Slugs of the groups whose content is English
ENGLISH_GROUPS = frozenset({"exampleton"})


def english(group: Group) -> bool:
    """Says whether a demo group gets English content.

    :param group: A seeded group.
    :return: ``True`` for the English demo group.
    """
    return group.slug in ENGLISH_GROUPS
