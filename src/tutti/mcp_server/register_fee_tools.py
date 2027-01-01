# SPDX-License-Identifier: AGPL-3.0-or-later
"""Tools of the MCP server for fees and bank data of the member records (#719).

The fee kinds and the creditor ID of the club (read with ``mitglieder.beitraege`` or
``mitglieder.einrichten``, change with ``mitglieder.einrichten``), the fees of a person and the bank
data of a person (both only with ``mitglieder.beitraege``). The IBAN is never returned and the
assistant cannot set it: it would pass through the model, so it is typed on the sheet of the person.
Everything else of the bank data (payment method, holder, mandate days) can be read and changed;
removing the bank data is locked for the assistant and has no tool (#1078). The texts of the
declaration of joining on paper (#1429) are here too, its PDF is not. People and kinds are
named by UUID or by name as the lists show them. Every tool goes through the API of the group
(``call`` of ``tools.py``), so the rights of the member apply, and every writing tool answers a plan
unless the assistant passes ``dry_run=false``.

As in ``tools.py`` the docstring of each tool is its description for the assistant and has no
``:param`` lines; the parameters are described in the ``Field`` of each argument.
"""

import uuid
from datetime import date
from functools import partial
from typing import Annotated, Any

from mcp.server.mcpserver import Context, MCPServer
from pydantic import Field

from tutti.mcp_server.inventory_common import DELETE, done, is_uuid, not_found, plan, refuse
from tutti.mcp_server.organisation_tools import READ, WRITE, CallApi, DryRunArg, GroupArg
from tutti.mcp_server.people import fold
from tutti.mcp_server.register_common import PEOPLE, find_person_id

BASE = "/register"
KINDS = f"{BASE}/fee-kinds"
JOINING_FORMS = f"{BASE}/joining-forms"
PersonArg = Annotated[str, Field(description="UUID, member number or name")]
KindArg = Annotated[str, Field(description="UUID of the fee kind or its name")]
EntityArg = Annotated[
    str | None,
    Field(
        max_length=200,
        description="Legal entity, e.g. the friends' association, by name or books_id; only "
        "needed when the club has several (see get_register_fee_settings)",
    ),
]
Amount = Annotated[str, Field(pattern=r"^\d{1,5}(\.\d{1,2})?$", description="Euros, e.g. 30.00")]
RhythmArg = Annotated[
    str, Field(pattern="^(yearly|half_yearly|quarterly|monthly)$", description="Payment rhythm")
]


async def find_books_id(call: CallApi, ctx: Context, group: str | None, wanted: str) -> str:
    """Finds the books of a legal entity by their id or its name (#1391).

    :param call: Sends one request to the API of a group.
    :param ctx: Context of the tool call.
    :param group: Slug or ``None``.
    :param wanted: UUID or name from the assistant.
    :return: The id of the books.
    :raises ToolError: 404 when the club has no such legal entity, 409 when several are called so.
    """
    settings = await call(ctx, group, "GET", f"{BASE}/fee-settings")
    rows = settings["legal_entities"]
    if any(row["books_id"] == wanted.strip().casefold() for row in rows):
        return wanted.strip().casefold()
    found = [row["books_id"] for row in rows if fold(row["name"]) == fold(wanted)]
    if not found:
        raise not_found(f"Den Rechtsträger „{wanted}“")
    if len(found) > 1:
        raise refuse(
            409,
            f"Mehrere Rechtsträger heißen „{wanted}“, gib die books_id an: {', '.join(found)}.",
        )
    return found[0]


