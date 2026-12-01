# SPDX-License-Identifier: AGPL-3.0-or-later
"""Locust scenarios of the load test (#189), started by loadtest/run.sh.

Four kinds of users, chosen on the command line by class name:

- ``Musician`` logs in through the Dex form like a browser and reads: score list, search, detail,
  downloads of single parts (with ``Range``, as PDF viewers ask), setlists and "Meine Mappe".
- ``AppClient`` is the native app: a token from the password grant at Dex, then ``/api/v1/me``,
  the offline sync with its cursor, the score list and downloads.
- ``Editor`` is a Notenwart who uploads PDFs to the import (web form with the CSRF header), now
  and then a forScore setlist export (#390), compares a forScore backup with the stock (#391) in
  the browser (upload, check again) and through the API with a token (read, dry run), and as the
  board opens the statistics page with its charts (#373).
- ``InventoryKeeper`` is an Inventarwart: inventory start page, area lists with search, item
  details, sizes and maintenance in the browser, and the offline sync of the inventory with a
  token, as the scanner of the app does.
- ``LoginStorm`` only logs in, again and again, for the login peak of #143 (around 300 logins a
  minute with five users and the default pacing of one second).

Data comes from ``data.json`` of the seed (``LOADTEST_DATA``), the password from
``LOADTEST_PASSWORD`` and the API client from ``LOADTEST_APP_CLIENT`` and
``LOADTEST_APP_SECRET``. Locust's image has no PDF library, the uploads are written by hand;
the forScore export ``forscore.4ss`` and backup ``forscore.4sb`` come from the seed, next to
``data.json``.
"""

import datetime
import html
import json
import os
import random
import re
import time
import uuid
from pathlib import Path
from urllib.parse import urljoin, urlsplit

from locust import HttpUser, between, constant_pacing, task

DATA_FILE = Path(os.environ.get("LOADTEST_DATA", "/loadtest/out/data.json"))
DATA = json.loads(DATA_FILE.read_text())
# Written by the seed; an older output directory without it skips the forScore upload
FORSCORE_EXPORT = DATA_FILE.with_name("forscore.4ss")
FORSCORE_BACKUP = DATA_FILE.with_name("forscore.4sb")
PASSWORD = os.environ.get("LOADTEST_PASSWORD", "tutti-loadtest")
DEX_URL = os.environ.get("LOADTEST_DEX_URL", "http://dex:5556/dex")
APP_CLIENT = os.environ.get("LOADTEST_APP_CLIENT", "tutti-app")
APP_SECRET = os.environ.get("LOADTEST_APP_SECRET", "")
# Seconds between two logins of one LoginStorm user
LOGIN_PACING = float(os.environ.get("LOADTEST_LOGIN_PACING", "1"))
SEARCH_WORDS = ["Marsch", "Polka", "Walzer", "Probe", "Linde", "Beispiel", "Takt", "Suite"]
USERS = DATA["users"]
EDITORS = [user for user in USERS if user["editor"]]
KEEPERS = [user for user in USERS if user.get("inventory")]
INVENTORY_PATHS = [
    "instruments",
    "uniforms",
    "sheet-music",
    "technology",
    "event-equipment",
    "other",
]
INVENTORY_WORDS = ["Trompete", "Jacke", "Hose", "Tuba", "Lautsprecher", "Ständer", "Lager 2"]
FORM_ACTION = re.compile(r'<form[^>]*action="([^"]+)"', re.IGNORECASE)
CSRF_HEADER = re.compile(r'"X-CSRF-Token":\s*"([^"]+)"')
# Hidden field of the forScore comparison that carries the packed backup to the next step
SOURCE_FIELD = re.compile(r'name="source" value="([^"]+)"')
# Upload size of the import; real parts are larger, the point is the path, not the bandwidth
UPLOAD_PAGES = 2


def upload_pdf(text: str, pages: int = UPLOAD_PAGES) -> bytes:
    """Writes a small PDF with a text layer, so the import recognises the instrument.

    :param text: Header of every page, e.g. ``Trompete 1``.
    :param pages: Number of pages.
    :return: The PDF; a random comment makes every upload a new file.
    """
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{4 + 2 * page} 0 R" for page in range(pages))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode())
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    for page in range(pages):
        stream = (
            f"BT /F1 20 Tf 72 770 Td ({text}) Tj ET BT /F1 10 Tf 72 740 Td (Seite {page + 1}) Tj ET"
        )
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * page} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n{stream}\nendstream".encode())
    output = bytearray(f"%PDF-1.4\n% {uuid.uuid4().hex}\n".encode())
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(output)
    output += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for offset in offsets:
        output += f"{offset:010d} 00000 n \n".encode()
    trailer = f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n"
    output += trailer.encode()
    return bytes(output)


