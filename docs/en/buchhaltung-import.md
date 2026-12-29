# Bringing in the books of another program

Under Administration → "Accounting" → "Import" (rights `buchhaltung.einrichten` and `buchhaltung.buchen`) the club takes over the books of its old program: money accounts, ledger accounts, cost centers, fiscal years, balances, and all bookings. After that the old years are in the journal, the search, and the reports, and the annual report compares with the year before.

The import takes an Excel file with a fixed structure, described here. For Commusic a script writes it.

1. Set up the accounting before you import: the month the fiscal year begins in and the money accounts that still exist. If the club charged VAT in old years, enter the VAT status of those years as well. Without it the amounts come in gross and without VAT.
2. Try the import in a test installation only the club can reach first, or back up the database before (see [Backup and updates](sicherung-und-updates.md)). It cannot be undone: bookings taken over are booked and can only be reversed.
3. Upload the file. Tutti does not change anything yet, it shows what it would write.
4. Assign what money accounts, ledger accounts, and cost centers stand for, and confirm.

Several clubs, such as the main club and its supporting association, keep separate books and need a file each. In a shared account you create them under "Separate accounting" (see [Features](funktionen.md)) and import each file in the group that leads these books.

## What the import does

- **All or nothing:** As long as something is open, nothing is written. Tutti does not store the file.
- **Only empty years:** Bookings go into fiscal years without bookings that are neither closed nor locked. Tutti creates the missing years, also those between the old ones and today, so that no gap remains. The years stay open. You can lock and close them yourself afterwards.
- **Numbers:** Each booking gets a number from Tutti in the order of the file (`2023-0001`). The old document number is kept at the booking and can be searched. It has no receipt in Tutti, the reason given there is "Taken over from …, document …".
- **Balances:** Tutti adds up the opening balance and the bookings of each money account and compares them with the balances of the file. If something does not fit, the review page names year, account, and both amounts. You can correct the file or explicitly choose "Take over anyway": the year then starts with the opening balance of the file, and Tutti computes the closing balance from the bookings. An opening balance already entered in Tutti stays.
- **VAT:** If the club charged VAT on that day, Tutti computes the tax from the tax rate of the row. If it was a small business, the gross amount comes in without tax.
- **Old accounts:** If the club already has a chart of accounts, the review page suggests archiving new ledger accounts and cost centers afterwards. They stay in the reports but are no longer offered for new bookings. If another part of the old books follows later, the review page assigns it to the same accounts.
- **Retention:** The review page names years that no longer have to be kept. Leave them out if the club does not need them.

The audit log and the history name the import and who did it.

## From Commusic

The script `scripts/commusic.py` from the [repository](https://github.com/tutti-verein/tutti) reads the database of Commusic, an Access file (`Verein….mdb`) that is `Datenbank.zip` in the backup. It is the same script as for the [members](mitglieder-import.md#from-commusic) and writes both in one run. It runs on your computer, does not need Access, and sends nothing to the network.

```bash
uv run --only-group commusic python scripts/commusic.py /path/to/Datenbank.zip --ziel /path/to/folder --buchungen-ab 2016
```

`--buchungen-ab` is the first year whose bookings are taken over. Without it all of them come. The first year begins with the balances Commusic has stored for it.

The result is `buchungen.xlsx`. Commusic keeps each year as a client of its own. The script joins the years of a club, by the following client, the name, or equal balances. If the database holds the books of several clubs, there is one file per club with its name.

| From Commusic | becomes in Tutti |
|---|---|
| Document with splits | booking with one line per split |
| Financial account a booking starts from | money account. The script guesses from the name whether it is a bank or a cash box |
| Booking between two financial accounts | transfer |
| Booking on an opening account | opening balance |
| Income and expense account | ledger account with its tax area |
| Event | cost center, equal names of several years are one |
| Cancellation document | booking with the opposite sign, as in Commusic |

If an account number was given to another money account later, the later one gets a suffix (`1000-2`). What the script cannot decide is listed in `pruefen.xlsx` on the sheet "Buchungen", such as a closing balance that does not fit the bookings. Delete the folder after the import.

## The workbook

An Excel file (`.xlsx`) with the following sheets, at most 20,000 rows in total. The first row holds the headers. The names of sheets and columns are fixed and German, upper and lower case, spaces, and the order of the columns do not matter. Unknown sheets and columns stay out, the review page names them. Write days as a date or as `DD.MM.YYYY`, amounts in euros with at most two decimal places.

### Geldkonten

Money accounts: bank accounts and cash boxes, also the dissolved ones.

| Column | Required | Content |
|---|---|---|
| `Konto` | yes | number in the old program, up to 20 characters |
| `Name` | yes | name, up to 100 characters |
| `Art` | no | `Bank`, `Kasse` (cash), `PayPal`, or `Sonstiges` (other). Empty = `Sonstiges` |

If the club already has money accounts in Tutti, you choose for each account of the file which one it is or whether it is new. Two accounts of the file cannot be the same money account.

### Sachkonten

Ledger accounts.

| Column | Required | Content |
|---|---|---|
| `Konto` | yes | number in the old program, up to 20 characters. It must not be a money account as well |
| `Name` | yes | name, up to 100 characters |
| `Art` | yes | `Einnahme` (income), `Ausgabe` (expense), `Anschaffung` (acquisition), `Durchlaufend` (transitory), or `Umsatzsteuer` (VAT) |
| `Bereich` | no | usual area: `Ideell`, `Vermögensverwaltung`, `Zweckbetrieb`, or `Wirtschaftlicher Geschäftsbetrieb` |

Each ledger account is added or stands for one that already exists in Tutti. Several old ones may stand for the same one. New ones get their old number, filled up with zeros to the length of the chart of accounts, or the next free one.

### Anfangsbestände

What a money account held at the beginning and at the end of a fiscal year. At least the first year is needed, otherwise each account begins with 0. With all years Tutti checks each of them.

| Column | Required | Content |
|---|---|---|
| `Jahr` | yes | calendar year the fiscal year begins in |
| `Geldkonto` | yes | number from the sheet `Geldkonten` |
| `Anfangsbestand` | yes | opening balance |
| `Endbestand` | no | closing balance. Empty = not compared |

### Buchungen

Bookings: any number of sheets whose name begins with `Buchungen`, such as `Buchungen 2023`. The date of a booking tells its fiscal year.

| Column | Required | Content |
|---|---|---|
| `Beleg` | no | document number in the old program. Rows with the same number, the same day, and the same money account are one booking |
| `Datum` | yes | day of the payment |
| `Geldkonto` | yes | number from the sheet `Geldkonten` |
| `Betrag` | yes | gross amount, positive for money that comes in, negative for money that goes out |
| `Sachkonto` | yes, except for transfers | number from the sheet `Sachkonten` |
| `Umbuchung auf` | only for transfers | the other money account. A negative amount goes there, a positive one comes from there |
| `Bereich` | no | as on the sheet `Sachkonten`. Empty = area of the ledger account. If that has none either, the import stays open |
| `Steuersatz` | no | percent, `19` or `7` |
| `Kostenstelle` | no | cost center, such as the name of the event |
| `Text` | no | text of the booking |
| `Zahlungspartner` | no | name of the payer or payee |
| `Bemerkung` | no | text of the single row |

Rows without an amount stay out, the review page tells how many.

## Through the API

The same works with `POST /api/v1/g/<slug>/accounting/import/analyze` and `…/apply`, see [API](api/endpunkte.md#post-apiv1gslugaccountingimportanalyze). An assistant on the MCP server cannot upload files and therefore cannot import.