def register_register_fee_tools(server: MCPServer, call: CallApi) -> None:
    """Registers the tools of fees and bank data on the MCP server.

    :param server: The MCP server.
    :param call: Sends one request to the API of a group as the member of the tool call.
    """

    person_id = partial(find_person_id, call)
    books_id = partial(find_books_id, call)

    async def kind_row(ctx: Context, group: str | None, wanted: str) -> dict[str, Any]:
        """Finds a fee kind of the club by UUID or name.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param wanted: UUID or name from the assistant.
        :return: The ``FeeKindOut`` row.
        :raises ToolError: 404 when nothing matches.
        """
        text = wanted.strip()
        rows = await call(ctx, group, "GET", KINDS)
        if is_uuid(text):
            found = [r for r in rows if r["id"] == str(uuid.UUID(text))]
        else:
            found = [r for r in rows if fold(r["name"]) == fold(text)]
        if not found:
            raise not_found(f"Die Beitragsart „{wanted}“")
        return found[0]

    async def fee_row(
        ctx: Context, group: str | None, person: str, fee: str
    ) -> tuple[str, dict[str, Any]]:
        """Finds a fee of a person by the UUID of the entry or by the name of its kind.

        :param ctx: Context of the tool call.
        :param group: Slug or ``None``.
        :param person: Person as the assistant named them.
        :param fee: UUID of the entry or name of the fee kind.
        :return: The id of the person and the ``PersonFeeOut`` row.
        :raises ToolError: 404 when the person has no such fee, 409 when several fit.
        """
        pid = await person_id(ctx, group, person)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/fees")
        if is_uuid(fee):
            found = [r for r in rows if r["id"] == str(uuid.UUID(fee))]
        else:
            found = [r for r in rows if fold(r["fee_kind_name"]) == fold(fee)]
        if not found:
            raise not_found(f"Der Beitrag „{fee}“ dieser Person")
        if len(found) > 1:
            raise refuse(409, "Mehrere Einträge passen, gib die UUID des Eintrags an.")
        return pid, found[0]

    @server.tool(annotations=READ)
    async def list_register_fee_kinds(ctx: Context, group: GroupArg = None) -> Any:
        """List the fee kinds of the club (needs mitglieder.beitraege or mitglieder.einrichten):
        name, legal entity it is paid to, amount, rhythm, due day, suggestion by age or status,
        whether it is a family fee, archived or not."""
        rows = await call(ctx, group, "GET", KINDS)
        return {"count": len(rows), "fee_kinds": rows}

    @server.tool(annotations=WRITE)
    async def create_register_fee_kind(
        ctx: Context,
        name: Annotated[str, Field(min_length=1, max_length=100)],
        amount: Amount,
        rhythm: RhythmArg = "yearly",
        due_month: Annotated[int, Field(ge=1, le=12)] = 1,
        due_day: Annotated[int, Field(ge=1, le=28)] = 1,
        suggest_max_age: Annotated[int | None, Field(ge=0, le=120)] = None,
        family: Annotated[bool, Field(description="One person pays for several")] = False,
        legal_entity: EntityArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Create a fee kind (needs mitglieder.einrichten). With dry_run=true (default) it
        only says what would be created."""
        body = {
            "name": name,
            "amount": amount,
            "rhythm": rhythm,
            "due_month": due_month,
            "due_day": due_day,
            "suggest_max_age": suggest_max_age,
            "family": family,
        }
        if legal_entity is not None:
            body["books_id"] = await books_id(ctx, group, legal_entity)
        if dry_run:
            return plan(would_create=body)
        return done(fee_kind=await call(ctx, group, "POST", KINDS, body=body))

    @server.tool(annotations=WRITE)
    async def update_register_fee_kind(
        ctx: Context,
        fee_kind: KindArg,
        name: Annotated[str | None, Field(min_length=1, max_length=100)] = None,
        amount: Amount | None = None,
        rhythm: RhythmArg | None = None,
        due_month: Annotated[int | None, Field(ge=1, le=12)] = None,
        due_day: Annotated[int | None, Field(ge=1, le=28)] = None,
        suggest_max_age: Annotated[int | None, Field(ge=0, le=120)] = None,
        family: bool | None = None,
        archived: Annotated[bool | None, Field(description="true hides it for new entries")] = None,
        legal_entity: EntityArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a fee kind (needs mitglieder.einrichten). Fields left out stay. The legal entity
        only changes while nobody has the fee. With dry_run=true (default) it only shows the kind
        and the change."""
        found = await kind_row(ctx, group, fee_kind)
        given = {
            "name": name,
            "amount": amount,
            "rhythm": rhythm,
            "due_month": due_month,
            "due_day": due_day,
            "suggest_max_age": suggest_max_age,
            "family": family,
            "archived": archived,
        }
        body = {k: v for k, v in given.items() if v is not None}
        if legal_entity is not None:
            body["books_id"] = await books_id(ctx, group, legal_entity)
        if dry_run:
            return plan(fee_kind=found, would_change=body)
        return done(fee_kind=await call(ctx, group, "PATCH", f"{KINDS}/{found['id']}", body=body))

    @server.tool(annotations=DELETE)
    async def delete_register_fee_kind(
        ctx: Context, fee_kind: KindArg, group: GroupArg = None, dry_run: DryRunArg = True
    ) -> dict[str, Any]:
        """Delete a fee kind that no person has (needs mitglieder.einrichten); a kind in use
        can only be archived. With dry_run=true (default) it only shows the kind."""
        found = await kind_row(ctx, group, fee_kind)
        if dry_run:
            return plan(would_delete=found)
        await call(ctx, group, "DELETE", f"{KINDS}/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def get_register_fee_settings(ctx: Context, group: GroupArg = None) -> Any:
        """Read what the club needs for direct debits (needs mitglieder.beitraege or
        mitglieder.einrichten): creditor ID, holder of the account, whether its IBAN is there (only
        the masked hint) and whether the data encryption key is set on the server. legal_entities
        has the same for each legal entity, e.g. the club and its friends' association.
        honorary_exempt tells whether honorary members pay it no fee."""
        return await call(ctx, group, "GET", f"{BASE}/fee-settings")

    @server.tool(annotations=WRITE)
    async def update_register_fee_settings(
        ctx: Context,
        creditor_id: Annotated[
            str | None,
            Field(max_length=40, description="Creditor ID like DE98ZZZ09999999999, empty removes"),
        ] = None,
        account_holder: Annotated[
            str | None,
            Field(max_length=100, description="Holder of the club's account, empty removes"),
        ] = None,
        honorary_exempt: Annotated[
            bool | None,
            Field(description="Honorary members pay no fee, whatever kind; false charges them"),
        ] = None,
        legal_entity: EntityArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Set the creditor ID of the club, or of another legal entity, the holder of its account
        or whether honorary members pay it no fee (needs mitglieder.einrichten); what you leave
        out stays. The IBAN is typed in
        Tutti. With dry_run=true (default) it only says what would be set."""
        wanted = {
            "creditor_id": creditor_id,
            "account_holder": account_holder,
            "honorary_exempt": honorary_exempt,
        }
        body = {name: value for name, value in wanted.items() if value is not None}
        if not body:
            raise refuse(422, "Es ist nichts zu ändern.")
        if legal_entity is not None:
            body["books_id"] = await books_id(ctx, group, legal_entity)
        if dry_run:
            return plan(would_set=body)
        return done(settings=await call(ctx, group, "PATCH", f"{BASE}/fee-settings", body=body))

    @server.tool(annotations=READ)
    async def get_register_joining_forms(ctx: Context, group: GroupArg = None) -> Any:
        """Read the declaration of joining on paper of each legal entity of the club (needs
        mitglieder.lesen): its texts with the placeholders {verein} and {beitrag}, whether the page
        with the SEPA mandate belongs to it, and in own which fields differ from the built-in form.
        The PDF to print is under "Listen" in Tutti."""
        rows = await call(ctx, group, "GET", JOINING_FORMS)
        return {"count": len(rows), "forms": rows}

    @server.tool(annotations=WRITE)
    async def update_register_joining_form(
        ctx: Context,
        intro: Annotated[
            str | None, Field(max_length=1000, description="Above the fields to fill in")
        ] = None,
        note: Annotated[
            str | None, Field(max_length=1000, description="Below the signature")
        ] = None,
        privacy: Annotated[
            str | None, Field(max_length=4000, description="What happens with the data")
        ] = None,
        link: Annotated[
            str | None,
            Field(max_length=500, description="Address behind the QR code beside the privacy text"),
        ] = None,
        fee: Annotated[
            str | None,
            Field(max_length=1000, description="{beitrag} stands for the fee kinds of the entity"),
        ] = None,
        mandate_note: Annotated[
            str | None, Field(max_length=1000, description="Below the mandate")
        ] = None,
        address: Annotated[
            str | None, Field(max_length=300, description="Address of the payee")
        ] = None,
        footer: Annotated[
            str | None,
            Field(max_length=1000, description="A blank line starts the next of three columns"),
        ] = None,
        as_of: Annotated[
            str | None, Field(max_length=40, description="Version, e.g. Januar 2027")
        ] = None,
        mandate: Annotated[
            bool | None, Field(description="Whether the page with the SEPA mandate belongs to it")
        ] = None,
        use_built_in: Annotated[
            list[str] | None,
            Field(max_length=10, description="Fields that get their built-in text back"),
        ] = None,
        legal_entity: EntityArg = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the declaration of joining on paper of the club or of another legal entity
        (needs mitglieder.einrichten). What you leave out stays, an empty text leaves its part
        out. The wording of the SEPA mandate itself is fixed. With dry_run=true (default) it only
        shows the form and the change."""
        wanted = {
            "intro": intro,
            "note": note,
            "privacy": privacy,
            "link": link,
            "fee": fee,
            "mandate_note": mandate_note,
            "address": address,
            "footer": footer,
            "as_of": as_of,
            "mandate": mandate,
        }
        body: dict[str, Any] = {name: value for name, value in wanted.items() if value is not None}
        if use_built_in:
            body["use_built_in"] = use_built_in
        if not body:
            raise refuse(422, "Es ist nichts zu ändern.")
        rows = await call(ctx, group, "GET", JOINING_FORMS)
        wanted_id = await books_id(ctx, group, legal_entity) if legal_entity is not None else None
        found = next(row for row in rows if row["books_id"] == wanted_id or not wanted_id)
        if dry_run:
            return plan(form=found, would_change=body)
        path = f"{JOINING_FORMS}/{found['books_id']}"
        return done(form=await call(ctx, group, "PATCH", path, body=body))

    @server.tool(annotations=READ)
    async def list_register_person_fees(
        ctx: Context, person: PersonArg, group: GroupArg = None
    ) -> Any:
        """List the fees of a person (needs mitglieder.beitraege), the running ones first: kind,
        days, amount, own amount, exemption (honorary_exempt: free as an honorary member by the
        fee settings), payer of a family fee."""
        pid = await person_id(ctx, group, person)
        rows = await call(ctx, group, "GET", f"{PEOPLE}/{pid}/fees")
        return {"person_id": pid, "count": len(rows), "fees": rows}

    @server.tool(annotations=WRITE)
    async def add_register_person_fee(
        ctx: Context,
        person: PersonArg,
        fee_kind: KindArg,
        valid_from: Annotated[date, Field(description="First day the fee counts")],
        valid_to: Annotated[date | None, Field(description="Last day, left out when open")] = None,
        amount: Annotated[Amount | None, Field(description="Own amount, else the kind's")] = None,
        exempt: Annotated[bool, Field(description="Free of the fee, e.g. honorary member")] = False,
        payer: Annotated[
            str | None, Field(description="Person who pays for a family fee (UUID/number/name)")
        ] = None,
        remark: Annotated[str | None, Field(max_length=255)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Assign a fee kind to a person (needs mitglieder.beitraege). With dry_run=true
        (default) it only says what would be entered."""
        pid = await person_id(ctx, group, person)
        body: dict[str, Any] = {
            "fee_kind_id": (await kind_row(ctx, group, fee_kind))["id"],
            "valid_from": valid_from.isoformat(),
            "valid_to": valid_to.isoformat() if valid_to else None,
            "amount": amount,
            "exempt": exempt,
            "payer_person_id": await person_id(ctx, group, payer) if payer else None,
            "remark": remark,
        }
        if dry_run:
            return plan(person_id=pid, would_add=body)
        return done(fee=await call(ctx, group, "POST", f"{PEOPLE}/{pid}/fees", body=body))

    @server.tool(annotations=WRITE)
    async def update_register_person_fee(
        ctx: Context,
        person: PersonArg,
        fee: Annotated[str, Field(description="UUID of the entry or the name of its fee kind")],
        valid_from: date | None = None,
        valid_to: date | None = None,
        clear_valid_to: Annotated[bool, Field(description="true removes the end")] = False,
        amount: Amount | None = None,
        exempt: bool | None = None,
        remark: Annotated[str | None, Field(max_length=255)] = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change a fee of a person (needs mitglieder.beitraege). Fields left out stay. With
        dry_run=true (default) it only shows the entry and the change."""
        pid, found = await fee_row(ctx, group, person, fee)
        body: dict[str, Any] = {}
        if valid_from is not None:
            body["valid_from"] = valid_from.isoformat()
        if valid_to is not None:
            body["valid_to"] = valid_to.isoformat()
        elif clear_valid_to:
            body["valid_to"] = None
        for key, value in (("amount", amount), ("exempt", exempt), ("remark", remark)):
            if value is not None:
                body[key] = value
        if dry_run:
            return plan(person_id=pid, entry=found, would_change=body)
        return done(
            fee=await call(ctx, group, "PATCH", f"{PEOPLE}/{pid}/fees/{found['id']}", body=body)
        )

    @server.tool(annotations=DELETE)
    async def delete_register_person_fee(
        ctx: Context,
        person: PersonArg,
        fee: Annotated[str, Field(description="UUID of the entry or the name of its fee kind")],
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Remove a fee from a person (needs mitglieder.beitraege). With dry_run=true (default)
        it only shows the entry."""
        pid, found = await fee_row(ctx, group, person, fee)
        if dry_run:
            return plan(person_id=pid, would_delete=found)
        await call(ctx, group, "DELETE", f"{PEOPLE}/{pid}/fees/{found['id']}")
        return done(deleted=found)

    @server.tool(annotations=READ)
    async def get_register_person_bank(
        ctx: Context, person: PersonArg, group: GroupArg = None
    ) -> Any:
        """Read the bank data of a person (needs mitglieder.beitraege): payment method, masked
        IBAN hint (never the IBAN), BIC, holder, mandate reference and days, mandate state. The
        mandate is the one for the club itself, mandates has those for further legal entities."""
        pid = await person_id(ctx, group, person)
        return await call(ctx, group, "GET", f"{PEOPLE}/{pid}/bank")

    @server.tool(annotations=WRITE)
    async def update_register_person_bank(
        ctx: Context,
        person: PersonArg,
        payment_method: Annotated[
            str | None,
            Field(pattern="^(direct_debit|transfer|cash)$", description="Payment method"),
        ] = None,
        bic: Annotated[str | None, Field(max_length=20)] = None,
        holder_name: Annotated[str | None, Field(max_length=100)] = None,
        mandate_reference: Annotated[str | None, Field(max_length=35)] = None,
        mandate_date: Annotated[
            date | None, Field(description="Day the mandate was signed")
        ] = None,
        mandate_first_used: date | None = None,
        mandate_last_used: date | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the bank data of a person except the IBAN (needs mitglieder.beitraege): the
        IBAN is typed on the sheet of the person and never passes through the assistant. Fields
        left out stay. With dry_run=true (default) it only says what would change."""
        pid = await person_id(ctx, group, person)
        given = {
            "payment_method": payment_method,
            "bic": bic,
            "holder_name": holder_name,
            "mandate_reference": mandate_reference,
            "mandate_date": mandate_date.isoformat() if mandate_date else None,
            "mandate_first_used": mandate_first_used.isoformat() if mandate_first_used else None,
            "mandate_last_used": mandate_last_used.isoformat() if mandate_last_used else None,
        }
        body = {k: v for k, v in given.items() if v is not None}
        if dry_run:
            return plan(person_id=pid, would_change=body)
        return done(bank=await call(ctx, group, "PATCH", f"{PEOPLE}/{pid}/bank", body=body))

    @server.tool(annotations=WRITE)
    async def update_register_person_mandate(
        ctx: Context,
        person: PersonArg,
        legal_entity: Annotated[
            str,
            Field(
                max_length=200,
                description="Who the mandate was given to, by name or books_id (see "
                "get_register_fee_settings)",
            ),
        ],
        mandate_reference: Annotated[str | None, Field(max_length=35)] = None,
        mandate_date: Annotated[
            date | None, Field(description="Day the mandate was signed")
        ] = None,
        mandate_first_used: date | None = None,
        mandate_last_used: date | None = None,
        group: GroupArg = None,
        dry_run: DryRunArg = True,
    ) -> dict[str, Any]:
        """Change the SEPA mandate a person gave to one legal entity of the club, e.g. its friends'
        association (needs mitglieder.beitraege). The account stays that of the bank data. Fields
        left out stay. With dry_run=true (default) it only says what would change."""
        pid = await person_id(ctx, group, person)
        books = await books_id(ctx, group, legal_entity)
        body = {"mandate_reference": mandate_reference} if mandate_reference is not None else {}
        for name, day in (
            ("mandate_date", mandate_date),
            ("mandate_first_used", mandate_first_used),
            ("mandate_last_used", mandate_last_used),
        ):
            if day is not None:
                body[name] = day.isoformat()
        if not body:
            raise refuse(422, "Es ist nichts zu ändern.")
        if dry_run:
            return plan(person_id=pid, books_id=books, would_change=body)
        path = f"{PEOPLE}/{pid}/bank/mandates/{books}"
        return done(bank=await call(ctx, group, "PATCH", path, body=body))