def password_token(client, person: dict) -> str:  # noqa: ANN001 (Locust session)
    """Gets an access token for the API with the password grant at Dex.

    :param client: HTTP session of the Locust user.
    :param person: Test user of ``data.json``.
    :return: The access token, empty when Dex refused.
    """
    response = client.post(
        f"{DEX_URL}/token",
        data={
            "grant_type": "password",
            "username": person["email"],
            "password": PASSWORD,
            "scope": "openid profile email",
        },
        auth=(APP_CLIENT, APP_SECRET),
        name="dex: token",
    )
    if not response.ok:
        return ""
    body = response.json()
    # The app sends its access token; Dex signs it as a JWT with the client as audience
    return body.get("access_token") or body.get("id_token", "")


def sync_pages(client, path: str, name: str, token: str, cursor: str | None) -> str | None:  # noqa: ANN001
    """Runs one offline sync: all pages since the cursor, as the app does.

    :param client: HTTP session of the Locust user.
    :param path: Path of the changes endpoint.
    :param name: Name in the statistics.
    :param token: Access token.
    :param cursor: Cursor of the last sync, ``None`` for a full sync.
    :return: The new cursor, ``None`` after a failure so the next sync starts over.
    """
    params = {"since": cursor} if cursor else {}
    while True:
        response = client.get(
            path, params=params, headers={"Authorization": f"Bearer {token}"}, name=name
        )
        if not response.ok:
            return None
        body = response.json()
        if not body["has_more"]:
            return body["cursor"]
        params = {"since": body["cursor"]}


class WebUser(HttpUser):
    """Base of the users that log in with the browser flow and keep the session cookie."""

    abstract = True
    person: dict
    # Not "group": Locust 2.47 defines a read-only User.group property (#368)
    group_data: dict
    slug: str

    def choose(self) -> dict:
        """Picks the test user this Locust user plays.

        :return: Entry of ``data.json``.
        """
        return random.choice(USERS)

    def on_start(self) -> None:
        """Takes a test user and logs in."""
        self.person = self.choose()
        self.slug = self.person["group"]
        self.group_data = DATA["groups"][self.slug]
        self.log_in()

    def log_in(self) -> bool:
        """Runs the login like a browser: app, Dex form, password, back to the app.

        :return: Whether the app accepted the login.
        """
        self.client.cookies.clear()
        with self.client.get(
            f"/auth/login?next=/g/{self.slug}/scores", name="login: form", catch_response=True
        ) as response:
            match = FORM_ACTION.search(response.text)
            if response.status_code != 200 or match is None:
                response.failure(f"no login form ({response.status_code})")
                return False
            action = urljoin(response.url, html.unescape(match.group(1)))
        with self.client.post(
            action,
            data={"login": self.person["email"], "password": PASSWORD},
            name="login: submit",
            catch_response=True,
        ) as response:
            # After the callback the app sends the browser to the remembered page
            landed = urlsplit(response.url).path
            if response.status_code != 200 or landed != f"/g/{self.slug}/scores":
                response.failure(f"login ended at {response.url} ({response.status_code})")
                return False
        return True

    def page(self, path: str, name: str, **kwargs):  # noqa: ANN201 (Locust response)
        """Requests a page of the app without following redirects.

        Without a valid session the app sends the browser to the login; following that redirect
        would count the Dex form as a fast answer of the page. Such an answer is a failure, and the
        user logs in again.

        :param path: Path below the app.
        :param name: Name in the statistics.
        :param kwargs: Further arguments of ``requests``.
        :return: The response.
        """
        with self.client.get(
            path, name=name, allow_redirects=False, catch_response=True, **kwargs
        ) as response:
            if response.is_redirect and "/auth/login" in response.headers.get("location", ""):
                response.failure("session lost, redirected to the login")
                self.log_in()
            return response

    def score_set(self) -> dict:
        """Picks a score set of the own group.

        :return: Entry with ``id`` and ``files``.
        """
        return random.choice(self.group_data["score_sets"])


