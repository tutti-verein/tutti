# SPDX-License-Identifier: AGPL-3.0-or-later
"""Locust scenarios of the load test (#189), started by loadtest/run.sh.

Five kinds of users, chosen on the command line by class name:

- ``Musician`` logs in through the Dex form like a browser and reads: score list, search, detail,
  downloads of single parts (with ``Range``, as PDF viewers ask), setlists and "Meine Mappe", the
  plans of the organisation module with the schedule as Gantt chart and now and then its PDF
  (#446) and "Meine Aufgaben", where they tick an own task off and on again (#444) and now and
  then print their info sheet (#607), and the
  checklists of a project, where they tick an own item off and on (#447), and the contact list
  of the group, without phone numbers (#449), the page "Kalender-Abo" and, as a calendar app
  would, the feed behind a secret link with ``If-None-Match`` (#604).
- ``AppClient`` is the native app: a token from the password grant at Dex, then ``/api/v1/me``,
  the overview tiles (#668), the blocks of "Für mich" (#1365), the offline sync with its
  cursor, the score list, downloads, the loan terms (#419) and the lines to sign on the slip
  (#420), the tasks of a project with its schedule (#446) and "Meine Aufgaben" with a tick (#444),
  the checklists of a project and a tick on an own checklist item (#447), the notes, review,
  documents (with a download) and contacts of a project (#449), and the offline sync of the
  planning with a cursor of its own (#451).
- ``Editor`` is a Notenwart who uploads PDFs to the import (web form with the CSRF header), now
  and then a forScore setlist export (#390), compares a forScore backup with the stock (#391) in
  the browser (upload, check again) and through the API with a token (read, dry run), as the
  board opens the statistics page with its charts (#373), and opens the templates of the
  organisation module with the preview of a project, in the browser and through the API (#448),
  and the card index of helpers with the request list of a project, where it answers a request
  through the API (#542), and the material and setlists of a project with the reservation form,
  in the browser and through the API, where the app reads the reservations of an item (#453),
  and the feedback of a project (#620): the page with filters, a quick entry as htmx sends it
  and, like the app, the list and an entry captured offline with ``client_id``, sent twice;
  both entries are deleted again, so a long run stays below the limit of a project,
  and the info sheets of a project with preview, print page and PDF, also through the API (#607),
  and tries a bulk action of the member records as a dry run (#712).
- ``InventoryKeeper`` is an Inventarwart: inventory start page, area lists with search, item
  details, maintenance, the loan terms (#419), the receipt of a return (#423) and the own
  equipment in the browser, and with a token the offline sync of the inventory, as the scanner of
  the app does, the receipt through the API and, like the app, the confirmation of receipt and
  loan terms of items issued to themself (#421) and now and then a report of damage to one of
  them (#425). It also opens the open loans per person (#433), the overview and the page of a
  member or of a recipient without an account (anchor loan), in the browser and through the API,
  and prints the combined slip (#434) of such a person and of its own loans, both ways too.
  It opens the page to issue several items at once with a few reserved clothing parts chosen
  and issues them through the API, then takes them back one by one (#435). It opens a stock of
  ties that is partly out, issues a few of its units through the API and takes part of them back
  (#483).
- ``CommitteeMember`` holds the standard role "committee" (#590) and opens the start page of
  the committee module in the browser and its info route through the API with a token. The role
  includes ``ausschuss.vorlagen``, so it also opens the setup pages (rubrics, templates, line-up)
  and their API lists (#593), the pages "Termine" and "Geburtstage" and their API lists (#596),
  its own tasks and the shared list "Alle meine Aufgaben" (#597), the overview and the search of
  the minutes through the API with changing words, one with a typo and one for a year (#600).
  It also opens the start page and the info route of the member records (#708), which the
  committee role may read.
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
# Words the minutes of the committee talk about (#600); the search looks for them
COMMITTEE_TERMS = DATA.get("committee_terms") or ["Beschluss"]
EDITORS = [user for user in USERS if user["editor"]]
KEEPERS = [user for user in USERS if user.get("inventory")]
COMMITTEE = [user for user in USERS if user.get("committee")]
INVENTORY_PATHS = [
    "instruments",
    "clothing",
    "office-supplies",
    "technology",
    "event-equipment",
    "other",
]
# Cuts of the clothing parts in the seed (#493)
CUTS = ["Herren", "Damen", "Unisex", "Kinder"]
INVENTORY_WORDS = ["Trompete", "Jacke", "Hose", "Tuba", "Lautsprecher", "Ständer", "Lager 2"]
FORM_ACTION = re.compile(r'<form[^>]*action="([^"]+)"', re.IGNORECASE)
CSRF_HEADER = re.compile(r'"X-CSRF-Token":\s*"([^"]+)"')
# Hidden field of the forScore comparison that carries the packed backup to the next step
SOURCE_FIELD = re.compile(r'name="source" value="([^"]+)"')
# Quick tick of an own task on "Meine Aufgaben" (#444)
# Link to the own info sheet of a project on "Meine Aufgaben" (#607)
MY_INFO_SHEET = re.compile(
    r'href="(/g/[^"/]+/organisation/mine/info-sheet\.pdf\?project_id=[0-9a-f-]+)"'
)
MY_TASK_STATUS = re.compile(r'hx-post="(/g/[^"/]+/organisation/mine/[0-9a-f-]+/status)"')
# Tick of a checklist item on its page or on "Meine Aufgaben" (#447)
CHECKLIST_CHECK = re.compile(
    r'hx-post="(/g/[^"/]+/organisation/(?:mine/)?checklist-items/[0-9a-f-]+/check)"'
)
# Entry of the feedback list, its id for the clean-up after a quick entry (#620)
FEEDBACK_EDIT = re.compile(r"/organisation/feedback/([0-9a-f-]{36})/edit")
# Link to the page of a person in the overview "Nach Person" (#433)
PERSON_LINK = re.compile(r'href="(/g/[^/"]+/loans/people/(?:members|loans)/[0-9a-f-]+)"')
# Link to the page of a meeting in the list of committee meetings (#594)
MEETING_LINK = re.compile(r'href="(/g/[^/"]+/committee/meetings/[0-9a-f-]{36})"')
TOPIC_LINK = re.compile(r'href="(/g/[^/"]+/committee/topics/[0-9a-f-]{36})"')
# Link to a regulation in the list of the regulations (#752)
BYLAW_LINK = re.compile(r'href="(/g/[^/"]+/committee/satzung/[0-9a-f-]{36})"')
# Token and items of the page to keep the minutes: the autosave sends the token as a header (#595)
MINUTES_CSRF = re.compile(r'data-csrf="([^"]+)"')
MINUTES_ITEM = re.compile(r'data-item-id="([0-9a-f-]{36})" data-version="(\d+)"')
# Loan kind of inventory items, for the issue of several at once (#435)
ITEM_KIND = "inventar.item"
# Upload size of the import; real parts are larger, the point is the path, not the bandwidth
UPLOAD_PAGES = 2
# Share of schedule visits that also download the PDF (#446); people print it for a meeting
PDF_SHARE = 0.2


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

    @task(1)
    def organisation(self) -> None:
        """Opens the start page of the organisation module, which members read (#441)."""
        self.page(f"/g/{self.slug}/organisation", name="/g/[slug]/organisation")

    @task(1)
    def projects(self) -> None:
        """Lists the projects of the group and opens one, as members read the plans (#443)."""
        self.page(f"/g/{self.slug}/organisation/projects", name="/g/[slug]/organisation/projects")
        if self.group_data["projects"]:
            self.page(
                f"/g/{self.slug}/organisation/projects/{random.choice(self.group_data['projects'])}",
                name="/g/[slug]/organisation/projects/[id]",
            )

    @task(1)
    def timeline(self) -> None:
        """Opens the schedule of a project as Gantt chart, now and then as PDF (#446)."""
        if not self.group_data["projects"]:
            return
        base = f"/g/{self.slug}/organisation/projects/{random.choice(self.group_data['projects'])}"
        self.page(f"{base}/timeline", name="/g/[slug]/organisation/projects/[id]/timeline")
        if random.random() < PDF_SHARE:
            self.page(
                f"{base}/timeline.pdf", name="/g/[slug]/organisation/projects/[id]/timeline.pdf"
            )

    @task(1)
    def calendar(self) -> None:
        """Opens "Kalender-Abo" and fetches a calendar link of the group like a calendar app (#604).

        The feed ignores the session, the token is the key. A calendar sends the ETag of its last
        copy; every other fetch here does too, so the 304 path is measured next to the full feed.
        """
        self.page(f"/g/{self.slug}/profile/calendar", name="/g/[slug]/profile/calendar")
        tokens = self.group_data.get("calendar_tokens") or []
        if not tokens:
            return
        path = f"/calendar/{random.choice(tokens)}.ics"
        response = self.client.get(path, name="/calendar/[token].ics")
        etag = response.headers.get("etag")
        if etag and random.random() < 0.5:
            self.client.get(
                path,
                name="/calendar/[token].ics (304)",
                headers={"If-None-Match": etag},
            )

    @task(1)
    def open_tasks(self) -> None:
        """Opens "Alle offenen Aufgaben", the tasks of all projects by person (#444)."""
        self.page(f"/g/{self.slug}/organisation/tasks", name="/g/[slug]/organisation/tasks")

    @task(1)
    def my_tasks(self) -> None:
        """Opens "Meine Aufgaben" and ticks one of the own tasks off and on again (#444); now
        and then it prints the own info sheet of a project (#607).

        The tick goes as htmx sends it, the row comes back; opening it again keeps the data as
        it was for the next round.
        """
        page = self.page(f"/g/{self.slug}/organisation/mine", name="/g/[slug]/organisation/mine")
        sheets = MY_INFO_SHEET.findall(page.text)
        if sheets and random.random() < 0.2:
            # The own info sheet of a project with duties (#607)
            self.page(random.choice(sheets), name="/g/[slug]/organisation/mine/info-sheet.pdf")
        csrf = CSRF_HEADER.search(page.text)
        found = MY_TASK_STATUS.findall(page.text)
        if csrf is None or not found:
            return
        url = random.choice(found)
        headers = {"X-CSRF-Token": csrf.group(1), "HX-Request": "true"}
        for state in ("done", "open"):
            self.client.post(
                url,
                data={"status": state, "view": "mine"},
                headers=headers,
                name="POST /g/[slug]/organisation/mine/[id]/status",
            )

    @task(1)
    def contacts(self) -> None:
        """Opens the contact list and a contact, names and roles only for members (#449)."""
        self.page(f"/g/{self.slug}/organisation/contacts", name="/g/[slug]/organisation/contacts")
        if self.group_data["contacts"]:
            self.page(
                f"/g/{self.slug}/organisation/contacts/{random.choice(self.group_data['contacts'])}",
                name="/g/[slug]/organisation/contacts/[id]",
            )

    @task(1)
    def checklist(self) -> None:
        """Opens a checklist and ticks an item it may tick off and on again (#447).

        The tick goes as htmx sends it, the row comes back; an item ticked by the seed is open
        afterwards, so the share of ticked items shrinks over a long run, which does not change the
        load.
        """
        if not self.group_data["checklists"]:
            return
        page = self.page(
            f"/g/{self.slug}/organisation/checklists/{random.choice(self.group_data['checklists'])}",
            name="/g/[slug]/organisation/checklists/[id]",
        )
        csrf = CSRF_HEADER.search(page.text)
        found = CHECKLIST_CHECK.findall(page.text)
        if csrf is None or not found:
            return
        url = random.choice(found)
        name = (
            "POST /g/[slug]/organisation/mine/checklist-items/[id]/check"
            if "/mine/" in url
            else "POST /g/[slug]/organisation/checklist-items/[id]/check"
        )
        headers = {"X-CSRF-Token": csrf.group(1), "HX-Request": "true"}
        for checked in ("true", "false"):
            self.client.post(
                url,
                data={"checked": checked, "view": "checklist"},
                headers=headers,
                name=name,
            )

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
    def setlist_history(self) -> None:
        """Opens the history part of a setlist, as the detail page loads it (#853)."""
        if not self.group_data["setlists"]:
            return
        setlist_id = random.choice(self.group_data["setlists"])
        self.page(
            f"/g/{self.slug}/setlists/{setlist_id}/history",
            name="/g/[slug]/setlists/[id]/history",
        )

    @task(1)
    def print_view(self) -> None:
        """Opens the print view of a setlist for the musicians, with the recording links (#530)."""
        if not self.group_data["setlists"]:
            return
        setlist_id = random.choice(self.group_data["setlists"])
        self.page(
            f"/g/{self.slug}/setlists/{setlist_id}/print?variante=musiker&aufnahmen=1",
            name="/g/[slug]/setlists/[id]/print",
        )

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
    def my_part_requests(self) -> None:
        """Looks how far the own requests for printed parts are (#1467)."""
        self.page(f"/g/{self.slug}/part-requests/mine", name="/g/[slug]/part-requests/mine")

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
    books_cursor: str | None = None
    claims_cursor: str | None = None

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
    def part_requests(self) -> None:
        """Works through the printed parts musicians need and prints a few (#1467)."""
        self.page(f"/g/{self.slug}/part-requests", name="/g/[slug]/part-requests")
        self.page(
            f"/g/{self.slug}/part-requests?sort=piece&which=all", name="/g/[slug]/part-requests"
        )
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/part-requests"
        answer = self.client.get(base, headers=headers, name="/api/v1/g/[slug]/part-requests")
        rows = answer.json()["items"] if answer.ok else []
        ids = [row["id"] for row in rows if row["files"]][:10]
        if ids:
            self.client.get(
                f"{base}/print.pdf",
                params={"request_ids": ids},
                headers=headers,
                name="/api/v1/g/[slug]/part-requests/print.pdf",
            )

    @task(1)
    def register_bulk_periods(self) -> None:
        """Tries the bulk action of the card index as a dry run, so nothing changes (#712).

        It needs ``mitglieder.bearbeiten``, which the board holds and the committee lacks.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        people = self.client.get(
            f"{base}/people",
            params={"sort": "name"},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = people.json().get("items", []) if people.ok else []
        values = self.client.get(
            f"{base}/values",
            params={"kind": "status"},
            headers=headers,
            name="/api/v1/g/[slug]/register/values",
        )
        statuses = [v for v in values.json() if not v["archived"]] if values.ok else []
        if not rows or not statuses:
            return
        self.client.post(
            f"{base}/people/bulk-periods",
            json={
                "action": "assign",
                "kind": "status",
                "person_ids": [row["id"] for row in rows[:20]],
                "value_id": statuses[0]["id"],
                "dry_run": True,
            },
            headers=headers,
            name="/api/v1/g/[slug]/register/people/bulk-periods",
        )

    @task(1)
    def accounting(self) -> None:
        """Opens the pages of the accounting and reads its API (#691 to #705, #1004)."""
        self.page(f"/g/{self.slug}/accounting", name="/g/[slug]/accounting")
        # The second books of the account, of its friends' association (#1390)
        if friends := self.group_data.get("friends"):
            self.page(f"/g/{friends}/accounting", name="/g/[slug]/accounting")
        journal = f"/g/{self.slug}/accounting/entries"
        self.page(journal, name="/g/[slug]/accounting/entries")
        self.page(
            f"{journal}?year=all&q=Partner&without_document=1",
            name="/g/[slug]/accounting/entries (search)",
        )
        # A name, an exact and a rough amount: every kind of term reads other columns
        term = random.choice(("Partner 7", "49.90", "~50"))
        self.page(
            f"/g/{self.slug}/accounting/search?q={term}", name="/g/[slug]/accounting/search?q="
        )
        self.page(f"/g/{self.slug}/accounting/documents", name="/g/[slug]/accounting/documents")
        self.page(f"/g/{self.slug}/accounting/bank", name="/g/[slug]/accounting/bank")
        self.page(f"/g/{self.slug}/accounting/proposals", name="/g/[slug]/accounting/proposals")
        self.page(f"/g/{self.slug}/accounting/expenses", name="/g/[slug]/accounting/expenses")
        for part in ("donations", "donation-receipts", "donors"):
            self.page(f"/g/{self.slug}/accounting/{part}", name=f"/g/[slug]/accounting/{part}")
        self.page(f"/g/{self.slug}/accounting/my-expenses", name="/g/[slug]/accounting/my-expenses")
        self.page(f"/g/{self.slug}/accounting/locking", name="/g/[slug]/accounting/locking")
        self.page(f"/g/{self.slug}/accounting/locking/log", name="/g/[slug]/accounting/locking/log")
        page = random.choice(
            (
                "ledger-accounts",
                "money-accounts",
                "cost-centers",
                "fiscal-years",
                "recurring-entries",
                "bank-rules",
            )
        )
        self.page(
            f"/g/{self.slug}/accounting/setup/{page}", name=f"/g/[slug]/accounting/setup/{page}"
        )
        for path in (
            "",
            "/overview",
            "/search?q=~50",
            "/entries",
            "/documents",
            "/bank",
            "/bank-transactions",
            "/proposals",
            "/expenses",
            "/my-expenses",
            "/donations",
            "/donation-receipts",
            "/donors",
            "/locking",
            "/audit-log",
            "/setup/ledger-accounts",
            "/setup/recurring-entries",
        ):
            self.client.get(
                f"/api/v1/g/{self.slug}/accounting{path}",
                headers={"Authorization": f"Bearer {self.token}"},
                name=f"/api/v1/g/[slug]/accounting{path}",
            )
        self.audit()

    @task(1)
    def accounting_sync(self) -> None:
        """Syncs the books and the own claims for the app, in full, then by cursor (#706)."""
        base = f"/api/v1/g/{self.slug}/accounting"
        name = "/api/v1/g/[slug]/accounting"
        self.books_cursor = sync_pages(
            self.client, f"{base}/sync", f"{name}/sync", self.token, self.books_cursor
        )
        path = "/my-expenses/sync"
        self.claims_cursor = sync_pages(
            self.client, base + path, name + path, self.token, self.claims_cursor
        )

    @task(1)
    def fee_runs(self) -> None:
        """Opens the fee runs with the preview of a draft, and what members still owe (#720).

        The preview is worked out from the card index each time; nothing is written.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        self.page(f"/g/{self.slug}/register/fee-runs", name="/g/[slug]/register/fee-runs")
        self.page(f"/g/{self.slug}/register/fee-charges", name="/g/[slug]/register/fee-charges")
        self.client.get(
            f"{base}/fee-charges", headers=headers, name="/api/v1/g/[slug]/register/fee-charges"
        )
        answer = self.client.get(
            f"{base}/fee-runs", headers=headers, name="/api/v1/g/[slug]/register/fee-runs"
        )
        for run in answer.json()["items"][:2] if answer.ok else ():
            self.page(
                f"/g/{self.slug}/register/fee-runs/{run['id']}",
                name=f"/g/[slug]/register/fee-runs/[run_id] ({run['status']})",
            )

    def audit(self) -> None:
        """Opens the audits and the one that is going on (#704)."""
        self.page(f"/g/{self.slug}/accounting/audit", name="/g/[slug]/accounting/audit")
        answer = self.client.get(
            f"/api/v1/g/{self.slug}/accounting/audits",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/accounting/audits",
        )
        for found in answer.json()["audits"][:1] if answer.ok else ():
            path = f"/g/{self.slug}/accounting/audit/{found['id']}"
            self.page(path, name="/g/[slug]/accounting/audit/[id]")
            self.page(f"{path}/entries", name="/g/[slug]/accounting/audit/[id]/entries")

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
    def change_log(self) -> None:
        """Opens the change log of the group, filters it and reads it through the API (#1458)."""
        name = "/g/[slug]/admin/change-log"
        self.page(f"/g/{self.slug}/admin/change-log", name=name)
        self.page(
            f"/g/{self.slug}/admin/change-log?module=noten&origin=app&page=2",
            name=f"{name} (filtered)",
        )
        self.page(f"/g/{self.slug}/admin/change-log?event=deleted", name=f"{name} (deleted)")
        self.client.get(f"/g/{self.slug}/admin/change-log.csv?module=noten", name=f"{name}.csv")
        if self.token:
            self.client.get(
                f"/api/v1/g/{self.slug}/change-log",
                headers={"Authorization": f"Bearer {self.token}"},
                name="/api/v1/g/[slug]/change-log",
            )

    @task(1)
    def statistics(self) -> None:
        """Opens the statistics page, which counts the charts of all modules live (#373), the
        start page of the organisation module with its figures and charts as the board sees it
        and the statistics through the API, with the figures of the modules (#450)."""
        self.page(f"/g/{self.slug}/admin/stats", name="/g/[slug]/admin/stats")
        self.page(f"/g/{self.slug}/admin/setlist-types", name="/g/[slug]/admin/setlist-types")
        self.page(
            f"/g/{self.slug}/admin/setlist-templates", name="/g/[slug]/admin/setlist-templates"
        )
        self.page(f"/g/{self.slug}/organisation", name="/g/[slug]/organisation")
        if self.token:
            self.client.get(
                f"/api/v1/g/{self.slug}/stats",
                headers={"Authorization": f"Bearer {self.token}"},
                name="/api/v1/g/[slug]/stats",
            )

    @task(1)
    def templates(self) -> None:
        """Opens the templates, one of them, the preview of a project from it and the same
        through the API (#448); creating projects is left out so the data stays the same."""
        self.page(f"/g/{self.slug}/organisation/templates", name="/g/[slug]/organisation/templates")
        if not self.group_data.get("templates"):
            return
        template = random.choice(self.group_data["templates"])
        base = f"/g/{self.slug}/organisation/templates/{template}"
        self.page(base, name="/g/[slug]/organisation/templates/[id]")
        anchor = (datetime.date.today() + datetime.timedelta(days=200)).isoformat()
        self.page(f"{base}/use?anchor={anchor}", name="/g/[slug]/organisation/templates/[id]/use")
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation/templates"
        self.client.get(api, headers=headers, name="/api/v1/g/[slug]/organisation/templates")
        self.client.get(
            f"{api}/{template}/preview?anchor={anchor}",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/templates/[id]/preview",
        )

    @task(1)
    def helpers(self) -> None:
        """Opens the card index with a search, a person and the request list of a project, in
        the browser and through the API, and answers a request with its own answer again (#542).
        """
        base = f"/g/{self.slug}/organisation"
        self.page(f"{base}/helpers?q=lasttest", name="/g/[slug]/organisation/helpers")
        if self.group_data.get("helpers"):
            self.page(
                f"{base}/helpers/{random.choice(self.group_data['helpers'])}",
                name="/g/[slug]/organisation/helpers/[id]",
            )
        if not self.group_data["projects"]:
            return
        project = random.choice(self.group_data["projects"])
        self.page(
            f"{base}/projects/{project}/requests?status=yes",
            name="/g/[slug]/organisation/projects/[id]/requests",
        )
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation"
        response = self.client.get(
            f"{api}/projects/{project}/requests",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/requests",
        )
        if response.status_code != 200 or not response.json():
            return
        chosen = random.choice(response.json())
        # The same answer again: writes a row and the history, the data stays as it was
        self.client.patch(
            f"{api}/helper-requests/{chosen['id']}",
            json={"status": chosen["status"]},
            headers=headers,
            name="/api/v1/g/[slug]/organisation/helper-requests/[id]",
        )

    @task(1)
    def shifts(self) -> None:
        """Opens the shift plan of a project with only the open places, the people with their
        overlaps, the print view and now and then the PDF, reads the plan (now and then its PDF,
        #606) through the API and fills an open place with a placeholder and frees it again (#541).
        Print and PDF come as the sheet to hang up or as the working copy with gaps and people not
        asked yet marked (#614), which reads the requests of the project as well.
        """
        if not self.group_data.get("shift_projects"):
            return
        project = random.choice(self.group_data["shift_projects"])
        base = f"/g/{self.slug}/organisation/projects/{project}/shifts"
        self.page(base, name="/g/[slug]/organisation/projects/[id]/shifts")
        self.page(f"{base}?open=1", name="/g/[slug]/organisation/projects/[id]/shifts?open")
        self.page(f"{base}/people", name="/g/[slug]/organisation/projects/[id]/shifts/people")
        marks = random.choice(("", "?marks=both"))
        self.page(f"{base}/print{marks}", name="/g/[slug]/organisation/projects/[id]/shifts/print")
        if random.random() < 0.2:
            self.page(f"{base}.pdf{marks}", name="/g/[slug]/organisation/projects/[id]/shifts.pdf")
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation"
        response = self.client.get(
            f"{api}/projects/{project}/shift-plan",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/shift-plan",
        )
        if response.status_code != 200:
            return
        if random.random() < 0.2:
            # The apps share the PDF of the plan (#606); A3 for the full day of the first project
            self.client.get(
                f"{api}/projects/{project}/shift-plan.pdf",
                params={
                    "paper": random.choice(("a4", "a3")),
                    "marks": random.choice(("none", "gaps", "unasked", "both")),
                },
                headers=headers,
                name="/api/v1/g/[slug]/organisation/projects/[id]/shift-plan.pdf",
            )
        open_shifts = [each for each in response.json()["shifts"] if each["figures"]["open"]]
        if not open_shifts:
            return
        chosen = random.choice(open_shifts)
        # A placeholder fills the place and goes again, the plan stays as it was
        added = self.client.post(
            f"{api}/shifts/{chosen['id']}/assignments",
            json={"placeholder": "Lasttest", "version": chosen["version"]},
            headers=headers,
            name="/api/v1/g/[slug]/organisation/shifts/[id]/assignments",
        )
        if added.status_code != 201:
            return
        place = next(
            each for each in added.json()["assignments"] if each["placeholder"] == "Lasttest"
        )
        self.client.delete(
            f"{api}/shift-assignments/{place['id']}",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/shift-assignments/[id]",
        )

    @task(1)
    def info_sheets(self) -> None:
        """Opens the info sheet of a project with its preview and the print page, now and then
        prints the sheets changed since the last print as PDF, and reads the sheet through the
        API, now and then with the PDF of all sheets (#607).
        """
        if not self.group_data.get("shift_projects"):
            return
        project = random.choice(self.group_data["shift_projects"])
        base = f"/g/{self.slug}/organisation/projects/{project}"
        self.page(f"{base}/info-sheet", name="/g/[slug]/organisation/projects/[id]/info-sheet")
        self.page(
            f"{base}/info-sheet/front.png",
            name="/g/[slug]/organisation/projects/[id]/info-sheet/[side].png",
        )
        self.page(f"{base}/info-sheets", name="/g/[slug]/organisation/projects/[id]/info-sheets")
        if random.random() < 0.2:
            self.page(
                f"{base}/info-sheets.pdf?scope=changed&format=a5&sides=both",
                name="/g/[slug]/organisation/projects/[id]/info-sheets.pdf",
            )
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation/projects/{project}"
        self.client.get(
            f"{api}/info-sheet",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/info-sheet",
        )
        if random.random() < 0.1:
            self.client.get(
                f"{api}/info-sheets.pdf",
                params={"format": random.choice(("a5", "a4"))},
                headers=headers,
                name="/api/v1/g/[slug]/organisation/projects/[id]/info-sheets.pdf",
            )

    @task(1)
    def festival_money(self) -> None:
        """Opens the cash registers (#698) and the drinks (#1005) of a project, reads both through
        the API and sometimes draws the PDF of the drinks.
        """
        if not self.group_data.get("projects"):
            return
        path = f"/g/{self.slug}/organisation/projects/{random.choice(self.group_data['projects'])}"
        name = "/g/[slug]/organisation/projects/[id]"
        headers = {"Authorization": f"Bearer {self.token}"}
        for page, api in (("cash", "cash-registers"), ("drinks", "drinks")):
            self.page(f"{path}/{page}", name=f"{name}/{page}")
            self.client.get(f"/api/v1{path}/{api}", headers=headers, name=f"/api/v1{name}/{api}")
        if random.random() < 0.1:
            self.client.get(
                f"/api/v1{path}/drinks/sheet",
                headers=headers,
                name=f"/api/v1{name}/drinks/sheet",
            )

    @task(1)
    def bring_list(self) -> None:
        """Opens the list to bring of a project, its print view and a category, reads the list
        through the API and adds an unsure pledge to a category and deletes it again (#544).
        """
        if not self.group_data.get("shift_projects"):
            return
        project = random.choice(self.group_data["shift_projects"])
        base = f"/g/{self.slug}/organisation"
        self.page(
            f"{base}/projects/{project}/bring-list",
            name="/g/[slug]/organisation/projects/[id]/bring-list",
        )
        self.page(
            f"{base}/projects/{project}/bring-list/print",
            name="/g/[slug]/organisation/projects/[id]/bring-list/print",
        )
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation"
        self.client.get(
            f"{api}/projects/{project}/bring-list",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/bring-list",
        )
        if not self.group_data.get("bring_categories"):
            return
        category = random.choice(self.group_data["bring_categories"])
        self.page(
            f"{base}/bring-categories/{category}",
            name="/g/[slug]/organisation/bring-categories/[id]",
        )
        # An unsure pledge comes and goes again, the list stays as it was
        added = self.client.post(
            f"{api}/bring-categories/{category}/pledges",
            json={"name": "Lasttest", "variety": "Testkuchen", "tentative": True},
            headers=headers,
            name="/api/v1/g/[slug]/organisation/bring-categories/[id]/pledges",
        )
        if added.status_code != 201:
            return
        self.client.delete(
            f"{api}/bring-pledges/{added.json()['id']}",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/bring-pledges/[id]",
        )

    @task(1)
    def bring_slips(self) -> None:
        """Opens the print page of the slips of a list to bring and a slip template with its
        preview, now and then prints the slips of a project as PDF (numbers are given once, so
        later prints only read them), and reads the templates through the API (#608).
        """
        if not self.group_data.get("shift_projects"):
            return
        project = random.choice(self.group_data["shift_projects"])
        base = f"/g/{self.slug}/organisation"
        self.page(
            f"{base}/projects/{project}/bring-slips",
            name="/g/[slug]/organisation/projects/[id]/bring-slips",
        )
        if random.random() < 0.2:
            self.page(
                f"{base}/projects/{project}/bring-slips.pdf?format=a5&sides=both",
                name="/g/[slug]/organisation/projects/[id]/bring-slips.pdf",
            )
        if self.group_data.get("slip_templates"):
            template = random.choice(self.group_data["slip_templates"])
            self.page(
                f"{base}/print-templates/slips/{template}",
                name="/g/[slug]/organisation/print-templates/slips/[id]",
            )
            self.page(
                f"{base}/print-templates/slips/{template}/back.png",
                name="/g/[slug]/organisation/print-templates/slips/[id]/[side].png",
            )
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation"
        self.client.get(
            f"{api}/bring-slip-templates",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/bring-slip-templates",
        )
        if random.random() < 0.1:
            self.client.get(
                f"{api}/projects/{project}/bring-slips.pdf",
                params={"format": random.choice(("a5", "a4"))},
                headers=headers,
                name="/api/v1/g/[slug]/organisation/projects/[id]/bring-slips.pdf",
            )

    @task(1)
    def project_material(self) -> None:
        """Opens a project with reserved items, its reservation form and setlist search, and reads
        material and setlists through the API with the reservations of the first item (#453).
        """
        if not self.group_data.get("reserving_projects"):
            return
        project = random.choice(self.group_data["reserving_projects"])
        base = f"/g/{self.slug}/organisation/projects/{project}"
        self.page(base, name="/g/[slug]/organisation/projects/[id]")
        self.page(
            f"{base}/reservations/new",
            name="/g/[slug]/organisation/projects/[id]/reservations/new",
            params={"q": "Instrument"},
        )
        self.page(f"{base}/setlists/new", name="/g/[slug]/organisation/projects/[id]/setlists/new")
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation/projects/{project}"
        listed = self.client.get(
            f"{api}/reservations",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/reservations",
        )
        self.client.get(
            f"{api}/setlists",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/setlists",
        )
        if listed.status_code != 200 or not listed.json():
            return
        item = listed.json()[0]["object_id"]
        self.client.get(
            f"/api/v1/g/{self.slug}/inventory/items/{item}/reservations",
            headers=headers,
            name="/api/v1/g/[slug]/inventory/items/[id]/reservations",
        )

    @task(1)
    def feedback(self) -> None:
        """Opens the feedback of a project with a filter, notes an entry in the browser and one
        through the API as the app sends it offline (twice, the second answer is 200), and deletes
        both again (#620).
        """
        if not self.group_data["projects"]:
            return
        project = random.choice(self.group_data["projects"])
        base = f"/g/{self.slug}/organisation"
        page = self.page(
            f"{base}/projects/{project}/feedback",
            name="/g/[slug]/organisation/projects/[id]/feedback",
        )
        self.page(
            f"{base}/projects/{project}/feedback",
            name="/g/[slug]/organisation/projects/[id]/feedback?filter",
            params={"status": "new", "sort": "importance", "q": "Strom"},
        )
        csrf = CSRF_HEADER.search(page.text)
        if csrf is not None:
            headers = {"X-CSRF-Token": csrf.group(1), "HX-Request": "true"}
            created = self.client.post(
                f"{base}/projects/{project}/feedback",
                data={"text": "Lasttest: Getränkeausgabe war zu eng."},
                headers=headers,
                name="POST /g/[slug]/organisation/projects/[id]/feedback",
            )
            found = FEEDBACK_EDIT.search(created.text) if created.status_code == 200 else None
            if found is not None:
                self.client.post(
                    f"{base}/feedback/{found.group(1)}/delete",
                    headers=headers,
                    allow_redirects=False,
                    name="POST /g/[slug]/organisation/feedback/[id]/delete",
                )
        headers = {"Authorization": f"Bearer {self.token}"}
        api = f"/api/v1/g/{self.slug}/organisation"
        self.client.get(
            f"{api}/projects/{project}/feedback",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/feedback",
        )
        body = {
            "text": "Lasttest: Strom am Zelt hat gefehlt.",
            "client_id": str(uuid.uuid4()),
            "category": "technology",
            "noted_at": datetime.datetime.now(datetime.UTC).isoformat(),
        }
        added = self.client.post(
            f"{api}/projects/{project}/feedback",
            json=body,
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/feedback",
        )
        if added.status_code != 201:
            return
        # The app sends it again when it missed the answer; the same entry comes back
        self.client.post(
            f"{api}/projects/{project}/feedback",
            json=body,
            headers=headers,
            name="/api/v1/g/[slug]/organisation/projects/[id]/feedback (again)",
        )
        self.client.delete(
            f"{api}/feedback/{added.json()['id']}",
            headers=headers,
            name="/api/v1/g/[slug]/organisation/feedback/[id]",
        )


class AppClient(HttpUser):
    """The native app: bearer token, offline sync and downloads."""

    weight = 3
    wait_time = between(5, 20)
    token = ""
    cursor: str | None = None
    # Cursor of the offline planning (#451), apart from the one of the score archive
    plan_cursor: str | None = None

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

    @task(1)
    def overview(self) -> None:
        """Reads the overview tiles of the own group, as the app does after the start (#668)."""
        self.api(f"/api/v1/g/{self.slug}/overview", "/api/v1/g/[slug]/overview")

    @task(2)
    def start_page(self) -> None:
        """Reads the blocks of "Für mich", the first page of the app and of the web (#1365)."""
        self.api(f"/api/v1/g/{self.slug}/mine/blocks", "/api/v1/g/[slug]/mine/blocks")

    @task(1)
    def start_page_preferences(self) -> None:
        """Saves the own layout of "Für mich"; the same one every time, so nothing piles up."""
        self.client.put(
            f"/api/v1/g/{self.slug}/mine/blocks/preferences",
            json={"blocks": ["shifts", "tasks"], "hidden": ["folder"]},
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/mine/blocks/preferences",
        )

    @task(1)
    def overview_preferences(self) -> None:
        """Saves the own layout of the overview, as the app does in its edit mode (#672).

        Hides the same tile every time, so the call leaves the page as it is for the next request;
        it measures the write and the rebuild of the page.
        """
        self.client.put(
            f"/api/v1/g/{self.slug}/overview/preferences",
            json={"hidden": ["incomplete-scores"]},
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/overview/preferences",
        )

    @task(1)
    def onboarding(self) -> None:
        """Puts the onboarding off for later, as the app does on "Später" (#534).

        ``open`` never reopens a finished onboarding, so the call leaves the data as it is.
        """
        self.client.put(
            "/api/v1/me/onboarding",
            json={"state": "open"},
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/me/onboarding",
        )

    @task(1)
    def setlist_types(self) -> None:
        """Reads the setlist types of the group, as the app does for the type picker (#853)."""
        self.api(f"/api/v1/g/{self.slug}/setlist-types", "/api/v1/g/[slug]/setlist-types")

    @task(1)
    def setlist_templates(self) -> None:
        """Reads the setlist and folder templates of the group (#854), only as an editor.

        The list needs ``noten.schreiben``, so a plain member would only measure a 403.
        """
        if not self.person["editor"]:
            return
        self.api(f"/api/v1/g/{self.slug}/setlist-templates", "/api/v1/g/[slug]/setlist-templates")

    @task(4)
    def sync(self) -> None:
        """Syncs the score archive, the first call in full, then with the cursor."""
        self.cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/sync",
            "/api/v1/g/[slug]/sync",
            self.token,
            self.cursor,
        )

    @task(2)
    def scores(self) -> None:
        """Lists the score sets."""
        self.api(f"/api/v1/g/{self.slug}/scores", "/api/v1/g/[slug]/scores")

    @task(1)
    def plan_sync(self) -> None:
        """Syncs the planning for the day of the event, in full first, then by cursor (#451)."""
        self.plan_cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/organisation/sync",
            "/api/v1/g/[slug]/organisation/sync",
            self.token,
            self.plan_cursor,
        )

    @task(1)
    def projects(self) -> None:
        """Lists the projects with their progress and reads one (#443)."""
        self.api(
            f"/api/v1/g/{self.slug}/organisation/projects", "/api/v1/g/[slug]/organisation/projects"
        )
        if self.group_data["projects"]:
            self.api(
                f"/api/v1/g/{self.slug}/organisation/projects/"
                f"{random.choice(self.group_data['projects'])}",
                "/api/v1/g/[slug]/organisation/projects/[id]",
            )

    @task(1)
    def project_tasks(self) -> None:
        """Reads packages, tasks and milestones of a project, as the app shows a plan (#445)."""
        if not self.group_data["projects"]:
            return
        project = random.choice(self.group_data["projects"])
        base = f"/api/v1/g/{self.slug}/organisation/projects/{project}"
        self.api(f"{base}/packages", "/api/v1/g/[slug]/organisation/projects/[id]/packages")
        self.api(f"{base}/tasks", "/api/v1/g/[slug]/organisation/projects/[id]/tasks")
        self.api(f"{base}/milestones", "/api/v1/g/[slug]/organisation/projects/[id]/milestones")
        # The rows of the Gantt chart the app draws itself (#446)
        self.api(f"{base}/timeline", "/api/v1/g/[slug]/organisation/projects/[id]/timeline")

    @task(1)
    def my_tasks(self) -> None:
        """Reads "Meine Aufgaben" and ticks one open task off and on again (#444)."""
        response = self.api(
            f"/api/v1/g/{self.slug}/organisation/mine", "/api/v1/g/[slug]/organisation/mine"
        )
        if response.status_code != 200 or not response.json()["open"]:
            return
        task_id = random.choice(response.json()["open"])["id"]
        for state in ("done", "open"):
            self.client.post(
                f"/api/v1/g/{self.slug}/organisation/mine/{task_id}/status",
                json={"status": state},
                headers={"Authorization": f"Bearer {self.token}"},
                name="/api/v1/g/[slug]/organisation/mine/[id]/status",
            )

    @task(1)
    def checklists(self) -> None:
        """Reads the checklists of a project and ticks an own item off and on again (#447)."""
        if self.group_data["projects"]:
            project = random.choice(self.group_data["projects"])
            self.api(
                f"/api/v1/g/{self.slug}/organisation/projects/{project}/checklists",
                "/api/v1/g/[slug]/organisation/projects/[id]/checklists",
            )
        response = self.api(
            f"/api/v1/g/{self.slug}/organisation/mine", "/api/v1/g/[slug]/organisation/mine"
        )
        if response.status_code != 200 or not response.json()["checklist_items"]:
            return
        item_id = random.choice(response.json()["checklist_items"])["id"]
        for checked in (True, False):
            self.client.post(
                f"/api/v1/g/{self.slug}/organisation/mine/checklist-items/{item_id}/check",
                json={"checked": checked},
                headers={"Authorization": f"Bearer {self.token}"},
                name="/api/v1/g/[slug]/organisation/mine/checklist-items/[id]/check",
            )

    @task(1)
    def project_records(self) -> None:
        """Reads notes, review, documents and contacts of a project, downloads a document (#449)."""
        if not self.group_data["projects"]:
            return
        project = random.choice(self.group_data["projects"])
        base = f"/api/v1/g/{self.slug}/organisation/projects/{project}"
        name = "/api/v1/g/[slug]/organisation/projects/[id]"
        self.api(f"{base}/notes", f"{name}/notes")
        self.api(f"{base}/review", f"{name}/review")
        self.api(f"{base}/contacts", f"{name}/contacts")
        response = self.api(f"{base}/documents", f"{name}/documents")
        if response.status_code != 200 or not response.json():
            return
        self.api(
            random.choice(response.json())["file_path"],
            "/api/v1/g/[slug]/organisation/documents/[id]/file",
            headers={"Range": "bytes=0-65535"},
        )

    @task(1)
    def loan_terms(self) -> None:
        """Reads the loan terms, which the app shows before a handover is confirmed (#419)."""
        self.api(f"/api/v1/g/{self.slug}/loan-terms", "/api/v1/g/[slug]/loan-terms")

    @task(1)
    def slip_settings(self) -> None:
        """Reads whether the slip of the group has lines to sign (#420)."""
        self.api(f"/api/v1/g/{self.slug}/slip-settings", "/api/v1/g/[slug]/slip-settings")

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


class CommitteeMember(WebUser):
    """A member of the committee (#590): its start page and, like the app, the API route."""

    # Groups of fewer than three members have no committee member; weight 0 keeps Locust from
    # spawning a user that finds nobody to play
    weight = 1 if COMMITTEE else 0
    wait_time = between(5, 15)
    token = ""
    # Cursor of the offline sync of the committee (#601); ``None`` makes the next call a full sync
    committee_cursor: str | None = None
    # Cursor of the offline sync of the member records (#726)
    register_cursor: str | None = None

    def choose(self) -> dict:
        """Picks a user with the committee role.

        :return: Entry of ``data.json``.
        """
        return random.choice(COMMITTEE)

    def on_start(self) -> None:
        """Logs in with the browser and gets a token for the API."""
        super().on_start()
        self.token = password_token(self.client, self.person)

    @task(3)
    def start_page(self) -> None:
        """Opens the start page of the committee module."""
        self.page(f"/g/{self.slug}/committee", name="/g/[slug]/committee")

    @task(2)
    def info(self) -> None:
        """Reads the info route of the committee module through the API."""
        self.client.get(
            f"/api/v1/g/{self.slug}/committee",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/committee",
        )

    @task(1)
    def register_page(self) -> None:
        """Opens the start page of the member records (#708); the committee role may read them."""
        self.page(f"/g/{self.slug}/register", name="/g/[slug]/register")

    @task(1)
    def register_upcoming_and_lists(self) -> None:
        """Reads what is coming up and the association report through the API (#727).

        Both build their answer from the whole card index of the club, like the pages do.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        self.client.get(
            f"{base}/upcoming", headers=headers, name="/api/v1/g/[slug]/register/upcoming"
        )
        self.client.get(
            f"{base}/lists/report", headers=headers, name="/api/v1/g/[slug]/register/lists/[kind]"
        )

    @task(1)
    def register_own_lists(self) -> None:
        """Opens one of the lists the club made itself (#1439), as a page and through the API."""
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register/own-lists"
        answer = self.client.get(base, headers=headers, name="/api/v1/g/[slug]/register/own-lists")
        lists = answer.json() if answer.ok else []
        if not lists:
            return
        chosen = random.choice(lists)["id"]
        self.page(
            f"/g/{self.slug}/register/lists/own/{chosen}",
            name="/g/[slug]/register/lists/own/[list_id]",
        )
        self.client.get(
            f"{base}/{chosen}/table",
            headers=headers,
            name="/api/v1/g/[slug]/register/own-lists/[list_id]/table",
        )

    @task(1)
    def register_sync(self) -> None:
        """Syncs the member records for the app: in full, then the delta by cursor (#726)."""
        self.register_cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/register/sync",
            "/api/v1/g/[slug]/register/sync",
            self.token,
            self.register_cursor,
        )

    @task(1)
    def register_honours(self) -> None:
        """Opens the page of the honours falling due, reads the same through the API with the
        honorary memberships without a status (#1441) and the honours of the first person, and
        fetches the order list and the speech notes (#717).

        The due list computes the years of every person of the club in a few queries, the PDF
        draws one block per person; nothing is written.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        self.page(f"/g/{self.slug}/register/honours", name="/g/[slug]/register/honours")
        self.client.get(
            f"{base}/honours/due", headers=headers, name="/api/v1/g/[slug]/register/honours/due"
        )
        self.client.get(
            f"{base}/honours/honorary",
            headers=headers,
            name="/api/v1/g/[slug]/register/honours/honorary",
        )
        self.client.get(
            f"{base}/honour-catalog",
            headers=headers,
            name="/api/v1/g/[slug]/register/honour-catalog",
        )
        self.page(
            f"/g/{self.slug}/register/honours/due.csv", name="/g/[slug]/register/honours/due.csv"
        )
        self.page(
            f"/g/{self.slug}/register/honours/laudatio.pdf",
            name="/g/[slug]/register/honours/laudatio.pdf",
        )
        people = self.client.get(
            f"{base}/people",
            params={"sort": "name", "per_page": 25},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = people.json().get("items", []) if people.ok else []
        if rows:
            self.client.get(
                f"{base}/people/{rows[0]['id']}/honours",
                headers=headers,
                name="/api/v1/g/[slug]/register/people/[person_id]/honours",
            )

    @task(1)
    def register_qualifications(self) -> None:
        """Opens the overview of the qualifications (page and API, with the expiring filter) and
        the qualifications and teacher data of the first person (#718); nothing is written."""
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        self.page(
            f"/g/{self.slug}/register/qualifications", name="/g/[slug]/register/qualifications"
        )
        self.client.get(
            f"{base}/qualifications",
            params={"state": "expiring"},
            headers=headers,
            name="/api/v1/g/[slug]/register/qualifications",
        )
        people = self.client.get(
            f"{base}/people",
            params={"sort": "name", "per_page": 25},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = people.json().get("items", []) if people.ok else []
        if rows:
            for part in ("qualifications", "teacher"):
                self.client.get(
                    f"{base}/people/{rows[0]['id']}/{part}",
                    headers=headers,
                    name=f"/api/v1/g/[slug]/register/people/[person_id]/{part}",
                )

    @task(1)
    def register_info(self) -> None:
        """Reads the info route of the member records through the API (#708)."""
        self.client.get(
            f"/api/v1/g/{self.slug}/register",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/register",
        )

    @task(1)
    def register_values(self) -> None:
        """Reads the value lists of the member records through the API (#710)."""
        self.client.get(
            f"/api/v1/g/{self.slug}/register/values",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/register/values",
        )

    @task(2)
    def register_people(self) -> None:
        """Lists the people of the card index and opens the master sheet of the first one (#711)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register/people"
        response = self.client.get(
            base,
            params={"q": "a", "sort": "name"},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = response.json().get("items", []) if response.ok else []
        if rows:
            self.client.get(
                f"{base}/{rows[0]['id']}",
                headers=headers,
                name="/api/v1/g/[slug]/register/people/[person_id]",
            )

    @task(1)
    def register_user_candidates(self) -> None:
        """Lists the logins a person may be linked to and reads a sheet with its login state (#713).

        Both routes need ``mitglieder.bearbeiten``, which the committee role may lack; the refusal
        (403 or 404) of the club's own route counts as the expected answer, not as a failure.
        Nothing is written: creating a link or linking a login would change the seeded data.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        with self.client.get(
            f"{base}/users",
            params={"q": "a"},
            headers=headers,
            name="/api/v1/g/[slug]/register/users",
            catch_response=True,
        ) as response:
            if response.status_code in (200, 403, 404):
                response.success()
        people = self.client.get(
            f"{base}/people",
            params={"sort": "name"},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = people.json().get("items", []) if people.ok else []
        if rows:
            self.client.get(
                f"{base}/people/{rows[-1]['id']}",
                headers=headers,
                name="/api/v1/g/[slug]/register/people/[person_id]",
            )

    @task(1)
    def register_person_sheet(self) -> None:
        """Opens the master sheet of a person as a page (#712).

        The page loads the four histories, the time line and (with the right to edit) the dialogs.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        people = self.client.get(
            f"{base}/people",
            params={"sort": "name"},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = people.json().get("items", []) if people.ok else []
        if not rows:
            return
        self.page(
            f"/g/{self.slug}/register/people/{rows[0]['id']}",
            name="/g/[slug]/register/people/[person_id]",
        )

    @task(1)
    def register_own_and_changes(self) -> None:
        """Opens "Meine Daten" and the list "Geänderte Daten" as page and through the API (#715).

        The own sheet needs a login linked to a person and the notices need
        ``mitglieder.bearbeiten``; the committee role may lack either, so the refusal (403 or 404)
        of the club's own routes counts as the expected answer, not as a failure. Nothing is
        written, so the seeded data stays as it is.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        for path, name, use_token in (
            (f"/api/v1/g/{self.slug}/register/me", "/api/v1/g/[slug]/register/me", True),
            (f"/api/v1/g/{self.slug}/register/changes", "/api/v1/g/[slug]/register/changes", True),
            (f"/g/{self.slug}/register/me", "/g/[slug]/register/me", False),
            (f"/g/{self.slug}/register/changes", "/g/[slug]/register/changes", False),
        ):
            with self.client.get(
                path,
                headers=headers if use_token else None,
                name=name,
                allow_redirects=False,
                catch_response=True,
            ) as response:
                if response.status_code in (200, 403, 404):
                    response.success()

    @task(1)
    def register_fields_and_photos(self) -> None:
        """Reads the custom fields, filters the people by one and loads a photo (#716).

        The list of fields needs only the read right; the filter holds for a field the caller may
        see (404 for a restricted one, which the committee role may meet), and the photo of the
        first person with one answers 200, or 404 without the consent. Nothing is written.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        fields = self.client.get(
            f"{base}/fields", headers=headers, name="/api/v1/g/[slug]/register/fields"
        )
        rows = fields.json() if fields.ok else []
        choice = next((row for row in rows if row["kind"] == "choice"), None)
        if choice is not None:
            self.client.get(
                f"{base}/people",
                params={"field_id": choice["id"], "field_value": choice["choices"][0]},
                headers=headers,
                name="/api/v1/g/[slug]/register/people",
            )
        people = self.client.get(
            f"{base}/people",
            params={"sort": "name", "per_page": 100},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        shown = [p for p in people.json().get("items", []) if p["has_photo"]] if people.ok else []
        if shown:
            with self.client.get(
                f"{base}/people/{shown[0]['id']}/photo",
                headers=headers,
                name="/api/v1/g/[slug]/register/people/[person_id]/photo",
                catch_response=True,
            ) as response:
                if response.status_code in (200, 404):
                    response.success()

    @task(1)
    def register_relations_and_guardians(self) -> None:
        """Reads the relations of a person, the list of minors without a guardian and the people a
        guardian maintains in "Meine Daten" (#716).

        The relations need only the read right; ``/me/people`` and the page of a maintained child
        need a login linked to a person, so the refusal (403 or 404) counts as the expected answer.
        Nothing is written.
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/register"
        page = self.client.get(
            f"{base}/people",
            params={"unguarded": "true", "per_page": 25},
            headers=headers,
            name="/api/v1/g/[slug]/register/people",
        )
        rows = page.json().get("items", []) if page.ok else []
        if rows:
            self.client.get(
                f"{base}/people/{rows[0]['id']}/relations",
                headers=headers,
                name="/api/v1/g/[slug]/register/people/[person_id]/relations",
            )
        maintained: list[dict] = []
        with self.client.get(
            f"{base}/me/people",
            headers=headers,
            name="/api/v1/g/[slug]/register/me/people",
            catch_response=True,
        ) as response:
            if response.status_code in (200, 403, 404):
                response.success()
                maintained = response.json() if response.status_code == 200 else []
        children = [p for p in maintained if not p["own"]]
        if children:
            with self.client.get(
                f"{base}/me/people/{children[0]['id']}",
                headers=headers,
                name="/api/v1/g/[slug]/register/me/people/[person_id]",
                catch_response=True,
            ) as response:
                if response.status_code in (200, 404):
                    response.success()

    @task(2)
    def committee_sync(self) -> None:
        """Syncs the committee for the app: in full at first, then the delta by cursor (#601)."""
        self.committee_cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/committee/sync",
            "/api/v1/g/[slug]/committee/sync",
            self.token,
            self.committee_cursor,
        )

    @task(1)
    def import_old_minutes(self) -> None:
        """Takes over old minutes with a small PDF and closes the draft if it is one (#603).

        Rare, like the real use: a committee takes over its old minutes once. The meeting is
        closed at once for a member with the right to release, otherwise ``import-close`` runs
        (and answers 403 without the right, so it is only called for a draft).
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/committee"
        day = datetime.date.today() - datetime.timedelta(days=random.randint(400, 2000))
        created = self.client.post(
            f"{base}/meetings/import",
            headers=headers,
            data={"day": day.isoformat(), "title": f"Lasttest {uuid.uuid4().hex[:8]}"},
            files={"file": ("protokoll.pdf", upload_pdf("Protokoll", 1), "application/pdf")},
            name="/api/v1/g/[slug]/committee/meetings/import",
        )
        if created.status_code != 201 or created.json()["status"] == "final":
            return
        self.client.post(
            f"{base}/meetings/{created.json()['id']}/import-close",
            headers=headers,
            name="/api/v1/g/[slug]/committee/meetings/[id]/import-close",
        )

    @task(1)
    def setup_pages(self) -> None:
        """Opens the setup pages of the committee in the administration (#593)."""
        for part in ("rubrics", "templates", "seats", "offices"):
            self.page(f"/g/{self.slug}/committee/{part}", name=f"/g/[slug]/committee/{part}")

    @task(1)
    def setup_lists(self) -> None:
        """Reads the lists of rubrics, templates, seats and offices through the API (#593, #753)."""
        for part in ("rubrics", "templates", "seats", "offices"):
            self.client.get(
                f"/api/v1/g/{self.slug}/committee/{part}",
                headers={"Authorization": f"Bearer {self.token}"},
                name=f"/api/v1/g/[slug]/committee/{part}",
            )

    @task(2)
    def election_pages(self) -> None:
        """Opens "Wahlen fällig", also for a later cut-off, and the chronicle (#753)."""
        base = f"/g/{self.slug}/committee"
        later = datetime.date.today() + datetime.timedelta(days=400)
        self.page(f"{base}/elections", name="/g/[slug]/committee/elections")
        self.page(
            f"{base}/elections?cutoff={later.isoformat()}",
            name="/g/[slug]/committee/elections?cutoff",
        )
        self.page(f"{base}/office-history", name="/g/[slug]/committee/office-history")

    @task(1)
    def election_api(self) -> None:
        """Reads the elections due, the hints and the chronicle through the API (#753)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        for part in ("elections-due", "offices/hints", "offices/history"):
            self.client.get(
                f"/api/v1/g/{self.slug}/committee/{part}",
                headers=headers,
                name=f"/api/v1/g/[slug]/committee/{part}",
            )

    @task(2)
    def meeting_pages(self) -> None:
        """Opens the list of meetings and the page of one of them (#594)."""
        page = self.page(f"/g/{self.slug}/committee/meetings", name="/g/[slug]/committee/meetings")
        links = MEETING_LINK.findall(page.text)
        if links:
            link = random.choice(links)
            self.page(link, name="/g/[slug]/committee/meetings/[id]")
            # The header "beschlussfähig" reloads itself while the attendance changes (#754)
            self.page(f"{link}/quorum", name="/g/[slug]/committee/meetings/[id]/quorum")

    @task(1)
    def project_links_of_a_meeting(self) -> None:
        """Opens the minutes with their linked projects and the dialog's search (#772).

        The state of a linked project is read live while the minutes are open; the search answers
        403 or 404 for a member without ``organisation.lesen`` or the right to write, which is the
        right answer there and no failure.
        """
        page = self.page(f"/g/{self.slug}/committee/meetings", name="/g/[slug]/committee/meetings")
        links = MEETING_LINK.findall(page.text)
        if not links:
            return
        link = random.choice(links)
        minutes = self.page(f"{link}/minutes", name="/g/[slug]/committee/meetings/[id]/minutes")
        item = re.search(
            r'data-project-target="item" data-project-id="([0-9a-f-]{36})"', minutes.text
        )
        if item is None:
            return
        with self.client.get(
            f"{link}/project-search?target=item&id={item.group(1)}&q=",
            name="/g/[slug]/committee/meetings/[id]/project-search",
            catch_response=True,
        ) as answer:
            if answer.status_code in (403, 404):
                answer.success()

    @task(1)
    def assembly_page(self) -> None:
        """Opens the page of the general meeting with its timeline and elections (#755)."""
        page = self.page(f"/g/{self.slug}/committee/meetings", name="/g/[slug]/committee/meetings")
        for link in MEETING_LINK.findall(page.text):
            meeting = self.page(link, name="/g/[slug]/committee/meetings/[id]")
            if "Einladung" in meeting.text:
                self.page(f"{link}/invitation", name="/g/[slug]/committee/meetings/[id]/invitation")
                return

    @task(1)
    def meeting_verify_page(self) -> None:
        """Opens the verification page of signed minutes, which hashes the stored snapshot (#756).

        Only the newest closed meetings carry signatures; the page of any other answers 404, which
        is the right answer there and no failure. Stops at the first page that renders.
        """
        page = self.page(f"/g/{self.slug}/committee/meetings", name="/g/[slug]/committee/meetings")
        for link in reversed(MEETING_LINK.findall(page.text)):
            with self.client.get(
                f"{link}/verify",
                name="/g/[slug]/committee/meetings/[id]/verify",
                allow_redirects=False,
                catch_response=True,
            ) as answer:
                if answer.status_code == 404:
                    answer.success()
                    continue
                return

    @task(1)
    def meeting_sign_page(self) -> None:
        """Opens the page to sign closed minutes, which hashes the stored snapshot (#756).

        Like the verification page, only the newest closed meetings render; the others answer 404,
        which is no failure. Stops at the first page that renders.
        """
        page = self.page(f"/g/{self.slug}/committee/meetings", name="/g/[slug]/committee/meetings")
        for link in reversed(MEETING_LINK.findall(page.text)):
            with self.client.get(
                f"{link}/sign",
                name="/g/[slug]/committee/meetings/[id]/sign",
                allow_redirects=False,
                catch_response=True,
            ) as answer:
                if answer.status_code == 404:
                    answer.success()
                    continue
                return

    @task(1)
    def signatures_api(self) -> None:
        """Reads the signatures of closed minutes and the own open lines through the API (#756)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/committee"
        self.client.get(
            f"{base}/mine/signatures",
            headers=headers,
            name="/api/v1/g/[slug]/committee/mine/signatures",
        )
        meetings = self.client.get(
            f"{base}/meetings", headers=headers, name="/api/v1/g/[slug]/committee/meetings"
        )
        if meetings.status_code != 200:
            return
        for each in reversed(meetings.json()["items"]):
            with self.client.get(
                f"{base}/meetings/{each['id']}/signatures",
                headers=headers,
                name="/api/v1/g/[slug]/committee/meetings/[id]/signatures",
                catch_response=True,
            ) as answer:
                if answer.status_code == 404:
                    answer.success()
                    continue
                return

    @task(1)
    def meeting_minutes_pdf(self) -> None:
        """Draws the PDF of the minutes of one meeting, rarely: it is the costliest page (#599)."""
        page = self.page(f"/g/{self.slug}/committee/meetings", name="/g/[slug]/committee/meetings")
        links = MEETING_LINK.findall(page.text)
        if links:
            self.page(
                f"{random.choice(links)}/minutes.pdf",
                name="/g/[slug]/committee/meetings/[id]/minutes.pdf",
            )

    @task(2)
    def meeting_documents_api(self) -> None:
        """Reads the documents and links of a meeting through the API (#599)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/committee"
        meetings = self.client.get(
            f"{base}/meetings", headers=headers, name="/api/v1/g/[slug]/committee/meetings"
        )
        if meetings.status_code == 200 and meetings.json()["items"]:
            self.client.get(
                f"{base}/meetings/{random.choice(meetings.json()['items'])['id']}/documents",
                headers=headers,
                name="/api/v1/g/[slug]/committee/meetings/[id]/documents",
            )

    @task(1)
    def tasks_and_decisions_api(self) -> None:
        """Reads the open tasks, the decision book and its CSV through the API (#597)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        for part, query in (
            ("tasks", "?overdue=true"),
            ("decisions", "?q=a"),
            ("decisions.csv", ""),
        ):
            self.client.get(
                f"/api/v1/g/{self.slug}/committee/{part}{query}",
                headers=headers,
                name=f"/api/v1/g/[slug]/committee/{part}",
            )

    @task(2)
    def topics_api(self) -> None:
        """Reads the topic store, a topic with its course and the suggestions (#598)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        base = f"/api/v1/g/{self.slug}/committee"
        listed = self.client.get(
            f"{base}/topics", headers=headers, name="/api/v1/g/[slug]/committee/topics"
        )
        if listed.status_code == 200 and listed.json()["items"]:
            self.client.get(
                f"{base}/topics/{random.choice(listed.json()['items'])['id']}",
                headers=headers,
                name="/api/v1/g/[slug]/committee/topics/[id]",
            )
        meetings = self.client.get(
            f"{base}/meetings", headers=headers, name="/api/v1/g/[slug]/committee/meetings"
        )
        if meetings.status_code == 200 and meetings.json()["items"]:
            self.client.get(
                f"{base}/meetings/{random.choice(meetings.json()['items'])['id']}/topic-suggestions",
                headers=headers,
                name="/api/v1/g/[slug]/committee/meetings/[id]/topic-suggestions",
            )

    @task(2)
    def topic_pages(self) -> None:
        """Opens the page "Themen", filtered, and one topic with its course (#598)."""
        base = f"/g/{self.slug}/committee"
        page = self.page(f"{base}/topics", name="/g/[slug]/committee/topics")
        self.page(f"{base}/topics?status=all", name="/g/[slug]/committee/topics?status=all")
        links = TOPIC_LINK.findall(page.text)
        if links:
            self.page(random.choice(links), name="/g/[slug]/committee/topics/[id]")

    @task(3)
    def regulation_pages(self) -> None:
        """Reads the statute: now, as of an old day (an old minute) and compared."""
        page = self.page(f"/g/{self.slug}/committee/satzung", name="/g/[slug]/committee/satzung")
        links = BYLAW_LINK.findall(page.text)
        if not links:
            return
        link = random.choice(links)
        self.page(link, name="/g/[slug]/committee/satzung/[id]")
        self.page(f"{link}?at=2021-06-01", name="/g/[slug]/committee/satzung/[id]?at")
        self.page(f"{link}/compare", name="/g/[slug]/committee/satzung/[id]/compare")

    @task(2)
    def regulations_api(self) -> None:
        """Reads the list of the regulations through the API (#752)."""
        self.client.get(
            f"/api/v1/g/{self.slug}/committee/bylaws",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/committee/bylaws",
        )

    @task(1)
    def regulations_maintenance(self) -> None:
        """Opens the maintenance of the regulations in the administration, rarely (#752)."""
        self.page(f"/g/{self.slug}/committee/bylaws", name="/g/[slug]/committee/bylaws")

    @task(3)
    def overview_api(self) -> None:
        """Reads the overview of the committee through the API (#600)."""
        self.client.get(
            f"/api/v1/g/{self.slug}/committee/overview",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/committee/overview",
        )

    @task(4)
    def search_api(self) -> None:
        """Searches the minutes for a changing word, once with a typo and once for a year (#600)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        term = random.choice(COMMITTEE_TERMS)
        name = "/api/v1/g/[slug]/committee/search"
        base = f"/api/v1/g/{self.slug}/committee/search"
        self.client.get(f"{base}?q={term}", headers=headers, name=name)
        # A letter missing, like a typo; and a year of the last ten, page two
        self.client.get(f"{base}?q={term[:-2]}{term[-1:]}", headers=headers, name=name + "?typo")
        year = datetime.date.today().year - random.randint(0, 9)
        self.client.get(
            f"{base}?q={term}&year={year}&per_page=10&page=2", headers=headers, name=name + "?year"
        )

    @task(3)
    def search_pages(self) -> None:
        """Opens the page "Suche" for a changing word: plain, with a typo, and for a year (#600)."""
        term = random.choice(COMMITTEE_TERMS)
        name = "/g/[slug]/committee/search"
        base = f"/g/{self.slug}/committee/search"
        self.page(f"{base}?q={term}", name=name)
        self.page(f"{base}?q={term[:-2]}{term[-1:]}", name=name + "?typo")
        year = datetime.date.today().year - random.randint(0, 9)
        self.page(f"{base}?q={term}&year={year}&page=2", name=name + "?year")

    @task(2)
    def my_tasks_pages(self) -> None:
        """Opens "Aufgaben aus Sitzungen" and the shared list "Alle meine Aufgaben" (#597)."""
        self.page(f"/g/{self.slug}/committee/mine", name="/g/[slug]/committee/mine")
        self.page(f"/g/{self.slug}/mine/tasks", name="/g/[slug]/mine/tasks")

    @task(2)
    def task_and_decision_pages(self) -> None:
        """Opens the pages "Aufgaben" and "Beschlüsse" and the CSV of the book (#597)."""
        base = f"/g/{self.slug}/committee"
        self.page(f"{base}/tasks", name="/g/[slug]/committee/tasks")
        self.page(f"{base}/tasks?status=all", name="/g/[slug]/committee/tasks?status=all")
        self.page(f"{base}/decisions", name="/g/[slug]/committee/decisions")
        self.page(f"{base}/decisions?q=Beschluss", name="/g/[slug]/committee/decisions?q=")
        self.client.get(f"{base}/decisions.csv", name="/g/[slug]/committee/decisions.csv")

    @task(2)
    def my_tasks_api(self) -> None:
        """Reads the own committee tasks and the shared list through the API (#597)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        for path in ("committee/mine/tasks", "mine/tasks"):
            self.client.get(
                f"/api/v1/g/{self.slug}/{path}",
                headers=headers,
                name=f"/api/v1/g/[slug]/{path}",
            )

    @task(2)
    def meetings_api(self) -> None:
        """Reads the list of meetings and one meeting through the API (#594)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        listed = self.client.get(
            f"/api/v1/g/{self.slug}/committee/meetings",
            headers=headers,
            name="/api/v1/g/[slug]/committee/meetings",
        )
        if listed.status_code != 200 or not listed.json()["items"]:
            return
        meeting_id = random.choice(listed.json()["items"])["id"]
        self.client.get(
            f"/api/v1/g/{self.slug}/committee/meetings/{meeting_id}",
            headers=headers,
            name="/api/v1/g/[slug]/committee/meetings/[id]",
        )

    @task(2)
    def appointment_pages(self) -> None:
        """Opens the pages "Termine" and "Geburtstage" of the committee (#596)."""
        for part in ("appointments", "birthdays"):
            self.page(f"/g/{self.slug}/committee/{part}", name=f"/g/[slug]/committee/{part}")

    @task(2)
    def appointment_lists(self) -> None:
        """Reads the appointments and birthdays of the committee through the API (#596)."""
        for part in ("appointments", "birthdays"):
            self.client.get(
                f"/api/v1/g/{self.slug}/committee/{part}",
                headers={"Authorization": f"Bearer {self.token}"},
                name=f"/api/v1/g/[slug]/committee/{part}",
            )

    @task(1)
    def letters(self) -> None:
        """Opens letters and address book, then reads both and the PDF of a letter (#1433)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        self.page(f"/g/{self.slug}/committee/letters", name="/g/[slug]/committee/letters")
        self.page(f"/g/{self.slug}/addresses", name="/g/[slug]/addresses")
        self.client.get(
            f"/api/v1/g/{self.slug}/addresses",
            headers=headers,
            name="/api/v1/g/[slug]/addresses",
        )
        listed = self.client.get(
            f"/api/v1/g/{self.slug}/committee/letters",
            headers=headers,
            name="/api/v1/g/[slug]/committee/letters",
        )
        if listed.status_code != 200 or not listed.json()["items"]:
            return
        # Drawing a draft is the expensive part, so a letter is drawn once per visit at most
        letter_id = random.choice(listed.json()["items"])["id"]
        self.client.get(
            f"/api/v1/g/{self.slug}/committee/letters/{letter_id}/pdf",
            headers=headers,
            name="/api/v1/g/[slug]/committee/letters/[id]/pdf",
        )

    def running_meeting(self) -> str | None:
        """Finds the running meeting of the group through the API.

        :return: Its id, or none when no meeting runs.
        """
        listed = self.client.get(
            f"/api/v1/g/{self.slug}/committee/meetings?status=running",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/committee/meetings?status",
        )
        if listed.status_code != 200:
            return None
        running = [entry["id"] for entry in listed.json()["items"]]
        return running[0] if running else None

    @task(2)
    def minutes_page(self) -> None:
        """Opens the page to keep the minutes of the running meeting (#595)."""
        meeting_id = self.running_meeting()
        if meeting_id is None:
            return
        self.page(
            f"/g/{self.slug}/committee/meetings/{meeting_id}/minutes",
            name="/g/[slug]/committee/meetings/[id]/minutes",
        )

    @task(2)
    def minutes_api(self) -> None:
        """Reads the minutes and the checklist of the running meeting through the API (#595)."""
        meeting_id = self.running_meeting()
        if meeting_id is None:
            return
        headers = {"Authorization": f"Bearer {self.token}"}
        for part in ("minutes", "checks"):
            self.client.get(
                f"/api/v1/g/{self.slug}/committee/meetings/{meeting_id}/{part}",
                headers=headers,
                name=f"/api/v1/g/[slug]/committee/meetings/[id]/{part}",
            )

    @task(1)
    def autosave_result(self) -> None:
        """Saves the result of an item as the autosave of the page does (#595).

        The text is always the same short line, so the minutes do not grow. Several users may
        write the same item at once: the answer 409 (somebody saved first) is the conflict
        handling of the app and no error.
        """
        meeting_id = self.running_meeting()
        if meeting_id is None:
            return
        page = self.page(
            f"/g/{self.slug}/committee/meetings/{meeting_id}/minutes",
            name="/g/[slug]/committee/meetings/[id]/minutes",
        )
        csrf = MINUTES_CSRF.search(page.text)
        items = MINUTES_ITEM.findall(page.text)
        if csrf is None or not items:
            return
        item_id, version = random.choice(items)
        with self.client.post(
            f"/g/{self.slug}/committee/meetings/{meeting_id}/minutes/items/{item_id}",
            data={"result": "- Lasttest", "version": version},
            headers={"X-CSRF-Token": csrf.group(1), "Accept": "application/json"},
            name="POST /g/[slug]/committee/meetings/[id]/minutes/items/[id]",
            catch_response=True,
        ) as response:
            if response.status_code == 409:
                response.success()


class InventoryKeeper(WebUser):
    """An Inventarwart: lists, details, maintenance, offline sync and own equipment."""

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
    def cut_filter(self) -> None:
        """Filters the clothing by cut as the htmx filter form sends it (#493)."""
        self.page(
            f"/g/{self.slug}/inventory/clothing",
            params={"cut": random.choice(CUTS)},
            headers={"HX-Request": "true"},
            name="/g/[slug]/inventory/[area]?cut",
        )

    @task(1)
    def new_clothing(self) -> None:
        """Opens the form for a new clothing part and swaps its listed fields like htmx (#485)."""
        self.page(f"/g/{self.slug}/inventory/clothing/new", name="/g/[slug]/inventory/[area]/new")
        self.page(
            f"/g/{self.slug}/inventory/clothing/fields",
            headers={"HX-Request": "true"},
            name="/g/[slug]/inventory/[area]/fields",
        )

    @task(1)
    def value_lists(self) -> None:
        """Opens the lists of makers, models, locations and shops and swaps the models (#490)."""
        self.page(
            f"/g/{self.slug}/inventory/categories",
            params={"area": "instrument"},
            name="/g/[slug]/inventory/categories?area",
        )
        self.page(f"/g/{self.slug}/inventory/locations", name="/g/[slug]/inventory/locations")
        self.page(f"/g/{self.slug}/admin/shops", name="/g/[slug]/admin/shops")
        self.page(
            f"/g/{self.slug}/inventory/instrument/models",
            params={"manufacturer": "Blechwerk Beispiel"},
            headers={"HX-Request": "true"},
            name="/g/[slug]/inventory/[area]/models",
        )
        self.client.get(
            f"/api/v1/g/{self.slug}/inventory/value-lists",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/inventory/value-lists",
        )
        self.client.get(
            f"/api/v1/g/{self.slug}/shops",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/shops",
        )

    @task(1)
    def maintenance(self) -> None:
        """Opens the maintenance overview."""
        self.page(f"/g/{self.slug}/inventory/maintenance", name="/g/[slug]/inventory/maintenance")

    @task(1)
    def loan_terms(self) -> None:
        """Opens the loan terms of the group, the Inventarwart keeps instruments and clothing."""
        self.page(f"/g/{self.slug}/admin/loan-terms", name="/g/[slug]/admin/loan-terms")

    @task(1)
    def my_equipment(self) -> None:
        """Opens "Meine Ausrüstung" with the items issued to the Inventarwart (#210, #421)."""
        self.page(f"/g/{self.slug}/inventory/mine", name="/g/[slug]/inventory/mine")

    @task(1)
    def my_statement(self) -> None:
        """Prints the combined slip of the own loans, in the browser or like the app (#434)."""
        if random.random() < 0.5:
            self.page(
                f"/g/{self.slug}/inventory/mine/statement.pdf",
                name="/g/[slug]/inventory/mine/statement.pdf",
            )
            return
        self.client.get(
            f"/api/v1/g/{self.slug}/inventory/mine/statement",
            headers={"Authorization": f"Bearer {self.token}"},
            name="/api/v1/g/[slug]/inventory/mine/statement",
        )

    @task(1)
    def confirm_receipt(self) -> None:
        """Reads the own equipment through the API and confirms what is not yet confirmed (#421)."""
        headers = {"Authorization": f"Bearer {self.token}"}
        response = self.client.get(
            f"/api/v1/g/{self.slug}/inventory/mine",
            headers=headers,
            name="/api/v1/g/[slug]/inventory/mine",
        )
        if response.status_code != 200:
            return
        open_items = [
            {"item_id": entry["item_id"], "terms_digest": entry["terms_digest"]}
            for entry in response.json()
            if entry["confirmed_at"] is None
        ]
        if open_items:
            self.client.post(
                f"/api/v1/g/{self.slug}/inventory/mine/confirm",
                json={"items": open_items},
                headers=headers,
                name="/api/v1/g/[slug]/inventory/mine/confirm",
            )

    @task(1)
    def report_damage(self) -> None:
        """Opens one item of the own equipment and reports damage through the API (#425).

        Rare like in a club: one report every few minutes per Inventarwart, without a photo. After
        three open reports about an item the server answers 409 ``too_many_reports``; that is the
        limit working, not a failure.
        """
        if random.random() > 0.2:
            return
        headers = {"Authorization": f"Bearer {self.token}"}
        response = self.client.get(
            f"/api/v1/g/{self.slug}/inventory/mine",
            headers=headers,
            name="/api/v1/g/[slug]/inventory/mine",
        )
        if response.status_code != 200 or not response.json():
            return
        item_id = random.choice(response.json())["item_id"]
        self.page(
            f"/g/{self.slug}/inventory/mine/{item_id}", name="/g/[slug]/inventory/mine/[item_id]"
        )
        with self.client.post(
            f"/api/v1/g/{self.slug}/inventory/mine/{item_id}/reports",
            # Multipart like the app, which may add a photo
            files={"kind": (None, "damage"), "description": (None, "Lasttest: Delle am Becher")},
            headers=headers,
            name="/api/v1/g/[slug]/inventory/mine/[item_id]/reports",
            catch_response=True,
        ) as answer:
            if answer.status_code in (201, 409):
                answer.success()
            else:
                answer.failure(f"HTTP {answer.status_code}")

    @task(1)
    def receipt(self) -> None:
        """Prints the receipt of a return in the browser (#423)."""
        returned = self.group_data.get("returned_loans")
        if returned:
            self.page(
                f"/g/{self.slug}/loans/{random.choice(returned)}/receipt.pdf",
                name="/g/[slug]/loans/[id]/receipt.pdf",
            )

    @task(1)
    def receipt_api(self) -> None:
        """Fetches the receipt of a return through the API, as the app would print it (#423)."""
        returned = self.group_data.get("returned_loans")
        if returned:
            self.client.get(
                f"/api/v1/g/{self.slug}/loans/{random.choice(returned)}/receipt",
                headers={"Authorization": f"Bearer {self.token}"},
                name="/api/v1/g/[slug]/loans/[id]/receipt",
            )

    @task(1)
    def loans_by_person(self) -> None:
        """Opens the overview "Nach Person" and the page of one person on it (#433).

        Every other time it also prints the combined slip of that person (#434).
        """
        response = self.page(f"/g/{self.slug}/loans/people", name="/g/[slug]/loans/people")
        links = PERSON_LINK.findall(response.text or "") if response.status_code == 200 else []
        by_kind: dict[str, list[str]] = {}
        for link in links:
            by_kind.setdefault("members" if "/members/" in link else "loans", []).append(link)
        if by_kind:
            # Members and recipients without an account alike, so both routes get load
            kind = random.choice(sorted(by_kind))
            person = random.choice(by_kind[kind])
            self.page(person, name=f"/g/[slug]/loans/people/{kind}/[id]")
            if random.random() < 0.5:
                self.page(
                    f"{person}/statement.pdf",
                    name=f"/g/[slug]/loans/people/{kind}/[id]/statement.pdf",
                )

    @task(1)
    def loans_by_person_api(self) -> None:
        """Reads the people with open loans through the API and the loans of one of them (#433).

        Every other time it also fetches the combined slip of that person as PDF (#434).
        """
        headers = {"Authorization": f"Bearer {self.token}"}
        response = self.client.get(
            f"/api/v1/g/{self.slug}/loans/people",
            headers=headers,
            name="/api/v1/g/[slug]/loans/people",
        )
        if response.status_code != 200 or not response.json()["items"]:
            return
        by_kind: dict[str, list[str]] = {}
        for item in response.json()["items"]:
            if item["membership_id"]:
                by_kind.setdefault("members", []).append(item["membership_id"])
            else:
                by_kind.setdefault("loans", []).append(item["anchor_loan_id"])
        # Members and recipients without an account alike, so both routes get load
        kind = random.choice(sorted(by_kind))
        person = random.choice(by_kind[kind])
        self.client.get(
            f"/api/v1/g/{self.slug}/loans/people/{kind}/{person}",
            headers=headers,
            name=f"/api/v1/g/[slug]/loans/people/{kind}/[id]",
        )
        if random.random() < 0.5:
            self.client.get(
                f"/api/v1/g/{self.slug}/loans/people/{kind}/{person}/statement",
                headers=headers,
                name=f"/api/v1/g/[slug]/loans/people/{kind}/[id]/statement",
            )

    @task(1)
    def issue_many(self) -> None:
        """Issues the reserved uniform parts at once and takes them back one by one (#435).

        First the page with the parts chosen, as the button of the list opens it, then the API
        like the app. Only the items ``data.json`` reserves, so no other loan of the run changes.
        A 422 means another Inventarwart of the group has them out right now; that is the rule
        working, not a failure.
        """
        reserved = self.group_data.get("reserved_items")
        if not reserved:
            return
        self.page(
            f"/g/{self.slug}/loans/batch",
            params=[("kind", ITEM_KIND), *(("id", item_id) for item_id in reserved)],
            name="/g/[slug]/loans/batch",
        )
        headers = {"Authorization": f"Bearer {self.token}"}
        with self.client.post(
            f"/api/v1/g/{self.slug}/loans/batch",
            json={
                "kind": ITEM_KIND,
                "recipient": "Lasttest Ausgabe",
                "items": [{"object_id": item_id, "condition": "gut"} for item_id in reserved],
            },
            headers=headers,
            name="/api/v1/g/[slug]/loans/batch",
            catch_response=True,
        ) as answer:
            if answer.status_code not in (201, 422):
                answer.failure(f"HTTP {answer.status_code}")
                return
            answer.success()
            loans = answer.json()["loans"] if answer.status_code == 201 else []
        for loan in loans:
            self.client.post(
                f"/api/v1/g/{self.slug}/loans/{loan['id']}/return",
                json={},
                headers=headers,
                name="/api/v1/g/[slug]/loans/[id]/return",
            )

    @task(1)
    def part_candidates(self) -> None:
        """Searches the items that can join the set of a random item, as the picker does (#631).

        Without and with a search text and one area, each a page of 10, like the modal does while
        somebody types. A 422 (an item that cannot be a main item answers an empty page, not an
        error) would mean a broken query.
        """
        if not self.group_data["items"]:
            return
        item = random.choice(self.group_data["items"])["id"]
        base = f"/api/v1/g/{self.slug}/inventory/items/{item}/part-candidates"
        name = "/api/v1/g/[slug]/inventory/items/[id]/part-candidates"
        self.api(f"{base}?per_page=10", name)
        self.api(f"{base}?per_page=10&q=a&area=instrument", name)

    @task(1)
    def issue_stock(self) -> None:
        """Opens a stock that is partly out, issues 2 units and takes 1 back, then the other (#483).

        The seed leaves far more units free than all Inventarwarte of a group issue at once; a
        409 or 422 still only means the units are out right now, the rule working.
        """
        stocks = self.group_data.get("stock_items")
        if not stocks:
            return
        item_id = random.choice(stocks)
        self.page(
            f"/g/{self.slug}/inventory/clothing/{item_id}",
            name="/g/[slug]/inventory/[area]/[id]",
        )
        headers = {"Authorization": f"Bearer {self.token}"}
        with self.client.post(
            f"/api/v1/g/{self.slug}/inventory/items/{item_id}/loans",
            json={"recipient": "Lasttest Ausgabe", "quantity": 2},
            headers=headers,
            name="/api/v1/g/[slug]/inventory/items/[item_id]/loans",
            catch_response=True,
        ) as answer:
            if answer.status_code not in (201, 409, 422):
                answer.failure(f"HTTP {answer.status_code}")
                return
            answer.success()
            if answer.status_code != 201:
                return
            loan_id = answer.json()["id"]
        for quantity in (1, None):
            self.client.post(
                f"/api/v1/g/{self.slug}/inventory/loans/{loan_id}/return",
                json={"quantity": quantity} if quantity else {},
                headers=headers,
                name="/api/v1/g/[slug]/inventory/loans/[item_loan_id]/return",
            )

    @task(2)
    def sync(self) -> None:
        """Syncs the inventory for scanning without a network."""
        self.cursor = sync_pages(
            self.client,
            f"/api/v1/g/{self.slug}/inventory/sync",
            "/api/v1/g/[slug]/inventory/sync",
            self.token,
            self.cursor,
        )
