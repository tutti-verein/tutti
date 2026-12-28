# SPDX-License-Identifier: AGPL-3.0-or-later
"""Offers a member only the tools of the modules they can use (#1079).

Many assistants load the whole tool list into their context, and Tutti has several hundred tools.
``ModuleTools`` notes the module of each tool while it is registered, ``tool_visibility`` takes the
tools of all other modules out of the answer to ``tools/list``.

This only shortens the list. A hidden tool can still be called, for example after the member got
a new role during a conversation, and the API checks the rights of every call as before.
"""

import logging
from collections.abc import Awaitable, Callable, Collection, Mapping
from typing import Any

from mcp.server.context import CallNext, HandlerResult, ServerMiddleware, ServerRequestContext
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError

from tutti.modules import module_of

logger = logging.getLogger(__name__)

LIST_TOOLS = "tools/list"

# Registered along with a module, but their routes belong to the core because several modules use
# them: the loans and slips of sheet music and inventory, the shops, the link into the books. They
# are always offered.
SHARED_TOOLS = frozenset(
    {
        "batch_loan",
        "get_accounting_status",
        "get_loan",
        "get_loan_terms",
        "get_person_loans",
        "get_slip_settings",
        "list_label_layouts",
        "list_loan_people",
        "list_shops",
        "set_loan_terms",
        "set_shops",
        "set_slip_settings",
        "suggest_values",
        "write_off_loan",
    }
)

# Routes of these tools ask for no read permission of the module, the whole group may use them
# (``ModuleSpec.load_personal_api_routers``). Tools about the member's own things, with "my" in
# their name, belong here without being listed.
OPEN_TOOLS = frozenset(
    {
        "add_feedback",
        "delete_feedback",
        "get_assembly",
        "get_assembly_invitation",
        "get_feedback",
        "get_minutes",
        "get_signatures",
        "list_assemblies",
    }
)
# Neither do these, but they need another right of the module, such as the one to check expenses,
# to read the Satzung or to work at a cash register
RIGHT_TOOLS = frozenset(
    {
        "apply_feedback_to_template",
        "approve_accounting_expense",
        "ask_about_accounting_expense",
        "book_accounting_expense_payment",
        "cancel_accounting_expense_payment",
        "create_accounting_expense_payment",
        "create_bylaw",
        "create_bylaw_version",
        "delete_bylaw",
        "delete_bylaw_version",
        "delete_cash_register",
        "delete_cash_register_part",
        "diff_bylaw_versions",
        "evaluate_feedback",
        "get_accounting_budget_report",
        "get_accounting_expense",
        "get_bylaw",
        "get_cash_register",
        "get_cash_register_choices",
        "list_accounting_expense_members",
        "list_accounting_expense_payments",
        "list_accounting_expenses",
        "list_bylaws",
        "list_cash_registers",
        "parse_bylaw_text",
        "pay_accounting_expense",
        "reject_accounting_expense",
        "save_cash_count",
        "save_cash_expense",
        "save_cash_register",
        "split_cash_register",
        "take_accounting_expense_out",
        "take_back_accounting_expense",
        "unmerge_feedback",
        "update_accounting_expense",
        "update_bylaw",
        "update_bylaw_version",
    }
)


def is_open(name: str) -> bool:
    """Tells whether every member of a group with the module may use a tool.

    :param name: Name of the tool.
    :return: True for the member's own things and for what the whole group may use.
    """
    return "my" in name.split("_") or name in OPEN_TOOLS


class ModuleTools:
    """Registers tools on the MCP server and notes which module they belong to.

    Takes the place of the server in the ``register_…_tools`` functions, which only use ``tool``.

    :param server: The MCP server.
    :param module: Key of the module.
    :param modules: Module by name of the tool, filled here.
    """

    def __init__(self, server: MCPServer, module: str, modules: dict[str, str]) -> None:
        self.server = server
        self.module = module
        self.modules = modules

    def tool(self, **options: Any) -> Callable[[Callable], Callable]:
        """Registers a function as tool, like ``MCPServer.tool``.

        :param options: Options of ``MCPServer.tool`` such as ``annotations``, without ``name``:
            the tool is known by the name of its function.
        :return: The decorator.
        """
        register = self.server.tool(**options)

        def decorate(function: Callable) -> Callable:
            """Notes the module and registers the function.

            :param function: The tool.
            :return: The function, unchanged.
            """
            self.modules[function.__name__] = self.module
            return register(function)

        return decorate


def visible_tools(
    names: Collection[str], modules: Mapping[str, str], groups: Collection[Mapping[str, Any]]
) -> set[str]:
    """Picks the tools a member can use in at least one of their groups.

    :param names: Names of all tools.
    :param modules: Module by name of the tool; a tool without one is always offered.
    :param groups: Groups of the member as ``/api/v1/me`` describes them.
    :return: Names of the tools to offer.
    """
    switched_on: set[str] = set()
    trusted: set[str] = set()
    readable: set[str] = set()
    for group in groups:
        held = group["permissions"]
        for entry in group["modules"]:
            key = entry["key"]
            switched_on.add(key)
            if any(right.startswith(f"{key}.") for right in held):
                trusted.add(key)
            spec = module_of(key)
            right = spec.read_permission if spec is not None else None
            # Without a read permission, such as the import, any right of the module opens it
            if key in trusted if right is None else right in held:
                readable.add(key)

    def offered(name: str) -> bool:
        """Checks one tool against what the member holds in the module of the tool."""
        module = modules.get(name)
        return (
            module is None
            or module in readable
            or (module in switched_on and is_open(name))
            or (module in trusted and name in RIGHT_TOOLS)
        )

    return {name for name in names if offered(name)}


def tool_visibility(
    modules: Mapping[str, str],
    groups_of: Callable[[ServerRequestContext], Awaitable[Collection[Mapping[str, Any]]]],
) -> ServerMiddleware[Any]:
    """Builds the middleware that shortens the tool list.

    :param modules: Module by name of the tool.
    :param groups_of: Reads the groups of the member of a request.
    :return: The middleware for ``MCPServer.middleware``.
    """

    async def shorten(ctx: ServerRequestContext, call_next: CallNext) -> HandlerResult:
        """Removes the tools of modules the member cannot use from the list.

        :param ctx: Context of the request.
        :param call_next: Rest of the chain, ends with the handler.
        :return: The answer, shortened for ``tools/list`` only and complete when the groups
            cannot be read.
        """
        result = await call_next(ctx)
        # The answer is a plain mapping already, as it goes over the wire
        if ctx.method != LIST_TOOLS or not isinstance(result, dict):
            return result
        listed = result["tools"]
        try:
            groups = await groups_of(ctx)
        except ToolError as error:
            # A long list is better than none: without one the client offers nothing at all
            logger.warning("MCP: tool list not shortened, groups unknown: %s", error)
            return result
        names = visible_tools([tool["name"] for tool in listed], modules, groups)
        return {**result, "tools": [tool for tool in listed if tool["name"] in names]}

    return shorten