class Musician(WebUser):
    """A member who reads and downloads parts in the browser."""

    weight = 10
    wait_time = between(2, 8)

    @task(5)
    def score_list(self) -> None:
        """Opens the score list."""
        self.page(f"/g/{self.slug}/scores", name="/g/[slug]/scores")

    @task(3)
    def search(self) -> None:
        """Searches the score list as the htmx field does."""
        self.page(
            f"/g/{self.slug}/scores",
            params={"q": random.choice(SEARCH_WORDS)},
            headers={"HX-Request": "true"},
            name="/g/[slug]/scores?q",
        )

    @task(4)
    def detail(self) -> None:
        """Opens the detail page of a score set."""
        self.page(f"/g/{self.slug}/scores/{self.score_set()['id']}", name="/g/[slug]/scores/[id]")

    @task(3)
    def download(self) -> None:
        """Loads the start of a part like a PDF viewer that reads ranges."""
        score_set = self.score_set()
        self.page(
            f"/g/{self.slug}/scores/{score_set['id']}/files/{random.choice(score_set['files'])}",
            headers={"Range": "bytes=0-65535"},
            name="/g/[slug]/scores/[id]/files/[file]",
        )

    @task(1)
    def setlists(self) -> None:
        """Opens the setlists."""
        self.page(f"/g/{self.slug}/setlists", name="/g/[slug]/setlists")

    @task(1)
    def repertoire(self) -> None:
        """Opens the repertoire folders (#408) and sometimes a table of contents as PDF.

        "Meine Mappe" below also picks the folders, its downloads then start with the contents.
        """
        self.page(f"/g/{self.slug}/repertoire", name="/g/[slug]/repertoire")
        # Only repertoire folders have a table of contents; .get keeps older seed files working
        folders = self.group_data.get("repertoire", [])
        if folders and random.random() < 0.2:
            setlist_id = random.choice(folders)
            self.page(
                f"/g/{self.slug}/setlists/{setlist_id}/toc.pdf",
                name="/g/[slug]/setlists/[id]/toc.pdf",
            )

    @task(1)
    def overview(self) -> None:
        """Opens the start page of the score archive with its live figures."""
        self.page(f"/g/{self.slug}/music", name="/g/[slug]/music")

    @task(1)
    def folder(self) -> None:
        """Opens "Meine Mappe" of a setlist and sometimes downloads it as one PDF."""
        if not self.group_data["setlists"]:
            return
        setlist_id = random.choice(self.group_data["setlists"])
        self.page(f"/g/{self.slug}/folder/{setlist_id}", name="/g/[slug]/folder/[id]")
        if random.random() < 0.3:
            response = self.page(
                f"/g/{self.slug}/folder/{setlist_id}/download",
                name="/g/[slug]/folder/[id]/download",
            )
            self.follow_export(response)

    @task(1)
    def folder_forscore(self) -> None:
        """Loads "Meine Mappe" as forScore setlist, mostly without PDFs, sometimes with (#392)."""
        if not self.group_data["setlists"]:
            return
        setlist_id = random.choice(self.group_data["setlists"])
        pdfs = random.random() < 0.3
        response = self.page(
            f"/g/{self.slug}/folder/{setlist_id}/forscore.4ss",
            params={"pdfs": "true" if pdfs else "false"},
            name=f"/g/[slug]/folder/[id]/forscore.4ss?pdfs={str(pdfs).lower()}",
        )
        self.follow_export(response)

    @task(1)
    def folder_update(self) -> None:
        """Loads only the pieces new in a folder since a day, as forScore with PDFs (#408).

        That is the small update after a full export; the setlist of the whole folder follows
        without PDFs (``folder_forscore``).
        """
        if not self.group_data["setlists"]:
            return
        setlist_id = random.choice(self.group_data["setlists"])
        since = (datetime.date.today() - datetime.timedelta(days=30)).isoformat()
        self.page(
            f"/g/{self.slug}/folder/{setlist_id}",
            params={"since": since},
            name="/g/[slug]/folder/[id]?since",
        )
        response = self.page(
            f"/g/{self.slug}/folder/{setlist_id}/forscore.4ss",
            params={"pdfs": "true", "since": since},
            name="/g/[slug]/folder/[id]/forscore.4ss?pdfs=true&since",
        )
        self.follow_export(response)

    def follow_export(self, response) -> None:  # noqa: ANN001 (Locust response)
        """Follows a download that went to the worker (#408): polls its page, then loads it.

        A large folder answers with a redirect to the progress page; a Mappe of the load-test
        seed stays below 30 MB, so this mostly measures the case where nothing is queued.

        :param response: Response of the download, a ``303`` for a queued job.
        """
        location = response.headers.get("location", "") if response is not None else ""
        if response is None or response.status_code != 303 or "/exports/" not in location:
            return
        for _ in range(30):
            page = self.page(
                location,
                name="/g/[slug]/folder/[id]/exports/[id]",
                headers={"HX-Request": "true"},
            )
            if page is None or "/file" in page.text:
                break
            time.sleep(2)
        self.page(f"{location}/file", name="/g/[slug]/folder/[id]/exports/[id]/file")


