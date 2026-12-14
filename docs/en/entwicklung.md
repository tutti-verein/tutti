# Development

Prerequisites: [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env
make dev
```

`make dev` starts Postgres and Dex in Docker, runs the migrations, and starts the app at <http://localhost:8000>. Dex replaces PocketID locally; the test users and their groups are defined in [dev/dex.yaml](../../dev/dex.yaml). `admin@tutti.test` is app admin and, after `make seed`, a member of all demo groups (Beispielstadt, Musterhausen and the English Exampleton Community Band). `editor@tutti.test` is music librarian in the Stadtkapelle Beispielstadt.

| Command | Purpose |
|---|---|
| `make seed` | Create demo data (for development and demo only): two fictitious groups with members and instruments, score sets with instrumentation and synthetic parts, setlists, loans, purchase data with receipt, inventory with photos, maintenance, stocktaking, a uniform set, club clothing and sharing, one import awaiting review, and eight weeks of statistics |
| `make test` | Tests against a dedicated test database (`uv run pytest -n <cpus>` in parallel) |
| `make lint` | ruff and license check of all dependencies |
| `make format` | Format the code |
| `sh scripts/verify.sh` | Full check: start the services, `make lint`, the whole suite in parallel |
| `sh scripts/verify.sh --quick` | Quick check: ruff on the changed Python files and only the tests that belong to them; after changes to test helpers, models, configuration or dependencies a small fixed smoke test is added (`tests/test_app.py`, for a model also the tests of its module), never the whole suite (`--list` only shows the selection). The script starts the services only without `TEST_DATABASE_URL` and with Docker; `VERIFY_WORKERS` sets the worker count (default: up to 8, at most 2 in the container) |
| `make api-schema` | Regenerate the OpenAPI schema of the API |

The tests create their database from `template0`. They therefore also run on an old local data directory that was created with the Debian image and now runs in the Alpine image. The dev database itself may sort text differently as a result; `ALTER DATABASE … REFRESH COLLATION VERSION` removes the warning. A fresh data directory with `make seed` is the safe way.

The image can also be built and started locally, on ARM64 as well as x86. Dex is not reachable as `localhost` inside the container, so login does not work there:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait tutti
```

Afterwards the app responds at <http://127.0.0.1:8001/health>.

Development takes place in a private repository following Git Flow (`feature/*` from `develop`, squash PR, a merge to `main` is a release). Only `main` and the releases appear on GitHub, each as a single commit.

The release notes are grouped by `scripts/release_notes.sh` by the labels of the pull request (or else of the linked issue): `Compat/Breaking`, `Kind/Security`, `Kind/Feature`, `Kind/Enhancement`, `Kind/Bug`, `Kind/Documentation`, `Kind/Testing`. A change without such a label goes under "Other". So set `Kind/*`, and `Compat/Breaking` for changes that are not backwards compatible; for those the release notes of the private repository also quote the first paragraph of the PR description (under "Warum"), on GitHub only the title appears.

Real sheet music does not belong in this repository; it is protected by copyright. Tests use synthetic PDFs, examples use fictitious clubs. New dependencies must be AGPL-compatible; `make lint` checks this against [scripts/lint.sh](../../scripts/lint.sh).

## Measuring the hit rate of part recognition

With real archive PDFs (text layer and scans), `scripts/measure_import.py` measures how well part recognition performs:

```sh
uv run python scripts/measure_import.py /path/to/the/pdfs /path/to/expected.csv
```

The expected table is a CSV with semicolons and the columns `datei;seiten;instrument;nummer`, one row per expected part (`seiten` such as `1-3` or `1,2,5`, empty means all pages, `instrument` as name or synonym, `nummer` empty for no number). The script needs the database and, for scans, Tesseract. It prints the hit rate per part and per file type and separates certain from uncertain results: A wrong result that was reported as uncertain is caught by the review form, a wrong one that looked certain has to be fixed. **The PDFs and the table never belong in the repo.**

## Translating

Tutti runs in German and English (#559). German is the source language: texts are written in German in the code and in the templates and are the keys (msgid) of gettext. The English texts live in `src/tutti/locale/en/<bereich>.po`, one file per area (`core`, `admin`, `noten`, `inventar`, `organisation` …), so that simultaneous changes do not hit the same file. `tutti.i18n` reads all files of a language at startup; there is no build step. Which language a request gets is decided in this order by the choice in the user menu (cookie), the browser (`Accept-Language`), and `DEFAULT_LANGUAGE`.

Marking texts:

- Templates: `{{ _("Speichern") }}`, with values `{{ _("%(count)s Stimmen", count=n) }}`, plural with `{{ ngettext("%(num)s Stimme", "%(num)s Stimmen", n) }}`, longer paragraphs with `{% trans name=x %}…{{ name }}…{% endtrans %}`. A percent sign in the text is written as `%%`, because Jinja formats every translation with `%`.
- Python: `from tutti.i18n import _, ngettext` and `_("Text {name}").format(name=…)` at runtime, that is, in functions, routes, and when raising errors. f-strings cannot be translated. Texts created at import time (labels in constants, module descriptions) get `_l("…")` (translated when displayed) or `N_("…")` and `_()` at the point of display. An `_l` value is not a `str`: Use `str()` first when using it as a key, for comparing, sorting, storing, or in JSON and Pydantic.
- Not translated: stored values (database, history, enumeration values), log messages, column names of import and export (CSV, Excel, JSON), names that users assign themselves, and texts that only developers see.
- Keys and raw values are stored, never display texts (#581): a status as `done`, an amount as decimal text (`180.00`), a role or an area as its key. The display translates them into the language of the viewer, in the history through `HistoryKind.present`, amounts through `tutti.stored_text.amount_text`. Where a text with a fixed frame has to be stored (hint lines in setlists), it is stored in German from an `N_` template and the display recognizes the template (`translated_template`). The audit log of roles stores role names and permission keys as a list in `role_audit_log.detail_data` (#586); `log_detail` writes the text in the language of the viewer, the API the German text; older entries keep their German text in `detail`. More keys instead of texts (#586): the level of an inventory grant as `read`/`issue`/`write` and the whole inventory as a missing category, an anonymised recipient as `anonymised` (`tutti.history.anonymous`), the reason of a stocktaking as `inventory-count:<day as ISO date>` (`inventar/retire_reason.py`), the unit "Stück" in a stocktaking stays "Stück" and the display translates it (`shown_unit`). Older entries with German labels are not migrated: the display maps known German labels to their key (`stored_label`) and shows anything unknown unchanged. The API keeps returning the German labels in the `data` of the history, as before; where new events store raw values, these come as additional fields (stocktaking `counted`: `area`, `location`, `counted`, `expected`, `unit`, `single`).
- Texts in JavaScript come from the template that translates them, through `data-` attributes.

Adding English: `uv run python -m tutti.i18n_tools` prints the missing texts as `.po` entries (with `--path src/tutti/<ordner>` only one area), which go into the area's file together with their translation. `tests/test_i18n.py` fails as long as a marked text has no English, a translation no longer has a text in the code (`--unused`), or two files translate the same text differently. Placeholders (`%(name)s`, `{name}`) and markup stay the same in the translation.

English: American spelling, short and matter-of-fact like the German interface, no “please” in buttons. Fixed terms:

| German | English |
|---|---|
| Gruppe, Konto | group, account |
| Mitglied, Mitgliedschaft | member, membership |
| Vorstand | board |
| Rolle, Recht | role, permission |
| Notenwart (Rolle) | music librarian |
| Noten, Notensatz, Stimme | sheet music, score set, part |
| Setlist, Mappe, Meine Mappe | setlist, folder, my folder |
| Instrument, Besetzung | instrument, instrumentation |
| Inventar, Gegenstand, Inventur | inventory, item, stocktaking |
| Ausleihe, ausleihen, Rückgabe, Leihschein | loan, lend, return, loan slip |
| Ausgeben (Inventar), Wartung, Prüftermin | issue, maintenance, inspection date |
| Etikett, Kurzlink | label, short link |
| Organisation, Projekt, Veranstaltung | organization, project, event |
| Arbeitspaket, Aufgabe, Meilenstein, Zeitplan | work package, task, milestone, schedule |
| Checkliste, Vorlage | checklist, template |
| Schichtplan, Schicht, Helfer, Helferkartei, Anfrage | shift plan, shift, helper, helper directory, request |
| Mitbringliste | bring list |
| Verwaltung, Allgemein, Einstellungen | administration, general, settings |
| Protokoll (Verlauf) | history |
| Kontingent | quota |

## Start page: tiles of a module

The overview of a group shows tiles sorted by area. A module registers them in its `ModuleSpec` (`src/tutti/modules/`):

- `overview_areas`: the headings of the module as `OverviewArea(key, title, icon, order)`. `key` is stable and unique, `icon` is the name of a Bootstrap Icons icon without prefix, `order` the position (lower first). The core brings the areas "For me" and "More".
- `tiles`: the tiles as `OverviewTile(label, path, permission, icon, description, area, key)`. `path` lies below `/g/<slug>`, `area` names the `key` of the area, `key` is the stable identifier of the tile (the apps recognize tiles by it, it never changes). Without `permission` every member sees the tile as long as they may read the module.
- `personal_tiles`: tiles that depend on the member's own data (for example issued equipment). Without `area` they appear under "For me".

Only tiles of enabled modules for which the member has the right are shown. Areas without a visible tile are left out. The API returns the same list with `GET /api/v1/g/{slug}/overview` (titles in the language of the request, icons as names that the apps map to symbols of their own), see the [API](api/endpunkte.md). The texts of the tiles are German in the code and translated through the `.po` files.

**Setting per person (#672).** Every member can reorder areas and tiles and hide tiles. The layout is stored as lists of the stable keys in `Membership.overview_prefs` (JSONB, `NULL` is the default; format and validation in `src/tutti/overview_prefs.py`) and changed only through `src/tutti/overview_edit.py` (`save_layout`, `reset_layout`, single steps of the web UI); `overview_sections(db, ctx, include_hidden=False)` applies it, with `include_hidden=True` (edit mode, API) hidden tiles stay as `OverviewLink.hidden`. Insertion rule (`merge_order`): keys of the saved list come first in their order, unknown ones drop out; every missing key (new module, new tile) goes directly behind its predecessor in the default order, or to the very front if it is the first there. That is why the key promise of tiles matters: whoever changes a `key` loses the layout. Permissions are never part of the layout, they are checked before ordering. The API writes with `PUT` and `DELETE /api/v1/g/{slug}/overview/preferences` (404 without membership, 422 for malformed keys).

## Load test

`loadtest/run.sh` (or `make loadtest`) starts a dedicated stack with fictitious groups, several instances behind a load balancer, Dex, and Locust, and measures it in rounds with 1, 2, and 4 instances. It needs Docker and runs on amd64 and arm64, never against a real installation. Structure, options, and results are described in [loadtest/README.md](../../loadtest/README.md).

## Screenshots

The images under `docs/screenshots/` (README and website) are generated from the demo seed, never by hand:

```sh
make screenshots                      # all motifs
make screenshots ARGS="--only noten"  # individual motifs
```

The script `scripts/screenshots.py` creates a throwaway database on the Postgres from `TEST_DATABASE_URL` (or `--database-url`; `DATABASE_URL` is never used), seeds the fictitious groups, starts the app, and captures each motif in light and dark. Prerequisites: uv and an existing Chromium (path in `CHROMIUM`, otherwise on the `PATH` or under `PLAYWRIGHT_BROWSERS_PATH`); Playwright itself comes via the `screenshots` group. The motifs are listed in `MOTIFS`; a new motif needs an entry there and the image. Whoever changes a pictured page or the sidebar recaptures the images in the same PR.

## Tests

Tests run against Postgres: `TEST_DATABASE_URL` (set in the session container), otherwise the database from
`make dev`. Each xdist worker gets its own database (`<name>_gw0` …), each test a transaction that is rolled
back. Tesseract is missing in the session container; there a substitute reader checks the logic, and the tests with
the real program are skipped.

Test helpers: fixtures `db_session`, `settings`, `app`, `client` in `tests/conftest.py`; factories
`make_user`, `make_group`, `add_member(…, Role.EDITOR)` (by default gives all default roles, `extra_roles=()` only music librarian, `extra_roles=("board",)` board), `make_score_set`, `make_setlist`, `add_piece_entry`, `make_inventory_item(db, group, name, area=…, number=…, quantity=…, details=…)` in
`tests/factories.py`; `log_in(client, user, settings)` and `sign_session` in `tests/helpers.py`; `FakeIdp`,
`use_fake_idp`, `bearer`, `anonymous` for the API in `tests/api_helpers.py`. PDFs in tests are created with pypdf or
PyMuPDF. Always test routes within a group also with a non-member (404) and a member without permission (403).

The `app` fixture does not rebuild the app but resets an app built once per worker (#348): state
(`app.state`), routes, and `dependency_overrides` as after `create_app`, then the test's `settings` via
`apply_settings`. A test may replace `app.state.settings` or add a route; the next one sees nothing of it
(`tests/test_shared_app.py`). Middleware keeps the values from the build (upload limit, session cookie,
IdP origin). Whoever needs different values there builds their own app with `create_app(settings)`, like
`tests/test_api_server.py`. Then this applies: Metrics and logging are global, the most recently built app sets them.

Data that is expensive to build is built once per module instead of for every test (#564): the world of the route sweep
(`module_world` in `tests/test_tenant_isolation.py`, also for `tests/test_api_isolation.py`), the demo seed
(`tests/test_seed.py`), and the load-test seed in size `SMALL` (`tests/test_loadtest_small_seed.py`). Such
modules carry the marker `module_data`. Their data lives in one transaction per module
(`module_db_connection`), and each test runs in a savepoint inside it that is rolled back afterwards. So even a
successful POST or DELETE is gone for the next test. Whatever is not in the database is fresh for each test
anyway: `app.state.shared` (caches, rate limits) is rebuilt by `apply_settings`, files live in the
test's directory, for the seeds as a copy of the files written once (`settings_with_copied_files`).
Three rules follow from this:

- New routes and new object types go into `build_world` or `tests/isolation_samples.py`; the world stays built once per
  module. A sweep test may change data, but it only sees the world, not the changes made by another test.
- Module fixtures build their data with `module_data_session`, never with `db_session`, otherwise they would be rolled back
  after the first test.
- A test that needs an empty database, calls the seed itself several times or in a broken way, or seeds a different size
  does not belong in a module with `module_data` (`tests/test_seed_runs.py`, `tests/test_loadtest.py`). The
  not yet committed rows of the module transaction lock their unique keys; a second
  connection in the same module would wait for them.

**Distribution over the workers (#781).** `pyproject.toml` sets `--dist loadgroup` (only effective with `-n`, the CI line
stays unchanged). Without groups, xdist spreads the tests of a file across all workers, and each one builds the module data
itself: the demo seed, for example, up to eight times. With `loadgroup`, everything marked `xdist_group` runs on one worker, and the data
is built once per group. xdist orders the units of work by size and starts the largest groups first, which
shortens the tail at the end. Rules:

- Every module with `module_data` gets `pytest.mark.xdist_group("<module name>")` in `pytestmark` (today `test_seed`,
  `test_loadtest_small_seed`, `test_loadtest_keeper_seed`, `test_module_export`, `test_module_export_rights`,
  `test_table_export_ausschuss`, `test_table_export_organisation`).
- Modules that are too large (route sweep: `test_api_isolation`, `test_tenant_isolation`, over 2,000 tests per file) are spread by
  `pytest_collection_modifyitems` in `tests/conftest.py` over `SPLIT_MODULE_GROUPS` groups (4) by hash of the test ID:
  the world is built four times per file instead of eight, and the work stays distributed. A new huge module goes
  there instead of being grouped as a whole.
- Groups need pytest-xdist 3.9 or later. With 3.8, xdist attached the group to an attribute that pytest 9 no longer reads
  and spread every group across all workers again.

Every test has a time limit of 120 seconds (`pytest-timeout`, `addopts` in `pyproject.toml`). A hanging
test thus ends as a failure with its name and stack trace, instead of CI aborting the whole job (#564).
If a test legitimately needs longer, it gets `@pytest.mark.timeout(<seconds>)` with the reason in a comment
above it; first, though, it is worth looking at why it takes so long (as in #567).

## Test suite runtime

The suite grows with every module, and CI waits for it (the CI job `test`). To keep the runtime from getting out of hand unnoticed, a fixed threshold applies (#663).

**Trigger.** An analysis is due when either of these happens, whichever comes first:

- 250 or more test functions have been added since the last analysis, or
- the pytest step in the `test` job runs longer than 10 minutes (CI then prints the warning `pytest took … s`; the run stays green).

**Counting.** This command at the repo root gives the number of test functions, counting synchronous and asynchronous ones:

```bash
grep -rEh '^\s*(async )?def test_' tests --include='*.py' | wc -l
```

**Who triggers it.** When creating a PR, the session compares the number with the "state of the last analysis" in the table below. If the threshold is reached, it creates the issue "Testsuite: Laufzeit analysieren" (`Kind/Testing`, `Priority/Medium`). Like any other issue, it is only worked on once the human has approved it. Whoever finishes the analysis enters the new values in the table.

| Value | State of the last analysis |
|---|---|
| Date | 14.12.2026 (analysis #781) |
| Test functions | 6,398 in 325 files under `tests/` |
| Collected tests (with parametrization) | 17,441 (17,360 passed, 81 skipped) |
| Runtime of the `test` job | pytest 524 s (8:44 minutes) with 8 workers in CI (run on PR #880); before the analysis 655 to 708 s, with the warning above 10 minutes |
| Slowest tests | `test_demo.py::test_reset_deletes_everything_and_seeds_again` about 50 s; building the demo seed in `test_seed.py` about 37 s (once per run); three tests in `test_factory_reset.py` 15 to 17 s each; setup in `test_loadtest_small_seed.py` about 16 s; `test_shift_pdf.py::test_a_day_too_full_for_a4_runs_on_with_the_note` and `test_seed_runs.py::test_failed_import_keeps_the_rest_of_the_demo` about 14.5 s each; building the world of the route sweeps about 15 s per group |

**Result of analysis #781.** The runtime dropped through five changes: the seed is built only once in the tests (#876), the route sweeps share one app with a cached key instead of a new one per test (#877), PDFs use measured font widths (#878), the test databases run with `synchronous_commit = off` (#879), and xdist groups distribute the work with `--dist loadgroup` (#880). Groups need pytest-xdist 3.9 or later: with 3.8, xdist attached the group to an attribute that pytest 9 no longer reads and spread every group across all workers again.

**Content of the analysis.**

- Evaluate `pytest --durations=50` (in the CI output, or locally with a database of your own for single files).
- Check fixtures with a large setup: seeds, the database world of the route sweep, factories that create many objects.
- Find duplicate tests and expensive paths (PDF generation, seed, password hashes, many requests per test).
- Look at the distribution across workers (`-n "${PYTEST_WORKERS:-8}"`): one very long module holds back a worker while the others wait.

**Improving.** Widen the fixture scope (as with `module_data`), merge tests with the same setup, take cheaper paths (for example build via the database instead of the UI). Coverage stays the same: no test is deleted without an equivalent replacement.
