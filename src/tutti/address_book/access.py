# SPDX-License-Identifier: AGPL-3.0-or-later
"""Who may use the address book (#1435): dependencies of its page and its API.

The rules are in the module registry (``may_read_addresses``, ``may_write_addresses``): a permission
of any module the group has on that uses the address book. Without such a module there is no
address book in the group and every route answers 404, without the right 403.
"""

from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, HTTPException, status

from tutti.access import GroupContext, RequireApiRight, RequireRight
from tutti.modules import may_read_addresses, may_write_addresses, uses_addresses


def _where_used(rule: Callable[[GroupContext], bool]) -> Callable[[GroupContext], bool]:
    """Puts the question whether the group has an address book before a rule.

    :param rule: Rule over the group context.
    :return: The rule, which raises 404 in a group without an address book.
    """

    def check(ctx: GroupContext) -> bool:
        """Applies the rule.

        :param ctx: Group context of the request.
        :return: Whether the user may go on.
        :raises HTTPException: 404 when no module of the group uses the address book.
        """
        if not uses_addresses(ctx.group):
            raise HTTPException(status.HTTP_404_NOT_FOUND)
        return rule(ctx)

    return check


# The route sweeps of the tests know the routes by the permission of the committee, the rule decides
AddressReadAccess = Annotated[
    GroupContext, Depends(RequireRight("ausschuss.lesen", _where_used(may_read_addresses)))
]
AddressWriteAccess = Annotated[
    GroupContext, Depends(RequireRight("ausschuss.schreiben", _where_used(may_write_addresses)))
]
ApiAddressReadAccess = Annotated[
    GroupContext, Depends(RequireApiRight("ausschuss.lesen", _where_used(may_read_addresses)))
]
ApiAddressWriteAccess = Annotated[
    GroupContext, Depends(RequireApiRight("ausschuss.schreiben", _where_used(may_write_addresses)))
]