class Editor(WebUser):
    """A Notenwart who uploads PDFs to the import and looks at the statistics as the board."""

    weight = 1
    wait_time = between(20, 60)

    token = ""

    def choose(self) -> dict:
        """Picks a Notenwart.

        :return: Entry of ``data.json``.
        """
        return random.choice(EDITORS)

    def on_start(self) -> None:
        """Logs in with the browser and gets a token for the API of the forScore comparison."""
        super().on_start()
        self.token = password_token(self.client, self.person)

    @task(3)
    def upload(self) -> None:
        """Opens the import page and uploads one PDF with the CSRF token of the page."""
        page = self.page(f"/g/{self.slug}/admin/imports", name="/g/[slug]/admin/imports")
        match = CSRF_HEADER.search(page.text)
        if match is None:
            return
        self.client.post(
            f"/g/{self.slug}/admin/imports",
            files={"files": ("Trompete 1.pdf", upload_pdf("Trompete 1"), "application/pdf")},
            headers={"X-CSRF-Token": match.group(1), "HX-Request": "true"},
            name="POST /g/[slug]/admin/imports",
        )

    @task(1)
    def upload_forscore(self) -> None:
        """Uploads the forScore setlist export: a draft setlist and one job per PDF (#390)."""
        if not FORSCORE_EXPORT.exists():
            return
        page = self.page(f"/g/{self.slug}/admin/imports", name="/g/[slug]/admin/imports")
        match = CSRF_HEADER.search(page.text)
        if match is None:
            return
        self.client.post(
            f"/g/{self.slug}/admin/imports",
            files={"files": ("Lasttest.4ss", FORSCORE_EXPORT.read_bytes(), "application/gzip")},
            headers={"X-CSRF-Token": match.group(1), "HX-Request": "true"},
            name="POST /g/[slug]/admin/imports (forScore)",
        )

    @task(1)
    def compare_forscore(self) -> None:
        """Uploads the forScore backup to the comparison and checks again with a setlist (#391).

        Only the dry run: confirming would fill the same fields again and add a setlist each time.
        """
        if not FORSCORE_BACKUP.exists():
            return
        page = self.page(f"/g/{self.slug}/admin/forscore", name="/g/[slug]/admin/forscore")
        match = CSRF_HEADER.search(page.text)
        if match is None:
            return
        csrf = {"X-CSRF-Token": match.group(1)}
        review = self.client.post(
            f"/g/{self.slug}/admin/forscore",
            files={
                "file": ("Lasttest.4sb", FORSCORE_BACKUP.read_bytes(), "application/octet-stream")
            },
            headers=csrf,
            name="POST /g/[slug]/admin/forscore",
        )
        source = SOURCE_FIELD.search(review.text)
        if source is None:
            return
        self.client.post(
            f"/g/{self.slug}/admin/forscore/check",
            data={"source": html.unescape(source.group(1)), "setlist": "0"},
            headers=csrf,
            name="POST /g/[slug]/admin/forscore/check",
        )

    @task(1)
    def compare_forscore_api(self) -> None:
        """Reads the forScore backup through the API and runs the comparison dry (#391).

        The second call takes JSON only, as the MCP server sends it with ``call_api``.
        """
        if not FORSCORE_BACKUP.exists() or not self.token:
            return
        headers = {"Authorization": f"Bearer {self.token}"}
        read = self.client.post(
            f"/api/v1/g/{self.slug}/forscore-sync/read",
            files={
                "file": ("Lasttest.4sb", FORSCORE_BACKUP.read_bytes(), "application/octet-stream")
            },
            headers=headers,
            name="POST /api/v1/g/[slug]/forscore-sync/read",
        )
        if read.status_code != 200:
            return
        body = read.json()
        self.client.post(
            f"/api/v1/g/{self.slug}/forscore-sync",
            json={"source": body["source"], "library": body["library"], "setlists": [0]},
            headers=headers,
            name="POST /api/v1/g/[slug]/forscore-sync",
        )

    @task(1)
    def statistics(self) -> None:
        """Opens the statistics page, which counts the charts of all modules live (#373)."""
        self.page(f"/g/{self.slug}/admin/stats", name="/g/[slug]/admin/stats")


