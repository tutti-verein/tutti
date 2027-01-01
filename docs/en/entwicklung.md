# Development

Prerequisites: [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env
make dev
```

`make dev` starts Postgres and Dex in Docker, runs the migrations, and starts the app at <http://localhost:8000> (if the port is taken it uses the next free one up to 8019 and prints it on start, see [Several environments](#several-environments-per-worktree)). Dex replaces PocketID locally; the test users and their groups are defined in [dev/dex.yaml](../../dev/dex.yaml). `admin@tutti.test` is app admin and, after `make seed`, a member of all demo groups (Beispielstadt, Musterhausen and the English Exampleton Community Band). `editor@tutti.test` is music librarian in the Stadtkapelle Beispielstadt.

| Command | Purpose |
|---|---|
| `make seed` | Create demo data (for development and demo only): two fictitious groups (plus the friends' association of the town band with books of its own) with members and instruments, score sets with instrumentation and synthetic parts, setlists, loans, purchase data with receipt, inventory with photos, maintenance, stocktaking, a uniform set, club clothing and sharing, one import awaiting review, and eight weeks of statistics |
| `make test` | Tests against a dedicated test database (`uv run pytest -n <cpus>` in parallel) |
| `make lint` | `uv.lock` up to date, ruff, shellcheck (if installed) and license check of all dependencies |
| `make format` | Format the code |
| `sh scripts/verify.sh` | Full check: start the services, `make lint`, the whole suite in parallel |
| `sh scripts/verify.sh --quick` | Quick check: ruff on the changed Python files and only the tests that belong to them; after changes to test helpers, models, configuration or dependencies a small fixed smoke test is added (`tests/test_app.py`, for a model also the tests of its module), never the whole suite (`--list` only shows the selection). The script starts the services only without `TEST_DATABASE_URL` and with Docker; `VERIFY_WORKERS` sets the worker count (default: up to 8, at most 2 in the container) |
| `make api-schema` | Regenerate the OpenAPI schema of the API |
| `make api-freeze` | Before a release: take the schema over as the released one (`docs/api/openapi-v1-released.json`). If a change breaks installed apps, the command lists it and writes nothing. Preliminary routes (`PRELIMINARY` in `src/tutti/api/contract.py`) stay out |
| `make down` / `make clean` | Stop this environment's Postgres, its data stays / also delete its data under `.data/<environment>/` (Dex keeps running) |

The tests create their database from `template0`. They therefore also run on an old local data directory that was created with the Debian image and now runs in the Alpine image. The dev database itself may sort text differently as a result; `ALTER DATABASE … REFRESH COLLATION VERSION` removes the warning. A fresh data directory with `make seed` is the safe way.

The image can also be built and started locally, on ARM64 as well as x86. Dex is not reachable as `localhost` inside the container, so login does not work there:

```bash
docker compose -f compose.yaml -f compose.dev.yaml up -d --build --wait tutti
```

Afterwards the app responds at <http://127.0.0.1:8001/health>.

Development takes place in a private repository following Git Flow (`feature/*` from `develop`, squash PR, a merge to `main` is a release). Only `main` and the releases appear on GitHub, each as a single commit.

The release notes are grouped by `scripts/release_notes.sh` by the labels of the pull request (or else of the linked issue): `Compat/Breaking`, `Kind/Security`, `Kind/Feature`, `Kind/Enhancement`, `Kind/Bug`, `Kind/Documentation`, `Kind/Testing`. A change without such a label goes under "Other". So set `Kind/*`, and `Compat/Breaking` for changes that are not backwards compatible; for those the release notes of the private repository also quote the first paragraph of the PR description (under "Warum"), on GitHub only the title appears.

Besides `YYYY.MM.N`, each release carries the image tag of its release line (`v1`, see [Updates](sicherung-und-updates.md#updates)). If the next release contains a change with `Compat/Breaking` (at the pull request or at an issue it names with `Fixes` or `Refs`), it starts a new line: raise `RELEASE_LINE` in `src/tutti/build_info.py` by one, once per release. [scripts/release_line.py](../../scripts/release_line.py) checks this before every release.

Real sheet music does not belong in this repository; it is protected by copyright. Tests use synthetic PDFs, examples use fictitious clubs. New dependencies must be AGPL-compatible; `make lint` checks this against [scripts/lint.sh](../../scripts/lint.sh).

## Several environments per worktree

Every worktree is its own environment (#768), so parallel runs do not disturb each other (several agents, `make dev`, `make test` and `make screenshots` at once). The name comes from `TUTTI_ENV`, otherwise from the folder name of the worktree (`sh scripts/dev-env.sh name` shows it). `make dev`, `seed`, `migrate`, `test` and `screenshots` call `scripts/dev-env.sh run` for this, which starts what is missing and sets the values:

- **Postgres per environment:** its own Compose project `tutti-<environment>` with its own network, its own data under `.data/<environment>/pgdata` (uploads under `.data/<environment>/pdfs`). Docker picks the host port freely (`127.0.0.1::5432`), it is read with `docker compose port db 5432`, and `DATABASE_URL` points to it. The network is a plain bridge and not `internal`, because a published port on an internal network would not be reachable from the host; the port is reachable only through 127.0.0.1.
- **Test database named after the environment:** `TEST_DATABASE_URL` ends in `<POSTGRES_DB>_test_<environment>` (the xdist workers append `_gw0` …), so two runs against the same Postgres do not delete each other's databases.
- **App per environment:** the first free port from 8000 to 8019 (`APP_PORT`, `BASE_URL`), kept in `.data/<environment>/app-port`.
- **Shared Dex:** one stack `tutti-dex` (`compose.dex.yaml`, port 5556), started by the first environment and used by all. `dev/dex.yaml` lists a callback URL for every app port from 8000 to 8019, so a login works in every environment. `make dex` starts it alone, `sh scripts/dev-env.sh dex-down` stops it for everyone. A running Dex is never recreated (it keeps sessions in memory); after a change to `dev/dex.yaml`, or when the worktree that started it was deleted, `dex-down` and a new start help.
- **Cleaning up:** `make down` stops only this environment's Postgres, `make clean` also deletes its data. The values of the environment are in `.data/<environment>/env` and take precedence over a `.env`.

**Several environments in one browser:** cookies are per host, not per port, and all environments run on `localhost`. A login in a second environment replaces the session of the first. To be logged in to two environments at once, use a separate browser profile or a private window for each.

**Moving from the old setup:** a still running old stack (project `tutti`, port 5433, Dex on 5556) keeps ports busy: run `docker compose -f compose.yaml -f compose.dev.yaml down` first. No environment uses the old data under `.data/pgdata` any more (a fresh `make seed` recreates it, or move the folder to `.data/<environment>/pgdata`). Nothing listens on port 5433 now: `uv run pytest` without `make test` needs `TEST_DATABASE_URL`, for example from `.data/<environment>/env`.

`sh scripts/verify.sh` starts the environment of the worktree too (only without `TEST_DATABASE_URL` set). The CI stays unchanged, it has its own Postgres.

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
- Keys and raw values are stored, never display texts (#581): a status as `done`, an amount as decimal text (`180.00`), a role or an area as its key. The display translates them into the language of the viewer, in the history through `HistoryKind.present` and, where an event stores changes directly as `{field: [old, new]}` instead of under `changes`, through `HistoryKind.change_text` for the events in `change_events` (#1258, shared helpers in `tutti.history.change_text`), other details of an event through `HistoryKind.event_text` and keys that stay keys in the API through `HistoryKind.labels` (#1265); the page shows names of people only as `tutti.history.people` allows, amounts through `tutti.stored_text.amount_text`. Where a text with a fixed frame has to be stored (hint lines in setlists), it is stored in German from an `N_` template and the display recognizes the template (`translated_template`). The audit log of roles stores role names and permission keys as a list in `role_audit_log.detail_data` (#586); `log_detail` writes the text in the language of the viewer, the API the German text; older entries keep their German text in `detail`. More keys instead of texts (#586): the level of an inventory grant as `read`/`issue`/`write` and the whole inventory as a missing category, an anonymised recipient as `anonymised`, a person deleted from the card index as `deleted_person` (`tutti.history.anonymous`), the reason of a stocktaking as `inventory-count:<day as ISO date>` (`inventar/retire_reason.py`), the unit "Stück" in a stocktaking stays "Stück" and the display translates it (`shown_unit`). Older entries with German labels are not migrated: the display maps known German labels to their key (`stored_label`) and shows anything unknown unchanged. The API keeps returning the German labels in the `data` of the history, as before; where new events store raw values, these come as additional fields (stocktaking `counted`: `area`, `location`, `counted`, `expected`, `unit`, `single`).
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

## Start page "For me": blocks of a module

The start page of a group shows the member their own things in blocks (#1365, `src/tutti/home_blocks/`). A module names its blocks in `ModuleSpec.home_blocks` as `HomeBlock`:

- `key`: stable identifier, unique across all modules. It is part of the saved layout and of the API and never changes.
- `label`, `icon`: heading (with `_l`) and the name of a Bootstrap Icons icon without prefix.
- `position`: place in the default order (lower first, so far 10 to 60 in steps of ten).
- `permission`: the permission the block needs. Without it or with the module switched off the block is missing.
- `build(db, ctx)`: returns at most `LIMIT` (5) entries `HomeEntry` and the number of all. A fixed number of queries, never one per entry (`tests/test_home_module_blocks.py` counts them).
- `more_path`: page below `/g/<slug>` with the whole list.
- `counted`: `False` when the block only offers something and the heading should show no number (folder).

Tasks need no block of their own: the core gathers them from `ModuleSpec.personal_tasks` in the block `tasks`. When a module already shows a task in a block of its own (signatures), it sets `PersonalTask.own_block`, so the task is not listed twice.

The layout per member is stored in `Membership.home_prefs` (JSONB, `NULL` is the default, format in `home_blocks/layout.py`) and changed only through `home_blocks/service.py`. The API returns the same blocks with `GET /api/v1/g/{slug}/mine/blocks`, see the [API](api/endpunkte.md).

## Tiles of a module (for the apps)

`GET /api/v1/g/{slug}/overview` tells the apps every page a member may open, as tiles sorted by area. On the web this was the start page until #1365. A module registers them in its `ModuleSpec` (`src/tutti/modules/`):

- `overview_areas`: the headings of the module as `OverviewArea(key, title, icon, order)`. `key` is stable and unique, `icon` is the name of a Bootstrap Icons icon without prefix, `order` the position (lower first). The core brings the areas "For me", "Loans", "Address book" and "More".
- `tiles`: the tiles as `OverviewTile(label, path, permission, icon, description, area, key)`. `path` lies below `/g/<slug>`, `area` names the `key` of the area, `key` is the stable identifier of the tile (the apps recognize tiles by it, it never changes). Without `permission` every member sees the tile as long as they may read the module.
- `personal_tiles`: tiles that depend on the member's own data (for example issued equipment). Without `area` they appear under "For me".

Only tiles of enabled modules for which the member has the right are shown. Areas without a visible tile are left out. The titles come in the language of the request, the icons as names that the apps map to symbols of their own, see the [API](api/endpunkte.md). The texts of the tiles are German in the code and translated through the `.po` files.

**Setting per person (#672).** Every member can reorder and hide tiles through the API. The layout is stored as lists of the stable keys in `Membership.overview_prefs` (JSONB, `NULL` is the default; format and validation in `src/tutti/overview_prefs.py`) and changed only through `src/tutti/overview_edit.py` (`save_layout`, `reset_layout`); `overview_sections(db, ctx, include_hidden=False)` applies it, with `include_hidden=True` (edit mode, API) hidden tiles stay as `OverviewLink.hidden`. Insertion rule (`merge_order`): keys of the saved list come first in their order, unknown ones drop out; every missing key (new module, new tile) goes directly behind its predecessor in the default order, or to the very front if it is the first there. That is why the key promise of tiles matters: whoever changes a `key` loses the layout. Permissions are never part of the layout, they are checked before ordering. The API writes with `PUT` and `DELETE /api/v1/g/{slug}/overview/preferences` (404 without membership, 422 for malformed keys).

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

Tests run against Postgres: `TEST_DATABASE_URL` (set in the session container), otherwise the database of the
worktree's environment (`make test`, see [Several environments](#several-environments-per-worktree)). Each xdist worker gets its own database (`<name>_gw0` …), each test a transaction that is rolled
back. Tesseract is missing in the session container; there a substitute reader checks the logic, and the tests with
the real program are skipped.

**Browser tests run in a CI job of their own (#1106).** The tests with Playwright and Chromium
(`tests/test_*_browser.py`, `tests/test_browser_memory.py`: buttons on the phone, print columns, minutes, modal
retry, feedback, memory of a tab) run in CI next to the test job, so it does not take longer. Playwright comes in
the version of `uv.lock` and installs the Chromium that belongs to it. A new browser test needs `browser` in its
file name; the test job leaves out exactly these files. Whoever changes the interface these tests cover also runs
them locally before the PR:

```sh
uv run --group screenshots pytest -q tests/*browser*.py
```

A Chromium must be present (path in `CHROMIUM`, otherwise on the `PATH` or under `PLAYWRIGHT_BROWSERS_PATH`, as for
the [screenshots](#screenshots)). Without Chromium the tests stay skipped locally and report no error.

**No test may be skipped in CI (#1106).** Where a program is missing (Chromium, git, jq, BusyBox, Tesseract), the
tests that need it skip themselves. Locally that is right; in CI it meant that 96 tests ran nowhere. Both test jobs
therefore set `FAIL_ON_SKIP=1`: a skipped test then counts as a failure (`tests/skip_guard.py`). Whoever writes a
test with a new requirement installs it in the job. Exceptions are listed with their reason in `ALLOWED`, today only
the HEIF test, because `pi_heif` cannot encode.

**What runs where:**

| Check | Locally | CI |
|---|---|---|
| Lint (`uv.lock` fits `pyproject.toml`, ruff, shellcheck, licenses) | `make lint`, without shellcheck with a hint | every PR |
| Tests without a browser | `make test` | every PR |
| Browser tests | command above | every PR, job of its own |
| Start the built image: migration, `/health`, login page, demo data | `docker build -t tutti:check . && sh scripts/check_image.sh tutti:check` | every PR, after the image build |
| Migrate a database of the last release with demo data, compare the rows of every table | `scripts/check_migration.py`, see below | every PR to `main`, so before every release |
| Known vulnerabilities in the dependencies (pip-audit over `uv.lock`) | `uv run python scripts/audit_dependencies.py` | daily and when `uv.lock` changes on `develop`, not in the PR |

The image script starts the image with a throwaway Postgres in a Docker network of its own and cleans up afterwards,
also after a failure. A reported vulnerability is fixed with `uv lock --upgrade-package <name>`. If there is
no fix yet and it does not affect Tutti, it goes into `IGNORED` in `scripts/audit_dependencies.py` with the reason. The
exception only counts until a fixed version is out.

**Migration with data (#1215).** The tests only migrate an empty database. `scripts/check_migration.py` creates a
database with demo data with the code of the last release and migrates it with the code of the worktree. Afterwards no
table may have fewer rows, `alembic check` must report no difference, and the app must answer on `/health/ready`.
Whoever writes a migration that changes existing rows best checks this before the PR:

```sh
old=$(git tag | uv run python scripts/check_migration.py --newest-release)
dir=$(mktemp -d) && git archive "$old" | tar -x -C "$dir"
(cd "$dir" && uv sync --frozen --no-dev)
uv run python scripts/check_migration.py "$dir"
```

The database is created on the Postgres of `TEST_DATABASE_URL` (or `--database-url`) and dropped afterwards; the folder
with the old state stays. When a migration renames a table on purpose, it goes into `RENAMED` in the script; when it
loses rows on purpose or is dropped, into `MAY_LOSE_ROWS` with the reason. After the release the entries come out again,
the output reminds of that. The script does not check changed values or tables that the demo seed of the old release
leaves empty; for those the migration needs a test of its own.

Test helpers: fixtures `db_session`, `settings`, `app`, `client` in `tests/conftest.py`; factories
`make_user`, `make_group`, `add_member(…, Role.EDITOR)` (by default gives all default roles, `extra_roles=()` only music librarian, `extra_roles=("board",)` board), `make_score_set`, `make_setlist`, `add_piece_entry`, `make_inventory_item(db, group, name, area=…, number=…, quantity=…, details=…)` in
`tests/factories.py`; `log_in(client, user, settings)` and `sign_session` in `tests/helpers.py`; `FakeIdp`,
`use_fake_idp`, `bearer`, `anonymous` for the API in `tests/api_helpers.py`. PDFs in tests are created with pypdf or
PyMuPDF. Always test routes within a group also with a non-member (404) and a member without permission (403).

Two people at the same moment: `race(factory, first, second)` in `tests/race_helpers.py` lets the second request run into
the open transaction of the first one on a connection of its own and returns what both of them got (#1107). When the
second one does not wait, the test fails: then a lock is missing. See `tests/test_races.py` for examples, also for the
fixture `factory` with a database of its own for every test. Whoever protects a rule with a lock adds a test there.
The order in which rows are locked is in the header of `src/tutti/change_seq.py`; with `then`, `race` checks that two
requests keep to it.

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
- A time limit in a test measures its own computing time (`time.process_time()`), not the clock: under load the process waits, and the limit breaks for no reason (#1121).
- Groups need pytest-xdist 3.9 or later. With 3.8, xdist attached the group to an attribute that pytest 9 no longer reads
  and spread every group across all workers again.

Every test has a time limit of 240 seconds (`pytest-timeout`, `addopts` in `pyproject.toml`). A hanging
test thus ends as a failure with its name and stack trace, instead of CI aborting the whole job (#564).
If a test legitimately needs longer, it gets `@pytest.mark.timeout(<seconds>)` with the reason in a comment
above it; first, though, it is worth looking at why it takes so long (as in #567).

## Test suite runtime

The suite grows with every module, and CI waits for it (the CI job `test`). To keep the runtime from getting out of hand unnoticed, a fixed threshold applies (#663).

**Trigger.** An analysis is due when either of these happens, whichever comes first:

- 250 or more test functions have been added since the last analysis, or
- the pytest step in the `test` job runs longer than 15 minutes (900 s). This is the limit of this repo since #891: even after the analysis the suite takes more than the general 10 minutes. CI warns above this limit with `pytest took … s`; the run stays green.

**Counting.** This command at the repo root gives the number of test functions, counting synchronous and asynchronous ones:

```bash
grep -rEh '^\s*(async )?def test_' tests --include='*.py' | wc -l
```

**Who triggers it.** When creating a PR, the session compares the number with the "state of the last analysis" in the table below. If the threshold is reached, it creates the issue "Testsuite: Laufzeit analysieren" (`Kind/Testing`, `Priority/Medium`). Like any other issue, it is only worked on once the human has approved it. Whoever finishes the analysis enters the new values in the table.

| Value | State of the last analysis |
|---|---|
| Date | 25.12.2026 (analysis #1017, as of #1289) |
| Test functions | 9,438 in 569 files under `tests/` |
| Collected tests (with parametrization) | 29,404 in the job `test` (29,403 passed, 1 skipped). The browser tests run in their own job `browser` since #1106 |
| Runtime of the `test` job | pytest 363 s (6:03 minutes) with 12 workers in CI, job 7:51 minutes (run on PR #1289 without parallel load); before the analysis 1,024 to 1,133 s. With two jobs at the same time the job takes more than 11 minutes |
| Slowest tests | `test_demo.py::test_reset_deletes_everything_and_seeds_again` 33 s; building the demo seed in `test_seed.py` 30 s (once per run); `test_seed.py::test_the_demo_books_travel_with_the_account` 15 s; `test_register_import.py::test_a_club_of_350_people_is_imported_in_one_go` 14 s; `test_seed_runs.py::test_seed_leaves_the_books_of_a_real_club_alone`, `test_date_limits.py::test_every_day_of_the_api_is_limited` and the setup in `test_loadtest_small_seed.py` about 11 s each; building the world of the route sweeps 8 to 9 s per group |

**Result of analysis #781.** The runtime dropped through five changes: the seed is built only once in the tests (#876), the route sweeps share one app with a cached key instead of a new one per test (#877), PDFs use measured font widths (#878), the test databases run with `synchronous_commit = off` (#879), and xdist groups distribute the work with `--dist loadgroup` (#880). Groups need pytest-xdist 3.9 or later: with 3.8, xdist attached the group to an attribute that pytest 9 no longer reads and spread every group across all workers again.

**Result of analysis #891.** The measurement (21,033 tests, `--durations=80`) shows no single outlier: the 80 slowest calls make up about 700 s of about 4,000 CPU seconds. The time is spread over 21,000 tests, so the runtime grows with the number of tests (about 0.04 s per test with 8 workers). Four repetitions of the same work were found and removed. The gain in CI is small (699 s instead of at least 733 s) and below the variation caused by parallel runs:

- **Migration tests.** Each of the about 50 tests in `test_migration_*.py` migrated an empty database to the revision before its own (5 to 6 s). Now the first test of a file builds that state once as a template database and all others copy it (under 1 s). The tests of a file run in one xdist group on one worker for this (`cached_migration_start` in `tests/conftest.py`).
- **Tests with a database of their own.** `test_factory_reset.py` migrated a new database to the newest revision for each of five tests (6 s). Now `recreate_migrated_database` copies a template built once, and the five tests run in one xdist group. Every file drops its templates at the end (`drop_migration_templates`).
- **OpenAPI schema.** Five tests in three files each generated the schema of the app (6 to 8 s), because the cache of the app is reset before every test. `openapi_paths` in `tests/test_mcp_api_coverage.py` builds it once, and the five tests run in one xdist group.
- **Translations.** The two catalog tests in `test_i18n.py` each read the whole package (8 s); now they share the result, in an xdist group as well.

Not changed: the slowest single tests (`test_demo`, building the seed, the rebuild in `test_factory_reset`) test exactly the expensive path, a substitute would cost coverage. CI also needs about two minutes between lint and the first pytest output that the log does not attribute (Forgejo marks no steps). It is probably the start of the 8 workers, each collecting the 21,000 tests (about 11 s per worker locally), and the setup of one database each; only timestamps in the workflow can tell. The bigger lever is probably the number of workers: the 8 come from a measurement with 1,433 tests, the runner has 32 CPUs (both #1002).

**Result of analysis #1017.** The suite had grown to 26,080 tests, and pytest took 1,024 to 1,133 s. Again there was no single brake: the 25 slowest tests made up 7 %. Four changes to the environment and the setup helped, no test was dropped:

- **More workers.** 12 instead of 8 (#1002). The repo variable `PYTEST_WORKERS` can override the value but is not needed.
- **Bytecode in advance.** The job compiles dependencies, app and migrations once with all CPUs. Before, every worker did that for itself, and about two minutes passed before the first test. This also explains the gap in the log that #891 left open.
- **Standard roles in one statement.** A new group inserted every row of its rights one by one, each with a trigger. Now it is one statement (#1115), 35 instead of 83 ms per group. About 3,400 tests and every real new group benefit.
- **Runners of their own.** The tests run on runners with the label `tutti-test` (#1162), so other jobs take CPUs from them less often.

Still possible, but not needed at this runtime: building the books of the accounting once per module instead of per test (estimated 30 to 35 s) and leaving out the bookings of the load test seed in tests (about 12 s). The limit stays at 15 minutes, because two jobs at the same time take more than 10 minutes.

**Content of the analysis.**

- Evaluate `pytest --durations=50` (in the CI output, or locally with a database of your own for single files).
- Check fixtures with a large setup: seeds, the database world of the route sweep, factories that create many objects.
- Find duplicate tests and expensive paths (PDF generation, seed, password hashes, many requests per test).
- Look at the distribution across workers (`-n "${PYTEST_WORKERS:-12}"`): one very long module holds back a worker while the others wait.

**Improving.** Widen the fixture scope (as with `module_data`), merge tests with the same setup, take cheaper paths (for example build via the database instead of the UI). Coverage stays the same: no test is deleted without an equivalent replacement.
