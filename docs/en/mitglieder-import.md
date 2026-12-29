# Bringing in members from another program

The import of the member records is under Administration → "Import" (rights `mitglieder.einrichten` and `mitglieder.bearbeiten`). It has three parts that run in this order:

1. **Lists:** create the people, with address, contacts, and what holds today. The lists may look the way the old program writes them, you assign the columns on the page. Details are in [Features](funktionen.md#member-records).
2. **History:** adds what was before and what else belongs to the person. For this there is a workbook with a fixed structure, described here.
3. **Photos:** a ZIP file, each picture is named after the member number (`12.jpg`).

Each part shows a report first and writes only after you confirm. Everything can be repeated: the same file a second time changes nothing. Try the import with real data in a test installation first that only the club can reach, or back up the database before (see [Backup and updates](sicherung-und-updates.md)). Importing a few thousand rows can take up to a minute, keep the page open until then. Tutti does not store the files. Delete them on your side too after the import, they hold personal data.

## From Commusic

The lists Commusic itself writes only show today. There is more in its database, an Access file (`Verein….mdb`). In the backup of Commusic it is `Datenbank.zip`. The script `scripts/commusic.py` from the [repository](https://github.com/tutti-verein/tutti) turns it into the files for all three parts. It runs on your computer, needs no Access, and sends nothing to the network. Its output is German.

1. Install [uv](https://docs.astral.sh/uv/) and download the repository.
2. Run in the folder of the repository:

   ```bash
   uv run --only-group commusic python scripts/commusic.py /path/to/Datenbank.zip --ziel /path/to/folder --letzter-einzug 2026-03-15
   ```

   `--letzter-einzug` is the day on which the club last collected fees by direct debit. If Commusic has a day in the field “Mandat letzte Benutzung” (last use of the mandate) of a person, that day counts instead. The field is often empty. Without either, mandates older than 36 months count as expired.

3. Look at `pruefen.xlsx` if the file is there. It names what the script cannot decide and therefore leaves out, such as impossible days and invalid IBANs, and also people entered twice, former members with an area that is still open, and notes of former members that may hold contact or bank data.
4. Import one after the other `mitglieder.xlsx` under "Lists", `geschichte.xlsx` under "History", and `fotos.zip` under "Photos".

| From Commusic | becomes in Tutti |
|---|---|
| number of the person | member number. People who are in the member records already need the same number first |
| Aktives and Förderndes Mitglied | `Aktiv` and `Passiv/Fördernd`, other statuses keep their name |
| Besetzung | instruments. You assign collective names such as "Trompete / Flügelhorn" on the review page |
| Memo, Zusätze, Titel, and Tätigkeit | note |
| fees with an amount | fee kind without a first day, you choose that on the review page |

Whoever has no running status any more counts as former and becomes `Ausgetreten` on the day after the last entry, the deceased become `Verstorben` on the day of their death. Both come with periods, honours, qualifications, note, and photo, but without address, contacts, fees, and bank data. The script does not convert music, inventory, and logs. If the club also keeps its books in Commusic, it writes `buchungen.xlsx` as well, see [Bringing in the books of another program](buchhaltung-import.md#from-commusic).

Only your user may read the files, and the output of the script names only numbers. Delete the folder after the import.

## The workbook of the history

An Excel file (`.xlsx`) with one sheet per subject, or one CSV file per sheet that has the name of the sheet (`Zeiträume.csv`). Up to 2,000 rows per sheet and 5,000 in total are possible. Spread a larger subject over several CSV files of the same name in separate runs. The first row holds the headers, every further row says exactly one thing about one person. Leave out the sheets you do not need. The names of the sheets and columns are fixed and German; case, spaces, and the order of the columns do not matter.

Every sheet needs the column `Mitgliedsnummer` (member number). With it Tutti finds the person, who has to be in the member records already. With the optional columns `Nachname` (last name) and `Vorname` (first name) Tutti also checks that the number belongs to the right person: when the name does not fit, the row stays out and stands in the report. Write days as a date or as `DD.MM.YYYY`.

### Angaben (details)

Marital status, wedding day, and a note.

| Column | Required | Content |
|---|---|---|
| `Familienstand` | no | marital status, free text |
| `Hochzeitstag` | no | wedding day |
| `Notiz` | no | note, up to 500 characters per cell. Spread a longer note over several rows of the same person, Tutti joins them |

### Zeiträume (periods)

Statuses, areas, functions, and instruments, also the ones that have ended.

| Column | Required | Content |
|---|---|---|
| `Art` | yes | `Status`, `Bereich` (area), `Funktion` (function), or `Instrument` |
| `Wert` | yes | name in the value list, for example `Aktiv` |
| `Von` | no | first day, empty = unknown |
| `Bis` | no | last day, empty = still running |
| `Zählt für Ehrungen` | no | counts for honours: `ja` or `nein`, only for a status. Empty = as usual for the status |
| `Bemerkung` | no | remark, up to 255 characters |

Whoever left or died gets a period with the matching status (`Ausgetreten`, `Verstorben`) that starts on the first day after. When another status, an area, or a function still runs beside it in Tutti or in the workbook, the leaving stays out and the report names the contradiction. The same goes when the leaving would end fees in Tutti, own ones or ones paid for others: end them first.

### Ehrungen (honours)

| Column | Required | Content |
|---|---|---|
| `Ehrung` | yes | name of the honour |
| `Verliehen am` | yes | day it was awarded, not in the future |
| `Anlass` | no | occasion, for example `Jahreskonzert` |
| `Verliehen von` | no | awarded by `Verein` (club), `Verband` (association), or `Kreis` (district), only for an honour that Tutti creates |
| `Bemerkung` | no | remark, up to 255 characters |

Honours that are created have no rule. After how many years they fall due, you enter at the honour afterwards.

### Qualifikationen (qualifications)

| Column | Required | Content |
|---|---|---|
| `Qualifikation` | yes | name in the value list |
| `Erworben am` | no | day it was obtained, empty = unknown |
| `Gültig bis` | no | valid until |
| `Bemerkung` | no | remark, up to 255 characters |

### Beziehungen (relations)

| Column | Required | Content |
|---|---|---|
| `Beziehung` | yes | what the **other** person is to this one, for example `Elternteil` (parent) or `Kind` (child) |
| `Andere Mitgliedsnummer` | yes | member number of the other person |

One row per pair is enough. A relation that the workbook tells from both sides is created once.

### Beiträge (fees)

Only with the right `mitglieder.beitraege`, otherwise the sheet stays out.

| Column | Required | Content |
|---|---|---|
| `Beitragsart` | yes | name of the fee kind |
| `Betrag` | no | euros, for example `25,00`. Required when Tutti does not have the fee kind yet |
| `Befreit` | no | exempt: `ja` or `nein` |
| `Von` | no | first day. Empty = the day you choose on the page |
| `Bis` | no | last day |
| `Bemerkung` | no | remark, up to 255 characters |

For fees without a first day the page suggests 1 January of the next year, so no charges arise for the past. A new fee kind gets the amount that most of its rows have.

### Bankdaten (bank data)

Only with the right `mitglieder.beitraege`, otherwise the sheet stays out. Without `DATA_ENCRYPTION_KEY` (see [Configuration](konfiguration.md)) bank data are locked.

| Column | Required | Content |
|---|---|---|
| `Zahlungsart` | no | payment method: `Lastschrift` (direct debit), `Überweisung` (transfer), or `Bar` (cash) |
| `IBAN` | no | required when a mandate is given |
| `BIC` | no | |
| `Kontoinhaber` | no | account holder |
| `Mandatsreferenz` | no | mandate reference, unique for each legal entity |
| `Mandat vom` | no | day of the signature |
| `Mandat zuletzt genutzt` | no | day of the last collection with the old program, needs `Mandat vom` |
| `Rechtsträger` | no | legal entity the mandate was given to, such as the friends' association, spelled as under "Separate accounting". Empty for the club itself |

A person has one account. Bank data that are in Tutti already stay. A mandate expires 36 months after the last collection. So enter for older mandates when the last collection was, otherwise the day of the signature counts. The report marks expired mandates, Tutti collects nothing with them.

When somebody pays the club and its friends' association, every mandate gets a row of its own. Both are for the same account, so the IBAN is enough in one of them. A second row with another account stays out, and so does one with a legal entity Tutti does not know.

## What the report shows

- **Assign names:** when Tutti does not know a name, the import creates it unless you choose something else. It does not create instruments and relation types, they wait for your choice. Tutti remembers your choice for the next time.
- **Rows that do not fit:** rows without a matching person and cells that cannot be read, with sheet and row.
- **Left out:** what is not imported, with the reason. What Tutti says always wins. The import fills empty fields of periods, qualifications, and details, such as a missing start. Where something differs, the report names the fields, and nothing is changed.
- **Will be imported:** all new entries per person.

The API does the same with `/api/v1/g/<slug>/register/import/history/analyze` and `…/apply`, see [API](api/endpunkte.md#post-apiv1gslugregisterimporthistoryanalyze).