class AppClient(HttpUser):
    """The native app: bearer token, offline sync and downloads."""

    weight = 3
    wait_time = between(5, 20)
    token = ""
    cursor: str | None = None

    def on_start(self) -> None:
        """Takes a test user and gets a token with the password grant."""
        self.person = random.choice(USERS)
        self.slug = self.person["group"]
        self.group_data = DATA["groups"][self.slug]
        self.token = password_token(self.client, self.person)

    def api(self, path: str, name: str, **kwargs):  # noqa: ANN201 (Locust response)
        """Calls the API with the token.

        :param path: Path below the app.
        :param name: Name in the statistics.
        :param kwargs: Further arguments of ``requests``.
        :return: The response.
        """
        headers = {"Authorization": f"Bearer {self.token}", **kwargs.pop("headers", {})}
        return self.client.get(path, headers=headers, name=name, **kwargs)

    @task(1)
    def me(self) -> None:
        """Reads the own user and groups, as the app does on start."""
        self.api("/api/v1/me", "/api/v1/me")

    @task(4)
    def sync(self) -> None:
        """Syncs the score archive, the first call in full, then with the cursor."""
        self.cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/changes",
            "/api/v1/g/[slug]/changes",
            self.token,
            self.cursor,
        )

    @task(2)
    def scores(self) -> None:
        """Lists the score sets."""
        self.api(f"/api/v1/g/{self.slug}/scores", "/api/v1/g/[slug]/scores")

    @task(3)
    def download(self) -> None:
        """Downloads one part completely, as the app does for offline use."""
        score_set = random.choice(self.group_data["score_sets"])
        self.api(
            f"/api/v1/g/{self.slug}/scores/{score_set['id']}/files/"
            f"{random.choice(score_set['files'])}",
            "/api/v1/g/[slug]/scores/[id]/files/[file]",
        )


class LoginStorm(WebUser):
    """Logs in again and again: the morning before a concert when everybody opens the app."""

    weight = 1
    wait_time = constant_pacing(LOGIN_PACING)

    def on_start(self) -> None:
        """Takes a test user without logging in yet."""
        self.person = self.choose()
        self.slug = self.person["group"]
        self.group_data = DATA["groups"][self.slug]

    @task
    def login(self) -> None:
        """Logs in as another test user each time."""
        self.person = self.choose()
        self.slug = self.person["group"]
        self.log_in()


class InventoryKeeper(WebUser):
    """An Inventarwart: lists, details, sizes and maintenance, and the scanner's offline sync."""

    weight = 1
    wait_time = between(5, 15)
    token = ""
    cursor: str | None = None

    def choose(self) -> dict:
        """Picks an Inventarwart.

        :return: Entry of ``data.json``.
        """
        return random.choice(KEEPERS)

    def on_start(self) -> None:
        """Logs in with the browser and gets a token for the scanner."""
        super().on_start()
        self.token = password_token(self.client, self.person)

    @task(2)
    def start_page(self) -> None:
        """Opens the start page of the inventory with its live figures."""
        self.page(f"/g/{self.slug}/inventory", name="/g/[slug]/inventory")

    @task(4)
    def area_list(self) -> None:
        """Opens the list of an area, sometimes with a search as the htmx field sends it."""
        path = random.choice(INVENTORY_PATHS)
        if random.random() < 0.5:
            self.page(f"/g/{self.slug}/inventory/{path}", name="/g/[slug]/inventory/[area]")
        else:
            self.page(
                f"/g/{self.slug}/inventory/{path}",
                params={"q": random.choice(INVENTORY_WORDS)},
                headers={"HX-Request": "true"},
                name="/g/[slug]/inventory/[area]?q",
            )

    @task(4)
    def detail(self) -> None:
        """Opens the detail page of an item."""
        if not self.group_data["items"]:
            return
        item = random.choice(self.group_data["items"])
        self.page(
            f"/g/{self.slug}/inventory/{item['path']}/{item['id']}",
            name="/g/[slug]/inventory/[area]/[id]",
        )

    @task(1)
    def sizes(self) -> None:
        """Opens the sizes of the uniforms."""
        self.page(f"/g/{self.slug}/inventory/sizes", name="/g/[slug]/inventory/sizes")

    @task(1)
    def maintenance(self) -> None:
        """Opens the maintenance overview."""
        self.page(f"/g/{self.slug}/inventory/maintenance", name="/g/[slug]/inventory/maintenance")

    @task(2)
    def sync(self) -> None:
        """Syncs the inventory for scanning without a network."""
        self.cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/inventory/changes",
            "/api/v1/g/[slug]/inventory/changes",
            self.token,
            self.cursor,
        )
